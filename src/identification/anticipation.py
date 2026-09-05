"""Sub-phase 4.4b -- anticipation: does price move before the load arrives?

This assumption is at genuine risk in this setting, and not for a subtle reason. A data
center is announced, signs an interconnection service agreement, and clears a capacity
auction *years* before its load energizes. Every one of those is a public, dated event
that a forward-looking market can price:

* RPM capacity auctions clear against a **forecast** load three delivery years ahead,
  so a large load in the queue raises the capacity price long before it draws a watt.
* Utilities file rate cases and build transmission in anticipation of committed load.
* Retail tariffs are set from projected cost of service, not realised cost.

If prices move before `cohort`, then "onset" is mismeasured, the pre-period is
contaminated, and a pre-trends test reads the anticipation as a violation of parallel
trends. The two are genuinely hard to tell apart -- which is exactly why the sensitivity
below matters more than the test.

Two checks:

1.  **Near-onset leads.** Test whether `beta_-1 ... beta_-k` differ from zero. This is
    run with the reference period pushed back to `-(k+1)`, because testing anticipation
    against a `k = -1` reference that is *itself* contaminated by anticipation would
    mechanically find nothing -- the contamination would be differenced away into the
    normalisation. Getting this wrong is the standard way this test is run and produces
    a false all-clear.

2.  **Onset-shift sensitivity.** Redefine onset `s` months earlier -- the stand-in for
    the interconnection-approval date, which is when a forward-looking market would
    react -- and re-estimate. If the effect concentrates *after* the shifted onset and
    the leads flatten, the earlier date is the better treatment timing and Phase 5
    should adopt it. The recommendation is recorded, never silently applied.

The real panel has no interconnection-approval dates (they would come from the LBNL
queue data, still pending). So the shift is applied as a fixed offset in months and the
result is a statement about timing sensitivity, not about a specific milestone. That
limitation is written into the artifact.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.identification.pretrends import (
    bootstrap_std_errors,
    callaway_santanna,
    cluster_bootstrap_paths,
    joint_test_from_bootstrap,
    sun_abraham,
    wald_all_zero,
)
from src.identification.sample import (
    BINARY,
    IdentificationSample,
    not_estimable_row,
    sample_from_args,
    source_argument,
)
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("identification.anticipation")

# Months of anticipation to test for, and to shift onset by. Interconnection
# agreements typically precede energization by one to three years.
ANTICIPATION_WINDOW = 3
ONSET_SHIFTS = (0, 3, 6, 12)


def near_onset_test(
    sample: IdentificationSample,
    leads: int,
    lags: int,
    window: int = ANTICIPATION_WINDOW,
    *,
    n_boot: int = 300,
    seed: int = 0,
) -> pd.DataFrame:
    """Are the last `window` months before onset already moving?

    Estimated with the reference pushed back to `-(window + 1)` so the months under
    test are not normalised against a potentially contaminated baseline. Standard
    errors come from the same zone-level cluster bootstrap the pre-trends check uses.
    """

    def estimator(s, lead_n, lag_n):
        return callaway_santanna(s, lead_n, lag_n, base_offset=window + 1)

    coefs = estimator(sample, leads, lags)
    if coefs.empty:
        return pd.DataFrame()
    draws = cluster_bootstrap_paths(sample, estimator, leads, lags, n_boot=n_boot, seed=seed)
    coefs = bootstrap_std_errors(coefs, draws)

    near = coefs[coefs["rel_time"].between(-window, -1)].copy()
    rows = []
    for _, r in near.iterrows():
        rows.append(
            {
                "check": "near_onset_lead",
                "rel_time": int(r["rel_time"]),
                "estimate": r["estimate"],
                "std_error": r["std_error"],
                "p_value": r["p_value"],
                "reference_period": -(window + 1),
            }
        )
    joint = wald_all_zero(near, label="near_onset_joint")
    rows.append(
        {
            "check": "near_onset_joint_test",
            "rel_time": np.nan,
            "estimate": np.nan,
            "std_error": np.nan,
            "p_value": joint["p_value"],
            "reference_period": -(window + 1),
            "n_leads": joint["n_leads"],
            "wald_stat": joint["wald_stat"],
        }
    )
    out = pd.DataFrame(rows)
    out["window_months"] = window
    return out


def shift_onset(sample: IdentificationSample, months: int) -> IdentificationSample:
    """A copy of the sample with every treated zone's onset moved `months` earlier."""
    if months == 0:
        return sample
    data = sample.data.copy()
    shifted = np.where(
        data[sample.cohort_col] > 0,
        np.maximum(data[sample.cohort_col] - months, 1),
        0,
    )
    data[sample.cohort_col] = shifted.astype(int)
    data["treated_post"] = (
        (data[sample.cohort_col] > 0) & (data[sample.time_col] >= data[sample.cohort_col])
    ).astype(int)
    data["rel_time"] = np.where(
        data[sample.cohort_col] > 0,
        data[sample.time_col] - data[sample.cohort_col],
        np.nan,
    )
    return IdentificationSample(
        data=data,
        source=sample.source,
        outcome=sample.outcome,
        treatment=sample.treatment,
        controls=sample.controls,
        reason=sample.reason,
        meta={**sample.meta, "onset_shift_months": months},
    )


