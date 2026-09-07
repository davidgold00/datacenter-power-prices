"""DML calibration across seeds: bias and interval coverage on the Phase 1 DGP.

The gate (`synthetic_data_check`) reports one seeded panel, and one draw cannot tell a
95% interval from a 60% one. This module refits the same estimator on several seeded
panels, balanced and unbalanced (rows dropped exactly as in
``tests/test_dml_unbalanced.py``), and writes what it finds: the mean bias, the spread
of the estimates against the mean standard error, and the share of nominal 95%
intervals that contain the truth. It asserts nothing. The numbers go to RESULTS.md
as they are (AUDIT.md S2-8).
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

from src.models.dml import fit_dml
from src.utils.config import Config, base_parser, load_config
from src.utils.io import write_csv
from src.utils.logging import banner, get_logger
from src.validation.simulate import SimSpec, simulate_panel
from src.validation.synthetic_data_check import synthetic_confounders

LOG = get_logger("validation.dml_calibration")


def unbalance(df: pd.DataFrame) -> pd.DataFrame:
    """Drop every fourth period for all but the first twelve zones (the test's unbalanced design)."""
    keep = (df["time_idx"] % 4 != 1) | df["zone"].isin(sorted(df["zone"].unique())[:12])
    return df[keep].reset_index(drop=True)


def calibrate(cfg: Config, seeds: list[int]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per-seed estimates and a two-row summary (balanced, unbalanced)."""
    spec = SimSpec.from_config(cfg)
    truth = float(spec.true_theta)
    tol = float(cfg.get("synthetic_validation.tolerance_bias"))
    x_cols = synthetic_confounders(cfg)
    rows = []
    for seed in seeds:
        full = simulate_panel(spec, np.random.default_rng(seed))
        for design, df in (("balanced", full), ("unbalanced", unbalance(full))):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                r = fit_dml(df, cfg, confounders=x_cols)
            rows.append({
                "design": design, "seed": seed, "n_rows": len(df), "n_zones": int(df["zone"].nunique()),
                "estimate": r.estimate, "std_error": r.std_error, "ci_low": r.ci_low, "ci_high": r.ci_high,
                "truth": truth, "covered_95": bool(r.covers(truth)), "abs_bias": abs(r.estimate - truth),
                "within_tolerance": abs(r.estimate - truth) < tol,
            })
    per_seed = pd.DataFrame(rows)
    summary = (
        per_seed.groupby("design")
        .agg(n_seeds=("seed", "size"), mean_estimate=("estimate", "mean"), sd_estimate=("estimate", lambda s: s.std(ddof=1)),
             mean_std_error=("std_error", "mean"), coverage_95=("covered_95", "mean"),
             share_within_tolerance=("within_tolerance", "mean"))
        .reset_index()
    )
    summary["truth"] = truth
    summary["bias"] = summary["mean_estimate"] - truth
    summary["bias_pct_of_truth"] = 100 * summary["bias"] / truth
    summary["tolerance_bias"] = tol
    summary["nominal_level"] = 1.0 - float(cfg.get("estimation.alpha"))
    return per_seed, summary


def main() -> None:
    """CLI entry point: DML bias and coverage across seeded synthetic panels."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 1 -- DML CALIBRATION ACROSS SEEDS")
    n = int(cfg.get("synthetic_validation.calibration_seeds", 8))
    per_seed, summary = calibrate(cfg, list(range(1, n + 1)))
    write_csv(per_seed, cfg.table("dml_calibration.csv"))
    write_csv(summary, cfg.table("dml_calibration_summary.csv"))
    LOG.info("\n%s", summary.to_string(index=False))
    LOG.info("wrote %s and %s", cfg.table("dml_calibration.csv"), cfg.table("dml_calibration_summary.csv"))


if __name__ == "__main__":
    main()
