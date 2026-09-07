"""Continuous-treatment double/debiased machine learning.

**Estimand.** The partially linear average marginal effect of one additional GW of
data-center load on price, in $/MWh per GW, identified from *within-zone, over-time*
variation: zone and calendar-period fixed effects are removed (exactly, by alternating
projections) from the outcome, the dose and every control before the nuisance models
are fitted. Cross-fitting is performed by zone, and DoubleML's score variance is
clustered at that same level.

**Where it stands on the real panel.** The realized dose is PJM's July peak, evidenced
in four zones (35 zone-months). That is far too few dose cells, and far too few dosed
zones, for a cross-fitted machine-learning estimator to say anything; the real-data
entry point therefore writes a `not_estimable` row with that reason. The estimator is
kept, tested, and validated on the Phase 1 synthetic panel (where it recovers the
known effect) so that it can run the moment a monthly, multi-zone realized series exists.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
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
from src.utils.io import write_csv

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


def _two_way_demean(
    df: pd.DataFrame,
    column: str,
    unit_col: str,
    time_col: str,
    *,
    tol: float = 1e-10,
    max_iter: int = 5000,
) -> pd.Series:
    """Residual of a column on unit and time fixed effects, exact on any panel.

    The one-pass formula (x minus unit mean minus time mean plus grand mean) is the
    exact two-way projection only when every unit is observed in every period. The
    real dose panel is not balanced -- AEP and PSEG are evidenced from 2019 -- and on it
    the one-pass shortcut mis-demeaned the outcome by up to 10 $/MWh against a residual
    spread of 5 (AUDIT.md S2-2). Alternating projections converge to the exact
    within-transformation on balanced and unbalanced panels alike, and on a balanced
    panel the first sweep already equals the one-pass formula.
    """
    x = df[column].to_numpy(dtype=float).copy()
    units = df[unit_col].to_numpy()
    periods = df[time_col].to_numpy()
    for _ in range(max_iter):
        previous = x.copy()
        x = x - pd.Series(x).groupby(units).transform("mean").to_numpy()
        x = x - pd.Series(x).groupby(periods).transform("mean").to_numpy()
        if np.max(np.abs(x - previous)) < tol:
            break
    else:  # pragma: no cover -- alternating projections converge; this is a guard
        raise RuntimeError(f"two-way demeaning of {column!r} did not converge")
    return pd.Series(x, index=df.index)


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

    # Canonical row order: LightGBM's subsampling and DoubleML's fold draws consume rows in
    # the order given, so without this the estimate would depend on how the caller happened
    # to order the frame (AUDIT.md verification log, DML determinism probe).
    work = df[required].sort_values([unit_col, time_col], kind="mergesort").reset_index(drop=True)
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
    """CLI entry point: continuous-treatment double/debiased machine learning."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 5 -- DOUBLE/DEBIASED MACHINE LEARNING")
    panel = load_analysis_panel(cfg)
    outcome = "retail_price_usd_mwh"
    reason = estimability_reason(panel, outcome=outcome)
    confounders = admissible_real_data_confounders(panel, configured_confounders(cfg))
    required = [outcome, "dc_load_gw", "zone", "time_idx", *confounders]
    work = available_complete_cases(panel, required)
    n_zones = int(work["zone"].nunique()) if len(work) else 0
    few = int(cfg.get("estimation.few_treated_clusters", 5))
    if reason is None and (len(work) < 100 or n_zones < few):
        reason = (
            f"the realized dose is evidenced in {len(work)} zone-months across {n_zones} "
            f"zones (PJM's annual July peaks); a cross-fitted DML needs monthly dose "
            f"variation in many zones. Reported as not estimable, not as a number."
        )
    table = (
        status_table("DoubleMLPLR (LightGBM)", reason)
        if reason
        else estimate_table(fit_dml(work, cfg))
    )
    destination = cfg.table("dml_estimate.csv")
    write_csv(table, destination)
    LOG.warning(reason) if reason else LOG.info("\n%s", table.to_string(index=False))
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
