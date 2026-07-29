"""Event-time pre-trend diagnostic for threshold-crossing zones."""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

from src.models.workflow import estimability_reason, load_analysis_panel, status_table
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("identification.pretrends")


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 4 -- EVENT-STUDY PRE-TRENDS")
    panel = load_analysis_panel(cfg)
    outcome = "retail_price_usd_mwh"
    reason = estimability_reason(panel, outcome=outcome, require_cohorts=True)
    if reason:
        table = status_table("event-study pre-trends", reason)
    else:
        work = panel[
            panel["unit_kind"].eq("pjm_zone") & panel[outcome].notna()
        ].copy()
        cohort = work["zone"].map(
            work.loc[work["treatment_cohort"].gt(0)]
            .groupby("zone")["treatment_cohort"]
            .first()
        )
        work["event_time"] = work["time_idx"] - cohort
        leads = int(cfg.get("estimation.event_study.leads"))
        lags = int(cfg.get("estimation.event_study.lags"))
        # Never-treated units remain as contemporaneous controls and receive
        # zeros for every event-time indicator.
        work = work[cohort.isna() | work["event_time"].between(-leads, lags)]
        terms: list[str] = []
        labels: dict[str, int] = {}
        for event_time in range(-leads, lags + 1):
            if event_time == -1:
                continue
            name = f"event_{'m' if event_time < 0 else 'p'}{abs(event_time)}"
            work[name] = work["event_time"].eq(event_time).astype(int)
            terms.append(name)
            labels[name] = event_time
        fit = smf.ols(
            f"{outcome} ~ {' + '.join(terms)} + C(zone) + C(time_idx)", data=work
        ).fit(cov_type="cluster", cov_kwds={"groups": work["zone"]})
        table = pd.DataFrame(
            [
                {
                    "event_time": labels[name],
                    "estimate": fit.params.get(name, np.nan),
                    "std_error": fit.bse.get(name, np.nan),
                    "ci_low": fit.conf_int().loc[name, 0],
                    "ci_high": fit.conf_int().loc[name, 1],
                    "status": "estimated",
                    "reason": "",
                }
                for name in terms
            ]
        )
    destination = cfg.table("pretrends.csv")
    table.to_csv(destination, index=False)
    LOG.warning(reason) if reason else LOG.info("estimated %d event-time coefficients", len(table))
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
