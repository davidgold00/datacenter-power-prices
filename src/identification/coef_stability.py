"""Sequential confounder-block coefficient stability diagnostic."""

from __future__ import annotations

import pandas as pd
import statsmodels.formula.api as smf

from src.models.workflow import (
    admissible_real_data_confounders,
    estimability_reason,
    load_analysis_panel,
    status_table,
)
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("identification.coef_stability")


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 4 -- COEFFICIENT STABILITY")
    panel = load_analysis_panel(cfg)
    outcome, treatment = "retail_price_usd_mwh", "dc_load_gw"
    reason = estimability_reason(panel, outcome=outcome)
    if reason:
        table = status_table("coefficient stability", reason)
    else:
        blocks = cfg.get("confounders.blocks", {})
        controls: list[str] = []
        rows: list[dict[str, object]] = []
        for block, additions in blocks.items():
            additions = admissible_real_data_confounders(panel, additions)
            controls.extend(c for c in additions if c not in controls)
            required = [outcome, treatment, "zone", "time_idx", *controls]
            work = panel[panel["unit_kind"].eq("pjm_zone")].dropna(subset=required)
            rhs = " + ".join([treatment, *controls, "C(zone)", "C(time_idx)"])
            fit = smf.ols(f"{outcome} ~ {rhs}", data=work).fit(
                cov_type="cluster", cov_kwds={"groups": work["zone"]}
            )
            ci = fit.conf_int().loc[treatment]
            rows.append(
                {
                    "through_block": block,
                    "controls": ", ".join(controls),
                    "n_obs": len(work),
                    "estimate": fit.params[treatment],
                    "std_error": fit.bse[treatment],
                    "ci_low": ci.iloc[0],
                    "ci_high": ci.iloc[1],
                    "status": "estimated",
                    "reason": "",
                }
            )
        table = pd.DataFrame(rows)
    destination = cfg.table("coefficient_stability.csv")
    table.to_csv(destination, index=False)
    LOG.warning(reason) if reason else LOG.info("estimated %d specifications", len(table))
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
