"""Compare the study estimate with curated IMM published benchmarks."""

from __future__ import annotations

import pandas as pd

from src.data.imm import ImmAttributionLoader
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("validation.external_validation")


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 6 -- EXTERNAL VALIDATION")
    estimate_path = cfg.table("dml_estimate.csv")
    imm = ImmAttributionLoader(cfg).load()
    if not estimate_path.exists():
        reason = "DML result is missing; run `make estimate` first"
    else:
        estimate = pd.read_csv(estimate_path)
        reason = (
            str(estimate.iloc[0].get("reason", ""))
            if estimate.iloc[0].get("status") != "estimated"
            else ""
        )
    if reason:
        table = imm.assign(
            study_status="not_estimable",
            study_annual_cost_usd=float("nan"),
            comparison_note=reason,
        )
    else:
        theta = float(estimate.iloc[0]["estimate"])
        # $/MWh * 1 GW * 8,760 h gives an order-of-magnitude annual cost.
        annual_cost = theta * 1000.0 * 8760.0
        table = imm.assign(
            study_status="estimated",
            study_annual_cost_usd=annual_cost,
            comparison_note=(
                "Order-of-magnitude comparison only; mechanisms and "
                "counterfactuals differ."
            ),
        )
        table["benchmark_to_study_ratio"] = table["value_usd"] / annual_cost
    destination = cfg.table("external_validation.csv")
    table.to_csv(destination, index=False)
    LOG.warning(reason) if reason else LOG.info("study annual cost scale=$%.1f", annual_cost)
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
