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

1.  **Near-onset leads.** Test whether the last `anticipation_window` months before
    onset already differ from zero, with the reference period pushed back to
    `anticipation_reference` (k = -4 by default) so the months under test are not
    normalised against a baseline that is itself contaminated. Getting this wrong is the
    standard way this test is run and produces a false all-clear. With few treated
    zones the test is run by **randomization inference across zones** (the same
    placebo-in-space logic as the pre-trends check), because the bootstrap standard
    errors it otherwise relies on are uncalibrated at one or two treated clusters.

2.  **Onset-shift sensitivity.** Redefine onset `s` months earlier -- the stand-in for
    the interconnection-approval date, which is when a forward-looking market would
    react -- and re-estimate. If the leads flatten and the post-period mass concentrates,
    the earlier date is the better treatment timing. The recommendation is recorded,
    never silently applied.

The real panel has no interconnection-approval dates (they would come from the LBNL
queue data, still pending). So the shift is applied as a fixed offset in months and the
result is a statement about timing sensitivity, not about a specific milestone. That
limitation is written into the artifact.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.identification.pretrends import (
    _relabel,
    bootstrap_std_errors,
    callaway_santanna,
    cluster_bootstrap_paths,
    joint_test_from_bootstrap,
    placebo_assignments,
    randomization_joint_test,
    sun_abraham,
    wald_all_zero,
)
from src.identification.sample import (
    BINARY,
    IdentificationSample,
    artifact_suffix,
    not_estimable_row,
    sample_from_args,
    source_argument,
)
from src.utils.config import base_parser, load_config
from src.utils.io import write_csv
from src.utils.logging import banner, get_logger

LOG = get_logger("identification.anticipation")

# Defaults; conf/config.yaml `estimation.event_study` overrides both.
ANTICIPATION_WINDOW = 3
ONSET_SHIFTS = (0, 3, 6, 12)


def _settings(cfg) -> tuple[int, int, int, bool]:
    """(window, reference, few-clusters bar, ...) from config with documented defaults."""
    window = int(cfg.get("estimation.event_study.anticipation_window", ANTICIPATION_WINDOW))
    reference = int(cfg.get("estimation.event_study.anticipation_reference", -(window + 1)))
    if reference >= -window:
        raise ValueError(
            f"anticipation_reference ({reference}) must lie outside the window being "
            f"tested (k = -{window}..-1), otherwise the test normalises against a "
            "possibly contaminated month"
        )
    few_bar = int(cfg.get("estimation.few_treated_clusters", 5))
    return window, reference, few_bar


def _near_onset_estimator(window: int, reference: int):
    """Callaway–Sant'Anna path with the reference pushed back outside the window."""
    base_offset = -reference

    def estimator(s, lead_n, lag_n):
        return callaway_santanna(s, lead_n, lag_n, base_offset=base_offset)

    return estimator


def _near_stat(coefs: pd.DataFrame, window: int) -> float:
    near = coefs[coefs["rel_time"].between(-window, -1)].dropna(subset=["estimate"])
    return float(near["estimate"].abs().max()) if len(near) else np.nan