def onset_shift_sensitivity(
    sample: IdentificationSample,
    leads: int,
    lags: int,
    shifts=ONSET_SHIFTS,
    *,
    n_boot: int = 150,
    seed: int = 0,
) -> pd.DataFrame:
    """Re-run the event study with onset moved earlier; does the picture improve?

    Reports, per shift: the joint pre-trends p-value, the mean lead, and the mean effect
    over the first year after the (shifted) onset. If moving onset earlier flattens the
    leads AND concentrates the post-period mass, the earlier date is the better timing.

    Uses a smaller bootstrap than the headline check -- this is a *comparison across
    shifts* rather than a level test, and each shift needs its own bootstrap.
    """
    rows = []
    for s in shifts:
        shifted = shift_onset(sample, s)
        try:
            coefs = sun_abraham(shifted, leads, lags)
        except Exception as exc:
            LOG.warning("onset shift %d failed: %s: %s", s, type(exc).__name__, exc)
            continue
        if coefs.empty:
            continue
        draws = cluster_bootstrap_paths(
            shifted, sun_abraham, leads, lags, n_boot=n_boot, seed=seed
        )
        coefs = bootstrap_std_errors(coefs, draws)
        pre = coefs[coefs["rel_time"] < -1]
        post_year = coefs[coefs["rel_time"].between(0, 11)]
        joint = joint_test_from_bootstrap(coefs, draws, label=f"shift_{s}")
        rows.append(
            {
                "onset_shift_months": s,
                "joint_lead_p": joint["p_value"],
                "wald_stat": joint["wald_stat"],
                "n_leads": joint["n_leads"],
                "mean_abs_lead": float(pre["estimate"].abs().mean()) if len(pre) else np.nan,
                "mean_post_year_effect": float(post_year["estimate"].mean())
                if len(post_year)
                else np.nan,
                # How much of the post-period response lands in the first year: the
                # signature of correct timing is a concentrated, immediate response.
                "share_effect_in_first_year": _first_year_share(coefs),
            }
        )
    return pd.DataFrame(rows)


def _first_year_share(coefs: pd.DataFrame) -> float:
    post = coefs[coefs["rel_time"] >= 0]
    if post.empty:
        return np.nan
    total = post["estimate"].abs().sum()
    first = post[post["rel_time"] <= 11]["estimate"].abs().sum()
    return float(first / total) if total > 0 else np.nan


def recommend(near: pd.DataFrame, shifts: pd.DataFrame) -> str:
    """What Phase 5 should do about onset timing, based on the evidence."""
    if near.empty or shifts.empty:
        return "not assessable"

    joint_row = near[near["check"] == "near_onset_joint_test"]
    p = float(joint_row["p_value"].iloc[0]) if len(joint_row) else np.nan
    if not np.isfinite(p):
        return "not assessable"

    if p > 0.05:
        return (
            "GREEN -- no detectable movement in the months immediately before onset; "
            "keep energization as the treatment date"
        )

    baseline = shifts[shifts["onset_shift_months"] == 0]
    best = shifts.loc[shifts["joint_lead_p"].idxmax()] if len(shifts) else None
    if best is not None and best["onset_shift_months"] > 0 and len(baseline):
        improved = best["joint_lead_p"] > float(baseline["joint_lead_p"].iloc[0])
        if improved:
            return (
                f"AMBER -- anticipation detected (near-onset joint p = {p:.3f}). Shifting "
                f"onset {int(best['onset_shift_months'])} months earlier flattens the "
                f"leads (p rises to {best['joint_lead_p']:.3f}). RECOMMEND Phase 5 "
                f"define onset at the interconnection-approval date, not energization."
            )
    return (
        f"RED -- anticipation detected (near-onset joint p = {p:.3f}) and no tested "
        "onset shift resolves it. The pre-period is contaminated; a design that "
        "separates announcement from energization is needed before the leads can be "
        "read as a parallel-trends test."
    )


def run(cfg, sample: IdentificationSample) -> dict[str, pd.DataFrame]:
    if not sample.estimable:
        return {
            "near": not_estimable_row("anticipation_near_onset", sample),
            "shifts": not_estimable_row("anticipation_onset_shift", sample),
        }
    leads = int(cfg.get("estimation.event_study.leads", 12))
    lags = int(cfg.get("estimation.event_study.lags", 24))

    seed = int(cfg.get("seed", 0))
    near = near_onset_test(sample, leads, lags, seed=seed)
    shifts = onset_shift_sensitivity(sample, leads, lags, seed=seed)
    rec = recommend(near, shifts)

    for frame in (near, shifts):
        if not frame.empty:
            frame["source"] = sample.source
            frame["treatment_encoding"] = BINARY
            frame["recommendation"] = rec
            frame["onset_shift_caveat"] = (
                "Shifts are fixed month offsets, NOT observed interconnection-approval "
                "dates (LBNL queue data pending). This measures sensitivity of the "
                "estimand to onset timing, not the effect of a specific milestone."
            )
    return {"near": near, "shifts": shifts, "recommendation": rec}


def main() -> None:
    args = source_argument(base_parser(__doc__)).parse_args()
    cfg = load_config(args.config)
    banner(LOG, f"PHASE 4.4b -- ANTICIPATION  [source={args.source}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    out = run(cfg, sample)

    suffix = "" if sample.source == "real" else f"_{sample.source}"
    near_path = cfg.table(f"anticipation_near_onset{suffix}.csv")
    shift_path = cfg.table(f"anticipation_onset_shift{suffix}.csv")
    out["near"].to_csv(near_path, index=False)
    out["shifts"].to_csv(shift_path, index=False)

    if "rel_time" in out["near"].columns:
        LOG.info("\n%s", out["near"].to_string(index=False))
        LOG.info("\n%s", out["shifts"].drop(columns=["onset_shift_caveat", "recommendation"],
                                            errors="ignore").to_string(index=False))
        LOG.info("RECOMMENDATION: %s", out.get("recommendation"))
    else:
        LOG.warning("NOT ESTIMABLE -- %s", sample.reason)

    for p in (near_path, shift_path):
        LOG.info("wrote %s", p)


if __name__ == "__main__":
    main()
