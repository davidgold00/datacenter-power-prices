"""Continuous-treatment double/debiased machine learning.

The estimand is the partially linear average marginal effect of one additional
GW of data-center load on price, in $/MWh per GW. Zone and calendar-period fixed
effects are removed before nuisance estimation. Cross-fitting is performed by
zone, and DoubleML's score variance is clustered at that same level.
"""

from __future__ import annotations

from collections.abc import Sequence

import pandas as pd
from doubleml import DoubleMLClusterData, DoubleMLPLR
from lightgbm import LGBMRegressor

from src.models.results import Estimate
from src.models.workflow import (
    admissible_real_data_confounders,
    available_complete_cases,
    estimate_table,
    estimability_reason,
    load_analysis_panel,
    status_table,
)
from src.utils.config import Config, base_parser, load_config
from src.utils.logging import banner, get_logger
from src.utils.seeds import set_seeds

LOG = get_logger("models.dml")


def configured_confounders(cfg: Config) -> list[str]:
    """Flatten the configured confounder blocks, in YAML order.

    The blocks only decide the *order* controls are added in the stability
    table. Whether a variable is a legitimate control is decided in
    `data/reference/causal_roles.csv`, and any block entry not tagged
    `confounder` there is refused rather than quietly used: a mediator in X
    blocks the causal path being measured and biases the effect toward zero
    (docs/dag.md §3).
    """
    from src.features.roles import CausalRoles

    names: list[str] = []
    for block in cfg.get("confounders.blocks", {}).values():
        for name in block:
            if name not in names:
                names.append(name)

    roles = CausalRoles.load(cfg)
    illegal = [n for n in names if n not in set(roles.control_set)]
    if illegal:
        raise ValueError(
            f"conf/config.yaml lists {illegal} as confounders, but causal_roles.csv "
            f"does not tag them `confounder`. Fix one or the other -- the roles file "
            f"is the authority. See docs/dag.md."
        )
    return names


def _two_way_demean(df: pd.DataFrame, column: str, unit_col: str, time_col: str) -> pd.Series:
    """Remove additive unit and time effects from a balanced panel column."""
    return (
        df[column]
        - df.groupby(unit_col, observed=True)[column].transform("mean")
        - df.groupby(time_col, observed=True)[column].transform("mean")
        + df[column].mean()
    )


def prepare_dml_data(
    df: pd.DataFrame,
    *,
    outcome: str,
    treatment: str,
    confounders: Sequence[str],
    unit_col: str,
    time_col: str,
) -> tuple[pd.DataFrame, str, str, list[str]]:
    """Create fixed-effect residuals and auditable nonlinear nuisance features.

    The nonlinear terms represent known electricity-market relationships:
    quadratic gas costs, fuel-by-cooling interaction, and convex scarcity as
    reserve margin approaches zero. LightGBM remains free to learn additional
    nonlinearities and interactions among all features.
    """
    required = [unit_col, time_col, outcome, treatment, *confounders]
    missing = sorted(set(required) - set(df.columns))
    if missing:
        raise KeyError(f"DML input is missing required columns: {missing}")
    if df[required].isna().any().any():
        bad = df[required].columns[df[required].isna().any()].tolist()
        raise ValueError(f"DML input contains missing values in: {bad}")
    if df.duplicated([unit_col, time_col]).any():
        raise ValueError(f"DML input has duplicate {unit_col} x {time_col} rows")

    work = df[required].copy()
    engineered: list[str] = []
    if "henry_hub_usd_mmbtu" in work:
        work["gas_price_squared"] = work["henry_hub_usd_mmbtu"] ** 2
        engineered.append("gas_price_squared")
    if {"cooling_degree_days", "henry_hub_usd_mmbtu"}.issubset(work.columns):
        work["cooling_x_gas_price"] = (
            work["cooling_degree_days"] * work["henry_hub_usd_mmbtu"]
        )
        engineered.append("cooling_x_gas_price")
    if "reserve_margin" in work:
        if (work["reserve_margin"] <= 0).any():
            raise ValueError("reserve_margin must be positive for the scarcity transform")
        work["inverse_reserve_margin"] = 1.0 / work["reserve_margin"]
        engineered.append("inverse_reserve_margin")

    transformed: list[str] = []
    for column in [outcome, treatment, *confounders, *engineered]:
        output = f"{column}__within"
        work[output] = _two_way_demean(work, column, unit_col, time_col)
        transformed.append(output)

    y_col, d_col = transformed[:2]
    x_cols = transformed[2:]
    return work, y_col, d_col, x_cols


def fit_dml(
    df: pd.DataFrame,
    cfg: Config,
    *,
    outcome: str = "retail_price_usd_mwh",
    treatment: str = "dc_load_gw",
    unit_col: str = "zone",
    time_col: str = "time_idx",
    confounders: list[str] | None = None,
) -> Estimate:
    """Fit cluster-cross-fitted DoubleMLPLR for the per-GW marginal effect.

    `confounders` defaults to the roles-checked production control set. The
    Phase 1 synthetic gate passes its own, because the simulated world has its
    own variables with their own (known) causal roles.
    """
    seed = int(cfg["seed"])
    set_seeds(seed)
    work, y_col, d_col, x_cols = prepare_dml_data(
        df,
        outcome=outcome,
        treatment=treatment,
        confounders=confounders if confounders is not None else configured_confounders(cfg),
        unit_col=unit_col,
        time_col=time_col,
    )
    params = dict(cfg.get("estimation.learner.lightgbm"))
    params.update(random_state=seed, n_jobs=1)
    nuisance = LGBMRegressor(**params)
    data = DoubleMLClusterData(
        work,
        y_col=y_col,
        d_cols=d_col,
        cluster_cols=unit_col,
        x_cols=x_cols,
    )
    model = DoubleMLPLR(
        data,
        ml_l=nuisance,
        ml_m=nuisance,
        n_folds=int(cfg.get("estimation.n_folds")),
        n_rep=int(cfg.get("estimation.n_rep")),
        score="partialling out",
    )
    model.fit()
    bounds = model.confint(level=1.0 - float(cfg.get("estimation.alpha"))).iloc[0]
    return Estimate(
        estimator="DoubleMLPLR (LightGBM)",
        estimand="$/MWh per GW",
        estimate=float(model.coef[0]),
        std_error=float(model.se[0]),
        ci_low=float(bounds.iloc[0]),
        ci_high=float(bounds.iloc[1]),
    )


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 5 -- DOUBLE/DEBIASED MACHINE LEARNING")
    panel = load_analysis_panel(cfg)
    outcome = "retail_price_usd_mwh"
    reason = estimability_reason(panel, outcome=outcome)
    confounders = admissible_real_data_confounders(panel, configured_confounders(cfg))
    required = [outcome, "dc_load_gw", "zone", "time_idx", *confounders]
    work = available_complete_cases(panel, required)
    if reason is None and len(work) < 100:
        reason = f"only {len(work)} complete observations are available"
    table = (
        status_table("DoubleMLPLR (LightGBM)", reason)
        if reason
        else estimate_table(fit_dml(work, cfg))
    )
    destination = cfg.table("dml_estimate.csv")
    table.to_csv(destination, index=False)
    LOG.warning(reason) if reason else LOG.info("\n%s", table.to_string(index=False))
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
