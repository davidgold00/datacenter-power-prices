"""Build the one-page decision memo from generated pipeline artifacts."""

from __future__ import annotations

import json

import pandas as pd

from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("report.build_memo")


def _result_line(path, label: str) -> str:
    if not path.exists():
        return f"- **{label}:** not run."
    row = pd.read_csv(path).iloc[0]
    if row.get("status") != "estimated":
        return f"- **{label}:** not estimable — {row.get('reason', 'required data unavailable')}."
    return (
        f"- **{label}:** {float(row['estimate']):.2f} "
        f"(95% CI {float(row['ci_low']):.2f} to {float(row['ci_high']):.2f})."
    )


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 7 -- MANAGEMENT MEMO")
    summary = json.loads(cfg.table("panel_build_summary.json").read_text())
    coverage = pd.read_csv(cfg.table("data_coverage.csv"))
    flagged = coverage[
        coverage["flags"].fillna("").astype(str).str.strip().ne("ok")
    ]
    result_lines = [
        _result_line(cfg.table("dml_estimate.csv"), "Continuous DML effect ($/MWh per GW)"),
        _result_line(cfg.table("did_estimate.csv"), "Threshold-crossing DiD"),
        _result_line(cfg.table("synthetic_control_estimate.csv"), "Dominion synthetic control"),
        _result_line(cfg.table("causal_forest_estimate.csv"), "Causal-forest sensitivity"),
    ]
    if summary["treatment_available"]:
        headline = "The end-to-end pipeline completed and the treatment is estimable."
    else:
        headline = (
            "The data pipeline completed, but no causal effect can yet be estimated because "
            "the cited realized-load event table is empty."
        )
    memo = f"""# Data-center load and electricity prices

## Executive finding

{headline}

## Estimation status

{chr(10).join(result_lines)}

## What is available

The analysis panel contains **{summary['rows']:,} rows**, **{summary['units']} units**, and
**{summary['months']} months** ({summary['month_min']} through {summary['month_max']}).
Retail prices, gas prices, weather, EIA-930 demand/generation, fuel mix, and PJM capacity
prices are incorporated where available. Raw pulls remain cached and reproducible.

## Decision and next action

Do not quote a causal dollar effect yet. Populate `data/reference/dc_load_events.csv`
with cited request and energized events, then rerun `make data panel identify estimate
robustness figures report`. A PJM Data Miner key is also needed for the wholesale-LMP
mechanism outcome, though it is not required for the headline retail-price estimate.

## Caveats

- {len(flagged)} of {len(coverage)} source tables carry coverage or provenance flags.
- EIA-930 begins in 2019, so demand and fuel-mix specifications use a shorter sample.
- The PJM large-load table is a forward forecast, not realized historical treatment.
- Observational estimates require conditional exchangeability, overlap, no anticipation,
  and limited cross-zone spillovers; diagnostics cannot prove those assumptions.
"""
    destination = cfg.dir("reports") / "memo.md"
    destination.write_text(memo)
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
