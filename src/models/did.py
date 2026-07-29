"""Modern staggered-adoption difference-in-differences estimators."""

from __future__ import annotations

import pandas as pd
import pyfixest as pf

from src.models.results import Estimate
from src.models.workflow import (
    available_complete_cases,
    estimate_table,
    estimability_reason,
    load_analysis_panel,
    status_table,
)
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("models.did")


def fit_staggered_att(
    df: pd.DataFrame,
    *,
    outcome: str = "retail_price_usd_mwh",
    unit_col: str = "zone",
    time_col: str = "time_idx",
    cohort_col: str = "treatment_cohort",
    estimator: str = "did2s",
) -> Estimate:
    """Estimate the average post-threshold ATT with zone-clustered inference.

    ``did2s`` is Gardner's two-stage estimator and avoids already-treated units
    contaminating the first-stage counterfactual. ``twfe`` is exposed only as a
    deliberately naive diagnostic for the synthetic validation.
    """
    required = [outcome, unit_col, time_col, cohort_col]
    missing = sorted(set(required) - set(df.columns))
    if missing:
        raise KeyError(f"DiD input is missing required columns: {missing}")
    fit = pf.did.event_study(
        data=df,
        yname=outcome,
        idname=unit_col,
        tname=time_col,
        gname=cohort_col,
        cluster=unit_col,
        estimator=estimator,
        att=True,
    )
    row = fit.tidy().loc["is_treated"]
    label = "Gardner DID2S" if estimator == "did2s" else "Naive TWFE DiD"
    return Estimate(
        estimator=label,
        estimand="average post-threshold ATT ($/MWh)",
        estimate=float(row["Estimate"]),
        std_error=float(row["Std. Error"]),
        ci_low=float(row["2.5%"]),
        ci_high=float(row["97.5%"]),
    )


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 5 -- STAGGERED DIFFERENCE-IN-DIFFERENCES")
    panel = load_analysis_panel(cfg)
    outcome = "retail_price_usd_mwh"
    reason = estimability_reason(panel, outcome=outcome, require_cohorts=True)
    work = available_complete_cases(
        panel, [outcome, "zone", "time_idx", "treatment_cohort"]
    )
    table = (
        status_table("Gardner DID2S", reason)
        if reason
        else estimate_table(fit_staggered_att(work))
    )
    destination = cfg.table("did_estimate.csv")
    table.to_csv(destination, index=False)
    LOG.warning(reason) if reason else LOG.info("\n%s", table.to_string(index=False))
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
