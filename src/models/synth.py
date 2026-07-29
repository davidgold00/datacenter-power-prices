"""Classic synthetic control for a single treated zone."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from pysyncon import Dataprep, Synth

from src.models.results import Estimate
from src.models.workflow import (
    estimate_table,
    estimability_reason,
    load_analysis_panel,
    status_table,
)
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("models.synth")


@dataclass(frozen=True)
class SyntheticFit:
    """Synthetic-control scalar result plus pre-treatment fit diagnostics."""

    result: Estimate
    treated_unit: str
    treatment_period: int
    pre_mspe: float
    weights: dict[str, float]


def fit_synthetic_control(
    df: pd.DataFrame,
    *,
    treated_unit: str,
    donor_units: list[str],
    treatment_period: int,
    predictors: list[str],
    outcome: str = "retail_price_usd_mwh",
    unit_col: str = "zone",
    time_col: str = "time_idx",
    n_outcome_predictors: int = 10,
    optimizer_maxiter: int = 350,
) -> SyntheticFit:
    """Fit a convex donor combination and return its mean post-treatment gap."""
    periods = np.sort(df[time_col].unique())
    pre = periods[periods < treatment_period].tolist()
    post = periods[periods >= treatment_period].tolist()
    if not pre or not post:
        raise ValueError("Synthetic control requires nonempty pre and post periods")
    outcome_periods = np.linspace(
        pre[0], pre[-1], min(n_outcome_predictors, len(pre)), dtype=int
    )
    special = [(outcome, [int(period)], "mean") for period in outcome_periods]
    dataprep = Dataprep(
        foo=df,
        predictors=predictors,
        predictors_op="mean",
        dependent=outcome,
        unit_variable=unit_col,
        time_variable=time_col,
        treatment_identifier=treated_unit,
        controls_identifier=donor_units,
        time_predictors_prior=pre,
        time_optimize_ssr=pre,
        special_predictors=special,
    )
    model = Synth()
    model.fit(
        dataprep,
        optim_method="Nelder-Mead",
        optim_options={"maxiter": optimizer_maxiter},
    )
    att = model.att(post)
    estimate = float(att["att"])
    std_error = float(att["se"])
    return SyntheticFit(
        result=Estimate(
            estimator="Classic synthetic control",
            estimand="mean post-treatment gap ($/MWh)",
            estimate=estimate,
            std_error=std_error,
            ci_low=estimate - 1.96 * std_error,
            ci_high=estimate + 1.96 * std_error,
        ),
        treated_unit=str(treated_unit),
        treatment_period=int(treatment_period),
        pre_mspe=float(model.mspe()),
        weights={str(k): float(v) for k, v in model.weights(round=8).items()},
    )


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 5 -- SYNTHETIC CONTROL")
    panel = load_analysis_panel(cfg)
    outcome = "retail_price_usd_mwh"
    treated = str(cfg.get("estimation.synthetic_control.treated_unit", "DOM"))
    reason = estimability_reason(panel, outcome=outcome, require_cohorts=True)
    treated_rows = panel[panel["zone"].eq(treated)]
    cohort_rows = treated_rows[treated_rows["treated_post"].eq(1)]
    if reason is None and cohort_rows.empty:
        reason = f"treated unit {treated} never crosses the configured threshold"
    if reason:
        table = status_table("Classic synthetic control", reason)
    else:
        treatment_period = int(cohort_rows["time_idx"].min())
        donors = list(cfg.get("markets.donor_bas", []))
        predictors = [
            c
            for c in [
                "henry_hub_usd_mmbtu",
                "cooling_degree_days",
                "heating_degree_days",
            ]
            if c in panel
        ]
        needed = [outcome, *predictors]
        work = panel[panel["zone"].isin([treated, *donors])].dropna(subset=needed)
        fit = fit_synthetic_control(
            work,
            treated_unit=treated,
            donor_units=[d for d in donors if d in set(work["zone"])],
            treatment_period=treatment_period,
            predictors=predictors,
            outcome=outcome,
        )
        table = estimate_table(fit.result)
        weights = pd.DataFrame(
            [{"unit": unit, "weight": weight} for unit, weight in fit.weights.items()]
        )
        weights.to_csv(cfg.table("synthetic_control_weights.csv"), index=False)
    destination = cfg.table("synthetic_control_estimate.csv")
    table.to_csv(destination, index=False)
    LOG.warning(reason) if reason else LOG.info("\n%s", table.to_string(index=False))
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