def near_onset_test(
    sample: IdentificationSample,
    leads: int,
    lags: int,
    window: int = ANTICIPATION_WINDOW,
    reference: int = -(ANTICIPATION_WINDOW + 1),
    *,
    few_clusters: bool,
    n_boot: int = 300,
    seed: int = 0,
    max_assignments: int = 1000,
) -> pd.DataFrame:
    """Are the last `window` months before onset already moving?

    Two inferences are written: the bootstrap Wald test (standard errors from the
    zone-level cluster bootstrap) and the randomization test (largest near-onset lead
    among placebo zone assignments). `few_clusters` decides which carries the verdict.
    """
    estimator = _near_onset_estimator(window, reference)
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
                "reference_period": reference,
            }
        )
    joint = wald_all_zero(near, label="near_onset_joint")
    rows.append(
        {
            "check": "near_onset_joint_test",
            "test": "cluster_bootstrap_wald",
            "p_value": joint["p_value"],
            "reference_period": reference,
            "n_leads": joint["n_leads"],
            "wald_stat": joint["wald_stat"],
            "is_verdict": not few_clusters,
        }
    )

    # Randomization: hand the onset(s) to every other zone and ask how often the
    # largest near-onset lead is at least as big as the observed one.
    rng = np.random.default_rng(seed)
    observed_stat = _near_stat(coefs, window)
    assignments, exact = placebo_assignments(sample, max_assignments=max_assignments, rng=rng)
    stats = []
    for assignment in assignments:
        try:
            stats.append(_near_stat(estimator(_relabel(sample, assignment), leads, lags), window))
        except Exception:
            continue
    arr = np.array([s for s in stats if np.isfinite(s)])
    if arr.size >= 5 and np.isfinite(observed_stat):
        p_ri = (
            float(np.mean(arr >= observed_stat - 1e-12)) if exact
            else float((1 + np.sum(arr >= observed_stat - 1e-12)) / (1 + arr.size))
        )
    else:
        p_ri = np.nan
    rows.append(
        {
            "check": "near_onset_joint_test",
            "test": "randomization",
            "p_value": p_ri,
            "reference_period": reference,
            "n_leads": int(len(near)),
            "max_abs_near_lead": observed_stat,
            "n_assignments": int(arr.size),
            "ri_exact": exact,
            "ri_floor": 1.0 / arr.size if arr.size else np.nan,
            "is_verdict": few_clusters,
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
    few_clusters: bool,
    n_boot: int = 150,
    seed: int = 0,
) -> pd.DataFrame:
    """Re-run the event study with onset moved earlier; does the picture improve?

    Reports, per shift: the joint pre-trends p-value (from whichever test carries the
    verdict at this cluster count), the mean absolute lead, and the mean effect over the
    first year after the (shifted) onset. If moving onset earlier flattens the leads AND
    concentrates the post-period mass, the earlier date is the better timing.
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
        if few_clusters:
            joint = randomization_joint_test(
                shifted, sun_abraham, leads, lags, label="sun_abraham", seed=seed
            )
            test_used = "randomization"
        else:
            draws = cluster_bootstrap_paths(
                shifted, sun_abraham, leads, lags, n_boot=n_boot, seed=seed
            )
            coefs = bootstrap_std_errors(coefs, draws)
            joint = joint_test_from_bootstrap(coefs, draws, label=f"shift_{s}")
            test_used = "cluster_bootstrap_sup_t"
        pre = coefs[coefs["rel_time"] < -1]
        post_year = coefs[coefs["rel_time"].between(0, 11)]
        rows.append(
            {
                "onset_shift_months": s,
                "joint_lead_p": joint.get("p_value"),
                "joint_test": test_used,
                "n_leads": joint.get("n_leads"),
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

    joint_rows = near[(near["check"] == "near_onset_joint_test") & (near["is_verdict"] == True)]  # noqa: E712
    p = float(joint_rows["p_value"].iloc[0]) if len(joint_rows) else np.nan
    test_used = str(joint_rows["test"].iloc[0]) if len(joint_rows) else "n/a"
    if not np.isfinite(p):
        return "not assessable -- the verdict-basis test could not be computed"

    if p > 0.05:
        return (
            f"GREEN -- no detectable movement in the months immediately before onset "
            f"({test_used} p = {p:.3f}); keep energization as the treatment date"
        )

    baseline = shifts[shifts["onset_shift_months"] == 0]
    best = shifts.loc[shifts["joint_lead_p"].idxmax()] if shifts["joint_lead_p"].notna().any() else None
    if best is not None and best["onset_shift_months"] > 0 and len(baseline):
        improved = best["joint_lead_p"] > float(baseline["joint_lead_p"].iloc[0])
        if improved:
            return (
                f"AMBER -- anticipation detected ({test_used} near-onset p = {p:.3f}). Shifting "
                f"onset {int(best['onset_shift_months'])} months earlier flattens the "
                f"leads (p rises to {best['joint_lead_p']:.3f}). RECOMMEND Phase 5 "
                f"define onset at the interconnection-approval date, not energization."
            )
    return (
        f"RED -- anticipation detected ({test_used} near-onset p = {p:.3f}) and no tested "
        "onset shift resolves it. The pre-period is contaminated; a design that "
        "separates announcement from energization is needed before the leads can be "
        "read as a parallel-trends test."
    )


def run(cfg, sample: IdentificationSample) -> dict[str, pd.DataFrame]:
    """Run the anticipation checks on the configured sample and write anticipation{suffix}.csv, the onset-shift sensitivity and the recommendation."""
    if not sample.estimable:
        return {
            "near": not_estimable_row("anticipation_near_onset", sample),
            "shifts": not_estimable_row("anticipation_onset_shift", sample),
        }
    leads = int(cfg.get("estimation.event_study.leads", 12))
    lags = int(cfg.get("estimation.event_study.lags", 24))
    window, reference, few_bar = _settings(cfg)
    few = sample.n_treated_clusters < few_bar

    seed = int(cfg.get("seed", 0))
    near = near_onset_test(
        sample, leads, lags, window, reference, few_clusters=few, seed=seed
    )
    shifts = onset_shift_sensitivity(sample, leads, lags, few_clusters=few, seed=seed)
    rec = recommend(near, shifts)

    for frame in (near, shifts):
        if not frame.empty:
            frame["source"] = sample.source
            frame["treatment_encoding"] = BINARY
            frame["n_treated_clusters"] = sample.n_treated_clusters
            frame["verdict_basis"] = "randomization" if few else "cluster_bootstrap_wald"
            frame["recommendation"] = rec
            frame["onset_shift_caveat"] = (
                "Shifts are fixed month offsets, NOT observed interconnection-approval "
                "dates (LBNL queue data pending). This measures sensitivity of the "
                "estimand to onset timing, not the effect of a specific milestone."
            )
    return {"near": near, "shifts": shifts, "recommendation": rec}


def main() -> None:
    """CLI entry point: sub-phase 4.4b -- anticipation: does price move before the load arrives?."""
    args = source_argument(base_parser(__doc__)).parse_args()
    cfg = load_config(args.config)
    banner(LOG, f"PHASE 4.4b -- ANTICIPATION  [source={args.source}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    out = run(cfg, sample)

    suffix = artifact_suffix(sample)
    near_path = cfg.table(f"anticipation_near_onset{suffix}.csv")
    shift_path = cfg.table(f"anticipation_onset_shift{suffix}.csv")
    write_csv(out["near"], near_path)
    write_csv(out["shifts"], shift_path)

    if "rel_time" in out["near"].columns:
        show = [c for c in ("check", "test", "rel_time", "estimate", "p_value", "n_assignments",
                            "is_verdict") if c in out["near"].columns]
        LOG.info("\n%s", out["near"][show].to_string(index=False))
        LOG.info("\n%s", out["shifts"].drop(columns=["onset_shift_caveat", "recommendation"],
                                            errors="ignore").to_string(index=False))
        LOG.info("RECOMMENDATION: %s", out.get("recommendation"))
    else:
        LOG.warning("NOT ESTIMABLE -- %s", sample.reason)

    for p in (near_path, shift_path):
        LOG.info("wrote %s", p)


if __name__ == "__main__":
    main()
