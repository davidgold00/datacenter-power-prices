"""Fake-timing and leave-one-zone-out robustness diagnostics."""

from __future__ import annotations

import pandas as pd
import statsmodels.formula.api as smf

from src.models.workflow import estimability_reason, load_analysis_panel, status_table
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("identification.placebo")


def _fixed_effect_estimate(
    data: pd.DataFrame, treatment: str, outcome: str
) -> dict[str, float]:
    fit = smf.ols(
        f"{outcome} ~ {treatment} + C(zone) + C(time_idx)", data=data
    ).fit(cov_type="cluster", cov_kwds={"groups": data["zone"]})
    ci = fit.conf_int().loc[treatment]
    return {
        "estimate": float(fit.params[treatment]),
        "std_error": float(fit.bse[treatment]),
        "ci_low": float(ci.iloc[0]),
        "ci_high": float(ci.iloc[1]),
    }


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 6 -- PLACEBO AND LEAVE-ONE-OUT")
    panel = load_analysis_panel(cfg)
    outcome = "retail_price_usd_mwh"
    reason = estimability_reason(panel, outcome=outcome)
    if reason:
        table = status_table("placebo suite", reason)
    else:
        work = panel[panel["unit_kind"].eq("pjm_zone")].dropna(
            subset=[outcome, "dc_load_gw", "zone", "time_idx"]
        ).copy()
        work["placebo_load_gw"] = work.groupby("zone")["dc_load_gw"].shift(-24).fillna(0)
        rows = [
            {
                "test": "fake treatment 24 months early",
                "omitted_zone": "",
                **_fixed_effect_estimate(work, "placebo_load_gw", outcome),
                "status": "estimated",
                "reason": "",
            }
        ]
        for zone in sorted(work["zone"].unique()):
            subset = work[work["zone"].ne(zone)]
            rows.append(
                {
                    "test": "leave one zone out",
                    "omitted_zone": zone,
                    **_fixed_effect_estimate(subset, "dc_load_gw", outcome),
                    "status": "estimated",
                    "reason": "",
                }
            )
        table = pd.DataFrame(rows)
    destination = cfg.table("placebo_and_leave_one_out.csv")
    table.to_csv(destination, index=False)
    LOG.warning(reason) if reason else LOG.info("completed %d robustness fits", len(table))
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
