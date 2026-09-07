"""Sub-phase 4.8 -- the identification verdict report.

Reads every Phase 4 artifact and renders `reports/identification.md`: one GREEN / AMBER
/ RED verdict per assumption, the one-line evidence behind it, and -- for anything not
GREEN -- the concrete design adaptation recommended for Phase 5.

Written for a partner, not a statistician. The rule the whole report follows: **an
assumption that could not be tested is reported as untested, never as satisfied.**
Those are different claims, and collapsing them is the failure mode this phase exists
to prevent.

Every sentence about the treatment is computed from the sample the checks actually
ran on. An earlier version of this report carried prose about a specific series
(Dominion's utility deck, interpolated to months) that outlived the series itself;
nothing here is allowed to describe a treatment the panel no longer contains.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src.identification.sample import (
    IdentificationSample,
    artifact_suffix,
    sample_from_args,
    source_argument,
)
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("report.identification")

GREEN, AMBER, RED, BLOCKED = "GREEN", "AMBER", "RED", "BLOCKED"

# Set from the CLI so every artifact read carries the same suffix the checks wrote.
SUFFIX = ""


@dataclass
class Verdict:
    assumption: str
    estimators: str
    status: str
    evidence: str
    adaptation: str = ""

    @property
    def badge(self) -> str:
        return {
            GREEN: "🟢 GREEN",
            AMBER: "🟡 AMBER",
            RED: "🔴 RED",
            BLOCKED: "⬜ BLOCKED",
        }.get(self.status, self.status)


def _read(cfg: Config, name: str) -> pd.DataFrame | None:
    path = cfg.table(name.replace(".csv", f"{SUFFIX}.csv"))
    if not path.exists():
        return None
    try:
        df = pd.read_csv(path)
    except Exception:
        return None
    return df if not df.empty else None


def _blocked(df: pd.DataFrame | None) -> bool:
    return df is None or ("status" in df.columns and (df["status"] == "not_estimable").all())


def _reason(df: pd.DataFrame | None, default: str) -> str:
    if df is not None and "reason" in df.columns and df["reason"].notna().any():
        return str(df["reason"].dropna().iloc[0])
    return default or (
        "the check wrote no artifact for this run (it was not run, or it raised); "
        "rerun it with the same --tag"
    )


# ---------------------------------------------------------------------------
# one verdict per assumption
# ---------------------------------------------------------------------------


def _driving_lead(cfg: Config, sample: IdentificationSample) -> str:
    """Which single lead drives a sup-t rejection, and in which calendar month.

    A sup-t statistic is a maximum, so a rejection can rest on one anomalous period.
    With few treated zones that is the common case, and naming the month turns an
    abstract RED into something a reader can go and investigate.
    """
    coefs = _read(cfg, "pretrends.csv")
    if coefs is None or "estimator" not in coefs.columns:
        return ""
    leads = coefs[(coefs["estimator"] == "sun_abraham") & (coefs["rel_time"] < -1)]
    leads = leads.dropna(subset=["estimate", "std_error"])
    leads = leads[leads["std_error"] > 0]
    if leads.empty:
        return ""
    t = (leads["estimate"] / leads["std_error"]).abs()
    top = leads.loc[t.idxmax()]
    n_sig = int((t > 2).sum())

    month = ""
    onset = _onset_period(sample)
    if onset is not None:
        month = f" ({onset + int(top['rel_time'])})"
    return (
        f" The statistic is a maximum, and it is driven by k = {int(top['rel_time'])}"
        f"{month} at {top['estimate']:+.1f} $/MWh (|t| = {t.max():.1f}); "
        f"{n_sig} of {len(leads)} leads exceed |t| = 2."
    )


def _onset_period(sample: IdentificationSample):
    """The single treatment cohort, as a pandas Period, when there is exactly one."""
    try:
        cohorts = sample.cohorts
        if len(cohorts) != 1:
            return None
        row = sample.data[sample.data[sample.time_col] == cohorts[0]]
        return pd.Period(str(row["period"].iloc[0]), freq="M") if len(row) else None
    except Exception:
        return None


def verdict_parallel_trends(cfg: Config, sample: IdentificationSample, blocked_reason: str) -> Verdict:
    tests = _read(cfg, "pretrends_joint_test.csv")
    if _blocked(tests):
        return Verdict(
            "Parallel trends",
            "Staggered DiD / event study",
            BLOCKED,
            f"Not testable: {_reason(tests, blocked_reason)}",
            "Rebuild the treatment layer (`make treatment data panel identify`). "
            "Until then no claim about parallel trends is available in either direction.",
        )
    sa = tests[tests["estimator"] == "sun_abraham"]
    basis = sa[sa.get("is_verdict", pd.Series(False, index=sa.index)) == True]  # noqa: E712
    row = basis.iloc[0] if not basis.empty else (sa.iloc[0] if not sa.empty else tests.iloc[0])
    other = sa[(sa.get("test", "") != row.get("test", ""))]
    p, slope_p = row.get("p_value"), row.get("lead_slope_p")
    ok = pd.notna(p) and float(p) > 0.05 and (pd.isna(slope_p) or float(slope_p) > 0.05)
    n_treated = int(row.get("n_treated_clusters", sample.n_treated_clusters))
    if str(row.get("test", "")) == "randomization":
        evidence = (
            f"Randomization across zones (the valid test at {n_treated} treated cluster(s)): "
            f"the largest pre-onset lead, {row.get('max_abs_lead', float('nan')):.1f} $/MWh, is "
            f"matched or exceeded in {p:.0%} of {int(row.get('n_assignments', 0))} placebo "
            f"assignments (p = {p:.3f}; |lead slope| p = {slope_p:.3f}; floor "
            f"{row.get('ri_floor', float('nan')):.3f})."
        )
        if not other.empty and pd.notna(other.iloc[0].get("p_value")):
            evidence += (
                f" The cluster-bootstrap sup-t (p = {float(other.iloc[0]['p_value']):.3f}) is "
                "reported but not used: it is uncalibrated below five treated zones "
                "(pretrends_validation.csv)."
            )
    else:
        evidence = (
            f"Sun–Abraham leads: bootstrap sup-t p = {p:.3f}, precision-weighted lead slope "
            f"p = {slope_p:.3f} ({int(row.get('n_leads', 0))} pre-treatment leads, "
            f"{n_treated} treated zone(s))." + _driving_lead(cfg, sample)
        )
    ramp_caveat = (
        " Read the dose-path caveat in the Bottom line before reading this as a "
        "parallel-trends failure."
        if _dose_is_a_ramp(sample) and not ok
        else ""
    )
    return Verdict(
        "Parallel trends",
        "Staggered DiD / event study",
        GREEN if ok else RED,
        evidence + ramp_caveat,
        ""
        if ok
        else (
            "Leads are not flat. "
            + (
                "With a dose that ramps continuously through an arbitrary threshold "
                "crossing, an event study reports the ramp itself as a pre-trend; the "
                "indicated response is to drop the binarized framing for this treatment "
                "in favour of dose-response or synthetic control, NOT to patch the event "
                "study with zone-specific trends."
                if _dose_is_a_ramp(sample)
                else "Treated and comparison zones were on different paths before onset. "
                "Narrow the comparison set to zones whose pre-period tracks the treated "
                "zone (the synthetic-control donor screen does exactly this), and do not "
                "headline a binary post-period ATT from this encoding."
            )
        ),
    )


def _dose_is_a_ramp(sample: IdentificationSample) -> bool:
    """Does the treated zone already carry a material dose before its 'onset'?

    True when the first evidenced dose in the treated zone exceeds a quarter of the
    threshold: the threshold crossing is then a point on a ramp, not an event, and the
    pre-period is partly treated by construction.
    """
    try:
        threshold = float(sample.meta.get("threshold_gw", 1.0))
        for zone in sample.treated_zones:
            path = sample.data.loc[sample.data[sample.unit_col] == zone, sample.treatment]
            first = path.dropna()
            if len(first) and float(first.iloc[0]) > 0.25 * threshold:
                return True
    except Exception:
        return False
    return False


def verdict_anticipation(cfg: Config, blocked_reason: str) -> Verdict:
    near = _read(cfg, "anticipation_near_onset.csv")
    if _blocked(near):
        return Verdict(
            "No anticipation",
            "Staggered DiD / event study",
            BLOCKED,
            f"Not testable: {_reason(near, blocked_reason)}",
            "Highest-priority check once the treatment exists: capacity auctions clear "
            "against forecast load three delivery years ahead, so anticipation is the "
            "single most likely violation in this setting.",
        )
    rec = str(near["recommendation"].iloc[0]) if "recommendation" in near else ""
    status = GREEN if rec.startswith("GREEN") else (AMBER if rec.startswith("AMBER") else RED)
    joint = near[near["check"] == "near_onset_joint_test"]
    basis = joint[joint.get("is_verdict", pd.Series(False, index=joint.index)) == True]  # noqa: E712
    row = basis.iloc[0] if not basis.empty else (joint.iloc[0] if not joint.empty else None)
    p = float(row["p_value"]) if row is not None else float("nan")
    ref = int(row["reference_period"]) if row is not None and pd.notna(row.get("reference_period")) else -4
    test = str(row.get("test", "")) if row is not None else ""
    if test == "randomization":
        evidence = (
            f"Near-onset leads (k = {ref + 1}..−1, reference k = {ref}): the largest is matched "
            f"or exceeded in {p:.0%} of {int(row.get('n_assignments', 0))} placebo zone "
            f"assignments (randomization p = {p:.3f}). The bootstrap Wald test is reported "
            "alongside but not used at this cluster count."
        )
    else:
        evidence = f"Near-onset leads (reference pushed back to k = {ref}) jointly test p = {p:.3f}."
    return Verdict(
        "No anticipation",
        "Staggered DiD / event study",
        status,
        evidence,
        "" if status == GREEN else rec,
    )


def verdict_staggering(cfg: Config, blocked_reason: str) -> Verdict:
    summary = _read(cfg, "bacon_summary.csv")
    if _blocked(summary):
        return Verdict(
            "Staggered-timing handling",
            "Staggered DiD",
            BLOCKED,
            f"Not testable: {_reason(summary, blocked_reason)}",
            "The design already uses Sun–Abraham and Callaway–Sant'Anna, which never use "
            "an already-treated unit as a control. The Bacon weight quantifies what "
            "naive TWFE would have got wrong; it is a justification, not a gate.",
        )
    bad = float(summary.loc[summary["forbidden"], "weight"].sum())
    n_cohorts = int(summary["n_comparisons"].sum()) if "n_comparisons" in summary else 0
    trivial = " GREEN here is trivially true with a single cohort, not reassuring." if (
        bad == 0 and n_cohorts <= 1
    ) else ""
    return Verdict(
        "Staggered-timing handling",
        "Staggered DiD",
        GREEN,
        f"{bad:.1%} of a naive TWFE estimand would rest on forbidden "
        "already-treated-as-control comparisons. The headline estimators use clean "
        f"controls only, so this is diagnosed rather than suffered.{trivial}",
        "",
    )


def verdict_overlap(cfg: Config, blocked_reason: str) -> Verdict:
    summary = _read(cfg, "overlap_summary.csv")
    if _blocked(summary):
        return Verdict(
            "Overlap / positivity",
            "Double ML",
            BLOCKED,
            f"Not testable: {_reason(summary, blocked_reason)}",
            "Once the dose exists, check the residual v = D − m(X) is non-degenerate "
            "across X and plan to trim to common support if it is not.",
        )
    row = summary.iloc[0]
    v = str(row["verdict"])
    status = GREEN if v.startswith("GREEN") else (AMBER if v.startswith("AMBER") else RED)
    return Verdict(
        "Overlap / positivity",
        "Double ML",
        status,
        f"Cross-fit R² of m(X) = {row['m_cross_fit_r2']:.3f}; "
        f"{row['residual_share_of_dose_variance']:.0%} of dose variance survives X; "
        f"{row['share_obs_in_thin_bins']:.1%} of observations in thin-support bins "
        f"(n = {int(row.get('n_obs', 0)):,} dose cells).",
        "" if status == GREEN else v,
    )


def verdict_ignorability(cfg: Config, blocked_reason: str) -> Verdict:
    oster = _read(cfg, "oster_bound.csv")
    if _blocked(oster):
        return Verdict(
            "Conditional ignorability",
            "Double ML",
            BLOCKED,
            f"Not boundable: {_reason(oster, blocked_reason)}",
            "Untestable in principle. Once estimable, report Oster's δ and treat δ > 1 "
            "as the bar; a δ below 1 means unobservables weaker than the observed "
            "controls could null the effect.",
        )
    primary = oster[oster["is_primary"]]
    row = primary.iloc[0] if not primary.empty else oster.iloc[0]
    v = str(row["verdict"])
    status = GREEN if v.startswith("GREEN") else (AMBER if v.startswith("AMBER") else RED)
    delta = row["delta"]
    delta_txt = f"{delta:.2f}" if pd.notna(delta) else "undefined"
    return Verdict(
        "Conditional ignorability",
        "Double ML",
        status,
        f"Oster δ = {delta_txt} at R²max = {row['r2_max']:.3f} "
        f"(β moves {row['beta_restricted']:.3f} → {row['beta_full']:.3f} as controls enter).",
        "" if status == GREEN else v,
    )


def verdict_nuisance(cfg: Config, blocked_reason: str) -> Verdict:
    diag = _read(cfg, "nuisance_diagnostics.csv")
    if _blocked(diag):
        return Verdict(
            "Well-fit nuisances",
            "Double ML",
            BLOCKED,
            f"Not testable: {_reason(diag, blocked_reason)}",
            "Report cross-fit out-of-fold R² for g(X) and m(X) once the dose exists.",
        )
    v = str(diag["verdict"].iloc[0])
    status = GREEN if v.startswith("GREEN") else (AMBER if v.startswith("AMBER") else RED)
    r2 = ", ".join(
        f"{r['nuisance']} R² = {r['cross_fit_r2']:.3f}" for _, r in diag.iterrows()
    )
    return Verdict(
        "Well-fit nuisances",
        "Double ML",
        status,
        f"{r2}. Cross-fitting leakage-free: {diag['cross_fitting_leakage_free'].iloc[0]}.",
        "" if status == GREEN else v,
    )


def verdict_bad_controls(cfg: Config) -> Verdict:
    """Testable regardless of whether the treatment exists -- and it passes."""
    from src.features.roles import CausalRoles

    roles = CausalRoles.load(cfg)
    control_set = set(roles.control_set)
    forbidden = set(roles.forbidden)
    overlap = sorted(control_set & forbidden)
    return Verdict(
        "No bad controls (mediators/colliders excluded from X)",
        "All estimators",
        GREEN if not overlap else RED,
        f"X is exactly the {len(control_set)} variables tagged `confounder` in "
        f"causal_roles.csv; {len(forbidden)} mediators/colliders/outcomes are excluded "
        f"by construction. Overlap between X and the forbidden set: "
        f"{overlap if overlap else 'none'}. Enforced by tests/test_no_bad_controls.py.",
        "" if not overlap else f"Remove {overlap} from X immediately.",
    )


def _forecast_exposed_zones(panel: pd.DataFrame, sample_end: str, bar: float = 0.05) -> list[str]:
    """PJM zones PJM itself marked up by more than `bar` of base peak by `sample_end`."""
    col = "forecast_dose_share_from2021"
    if col not in panel.columns:
        return []
    pjm = panel[panel["unit_kind"].eq("pjm_zone")]
    if sample_end:
        pjm = pjm[pjm["period"].astype(str) <= str(sample_end)]
    last = pjm.sort_values("period").groupby("zone")[col].last()
    return sorted(last[last > bar].index.tolist())


def verdict_donor_pool(cfg: Config, sample: IdentificationSample, blocked_reason: str) -> Verdict:
    panel_path = REPO_ROOT / str(
        cfg.get("panel_build.outputs.monthly", "data/processed/panel_monthly.parquet")
    )
    if not panel_path.exists():
        return Verdict("Valid donor pool", "Synthetic control", BLOCKED, "panel missing", "")
    panel = pd.read_parquet(panel_path)
    donors = panel[panel["unit_kind"].eq("donor_ba")]
    n_donors = int(donors["zone"].nunique())
    outcome_cov = float(donors["retail_price_usd_mwh"].notna().mean())
    pjm = panel[panel["unit_kind"].eq("pjm_zone")]
    realized = sorted(pjm.loc[pjm["dc_load_gw"].notna(), "zone"].unique().tolist())
    exposed = _forecast_exposed_zones(panel, str(sample.meta.get("sample_end", "")))
    treated = set(sample.treated_zones)
    exposed_untreated = [z for z in exposed if z not in treated]
    realized_untreated = [z for z in realized if z not in treated]
    within = (
        f"Within PJM, {len(realized)} zone(s) carry a realized data-center series "
        f"({', '.join(realized) or 'none'}) and {len(exposed)} were marked up by more "
        f"than 5% of base peak in PJM's own forecast by the sample end "
        f"({', '.join(exposed) or 'none'}). Any of these outside the treated set "
        f"({', '.join(sorted(set(exposed_untreated) | set(realized_untreated))) or 'none'}) "
        f"must be dropped from a within-PJM donor pool: a synthetic treated zone built "
        f"partly from an exposed donor subtracts part of the shock being measured."
    )
    return Verdict(
        "Valid donor pool",
        "Synthetic control",
        AMBER,
        f"{n_donors} non-PJM donor balancing authorities, {outcome_cov:.1%} outcome "
        f"coverage; their data-center exposure is UNMEASURED (no equivalent forecast "
        f"archive was retrieved), so they are assumed clean, not shown clean. {within}",
        "Prefer the within-PJM donor pool screened on PJM's forecast revisions "
        "(docs/donor_pool_assessment.md); report the non-PJM pool as a sensitivity of "
        "unverified cleanliness, and say so.",
    )


def verdict_inference(cfg: Config, sample: IdentificationSample) -> Verdict:
    table = _read(cfg, "inference_strategy.csv")
    n_treated = sample.n_treated_clusters
    n_total = int(sample.data[sample.unit_col].nunique())
    if _blocked(table):
        return Verdict(
            "Inference valid at this cluster count",
            "All estimators",
            AMBER,
            f"{n_total} PJM zones total, {n_treated} ever-treated. The clustering "
            "decision is settled (cluster by zone; wild cluster bootstrap and "
            "randomization inference alongside), but no p-value can be computed yet.",
            "Report the treated-cluster count and the exact randomization floor next to "
            "every p-value in Phase 5.",
        )
    row = table.iloc[0]
    n_assign = int(row.get("n_distinct_assignments", 0) or 0)
    floor = float(row.get("min_attainable_ri_p", float("nan")))
    return Verdict(
        "Inference valid at this cluster count",
        "All estimators",
        AMBER,
        f"{int(row['n_treated_clusters'])} treated cluster(s) of {int(row['n_clusters_total'])}. "
        f"Exact randomization inference has {n_assign} distinct assignments (floor {floor:.3g}); "
        "the cluster-robust t over-rejects and the wild bootstrap under-rejects at this count "
        f"(inference_validation.csv). {row['divergence']}",
        "Report the exact randomization p-value and its floor next to every estimate from "
        "this encoding; treat the analytical p-value as a comparison only.",
    )


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def _treatment_narrative(sample: IdentificationSample) -> list[str]:
    """The paragraph that says exactly what treatment these verdicts are about."""
    meta = sample.meta
    treatment = str(meta.get("treatment", sample.treatment))
    n_zones = int(meta.get("n_zones", sample.data[sample.unit_col].nunique()))
    n_dose_zones = int(meta.get("n_dose_zones", 0))
    n_dose_cells = int(meta.get("n_dose_cells", 0))
    n_treated = sample.n_treated_clusters
    treated = sample.treated_zones
    threshold_label = str(meta.get("threshold_label", meta.get("threshold_gw")))
    excluded = list(meta.get("exclude_zones", []) or [])
    import math

    n_assign = math.comb(n_zones, n_treated) * (
        math.factorial(n_treated) if len(sample.cohorts) > 1 else 1
    ) if n_treated else 0
    ri_floor = 1.0 / n_assign if n_assign else float("nan")

    lines: list[str] = []
    is_realized = treatment.startswith("dc_load")
    if is_realized:
        lines += [
            f"**Treatment: realized data-center load (`{treatment}`).** PJM's own zonal "
            f"\"Historical July Peak\" of data-center load, evidenced for **{n_dose_zones} of "
            f"{n_zones} zones** and at **July resolution only** ({n_dose_cells} zone-months "
            f"carry a value in the estimation sample). The other zones are *missing*, not "
            f"untreated -- PJM shows history only where the utility supplied it -- and are "
            f"used as comparisons on the strength of PJM's forecast revisions showing no "
            f"data-center markup for them, not on a measured zero.",
        ]
    else:
        lines += [
            f"**Treatment: anticipatory forecast dose (`{treatment}`).** The cumulative "
            f"like-for-like revision to PJM's three-year-ahead zonal summer-peak forecast, "
            f"complete for **all {n_zones} zones** ({n_dose_cells} zone-months), stepped at "
            f"each January vintage. RPM capacity auctions clear against this forecast, so for "
            f"the capacity outcome it is the priced quantity itself; for retail price it is a "
            f"leading indicator of load that has not necessarily energized.",
        ]
    lines += [
        "",
        f"**Binary encoding for the event-study checks:** onset = first month the dose "
        f"reaches **{threshold_label}**. That yields **{n_treated} treated zone(s)**"
        + (f": {', '.join(treated)}" if treated else "")
        + (
            f". With {n_treated} treated cluster(s) the cluster-robust t is not credible and "
            "the wild bootstrap has little power (measured in `inference_validation.csv`); "
            "exact randomization inference over which zones are treated is the honest test, "
            f"with {n_assign} distinct assignments and a floor of **{ri_floor:.3g}**."
        )
        + (f" Comparison set excludes {', '.join(excluded)}." if excluded else ""),
    ]
    if treated:
        for zone in treated:
            path = sample.data.loc[sample.data[sample.unit_col] == zone]
            dosed = path.dropna(subset=[sample.treatment]).sort_values(sample.time_col)
            if dosed.empty:
                continue
            first, last = dosed.iloc[0], dosed.iloc[-1]
            unit = "GW" if sample.treatment.endswith("_gw") else ""
            cohort = _onset_period(sample) if len(treated) == 1 else None
            onset_txt = f" Onset under this encoding: **{cohort}**." if cohort else ""
            lines += [
                "",
                f"Dose path, {zone}: {first[sample.treatment]:.3g} {unit} at "
                f"{first['period']} → {last[sample.treatment]:.3g} {unit} at "
                f"{last['period']}, over {len(dosed)} evidenced observations.{onset_txt}",
            ]
    if _dose_is_a_ramp(sample):
        lines += [
            "",
            "**Dose-path caveat.** The treated zone already carries a material dose at its "
            "first evidenced observation, so the threshold crossing is a point on a ramp, "
            "not an event, and the 'pre-period' is partly treated by construction. The "
            "pre-trends and anticipation checks below are therefore **partly mechanical**: "
            "an event study asked to find a discontinuity in a ramp reports the ramp. That "
            "is a misspecification of the binarized design for this treatment, not "
            "independent evidence against parallel trends, and it argues for a dose-response "
            "or synthetic-control framing over an event study.",
        ]
    return lines


def _validation_section(cfg: Config) -> list[str]:
    """Plain-language lines computed from pretrends_validation.csv and inference_validation.csv."""
    lines: list[str] = []
    # The validation tables are not suffixed per run; read them directly.
    pre = pd.read_csv(cfg.table("pretrends_validation.csv")) if cfg.table("pretrends_validation.csv").exists() else None
    inf = pd.read_csv(cfg.table("inference_validation.csv")) if cfg.table("inference_validation.csv").exists() else None
    if pre is not None and "test" in pre.columns:
        null = pre[pre["parallel_trends_true"]]
        lines.append("**Pre-trends tests, false-positive rate on true-null panels** (target about 0.05):")
        lines.append("")
        lines.append("| test | 1 treated unit | 2 treated | 10 treated |")
        lines.append("|---|---|---|---|")
        for test in ("cluster_bootstrap_sup_t", "randomization", "unclustered_wald"):
            sub = null[null["test"] == test]
            cells = []
            for n in (1, 2, 10):
                r = sub[sub["n_treated"] == n]
                cells.append(f"{float(r['flag_rate'].iloc[0]):.0%}" if len(r) else "—")
            lines.append(f"| {test} | " + " | ".join(cells) + " |")
        power = pre[(~pre["parallel_trends_true"]) & (pre["trend_strength"] == 0.6)]
        det = {t_: {int(n): float(power[(power['test'] == t_) & (power['n_treated'] == n)]['flag_rate'].iloc[0])
                    for n in (1, 2, 10) if len(power[(power['test'] == t_) & (power['n_treated'] == n)])}
               for t_ in ("cluster_bootstrap_sup_t", "randomization")}
        lines.append("")
        lines.append(
            "Detection of a 0.6 $/MWh-per-month pre-trend: "
            + "; ".join(
                f"{t_}: " + ", ".join(f"{k} treated {v:.0%}" for k, v in sorted(d.items()))
                for t_, d in det.items() if d
            )
            + ". This is why the verdict basis switches to randomization inference below "
            f"{int(cfg.get('estimation.few_treated_clusters', 5))} treated zones, and why the "
            "unclustered Wald test is kept only as the record of a defect."
        )
    else:
        lines.append("_pretrends_validation.csv not found; run `make identify-validate`._")
    if inf is not None and "method" in inf.columns:
        lines.append("")
        lines.append("**Inference methods, rejection rate at the 5% level** (true null / 1.5-SD effect):")
        lines.append("")
        lines.append("| method | 1 treated | 2 treated | 4 treated |")
        lines.append("|---|---|---|---|")
        for method in sorted(inf["method"].unique()):
            cells = []
            for n in (1, 2, 4):
                r0 = inf[(inf["method"] == method) & (inf["n_treated_clusters"] == n) & (inf["true_effect"] == 0)]
                r1 = inf[(inf["method"] == method) & (inf["n_treated_clusters"] == n) & (inf["true_effect"] > 0)]
                cells.append(
                    f"{float(r0['reject_rate_5pct'].iloc[0]):.0%} / {float(r1['reject_rate_5pct'].iloc[0]):.0%}"
                    if len(r0) and len(r1) else "—"
                )
            lines.append(f"| {method} | " + " | ".join(cells) + " |")
        lines.append("")
        lines.append(
            "The cluster-robust t rejects true nulls far too often with one or two treated "
            "clusters; the restricted wild bootstrap holds size but has little power there; "
            "randomization inference holds size exactly and is coarse (its floor is one over "
            "the number of assignments). Earlier text in this repository claimed a wild-"
            "bootstrap floor of 2^-G; that claim was false and is retracted (AUDIT.md S2-1)."
        )
    else:
        lines.append("_inference_validation.csv not found; run `make identify-validate`._")
    return lines


def build(cfg: Config, sample: IdentificationSample) -> str:
    # The full reason is stated once, in the bottom line. Repeating it verbatim in
    # every row of a nine-row table buries the verdicts it is supposed to explain.
    blocked_reason = (
        "no usable treatment series in the panel (see Bottom line)" if sample.reason else ""
    )

    verdicts = [
        verdict_parallel_trends(cfg, sample, blocked_reason),
        verdict_anticipation(cfg, blocked_reason),
        verdict_staggering(cfg, blocked_reason),
        verdict_overlap(cfg, blocked_reason),
        verdict_ignorability(cfg, blocked_reason),
        verdict_nuisance(cfg, blocked_reason),
        verdict_bad_controls(cfg),
        verdict_donor_pool(cfg, sample, blocked_reason),
        verdict_inference(cfg, sample),
    ]

    counts = {s: sum(1 for v in verdicts if v.status == s) for s in (GREEN, AMBER, RED, BLOCKED)}
    n_blocked = counts[BLOCKED]
    n_treated = sample.n_treated_clusters
    tag = str(sample.meta.get("tag") or "")

    lines = [
        "# Identification: is this design credible?" + (f" (run: {tag})" if tag else ""),
        "",
        "_Phase 4. This report contains **no treatment-effect estimates** — that is Phase 5. "
        "Its job is to say, in advance, whether a Phase 5 number would be worth believing._",
        "",
        "## Bottom line",
        "",
    ]

    if n_blocked:
        blocked_names = ", ".join(v.assumption for v in verdicts if v.status == BLOCKED)
        why = str(sample.reason or blocked_reason or "").strip()
        lines += [
            f"**The continuous-dose arm cannot be assessed on this sample.** {n_blocked} of "
            f"{len(verdicts)} assumptions are untestable ({blocked_names})"
            + (f": {why}" if why else ".")
            + f" The remaining {len(verdicts) - n_blocked} are assessed below; they cover the "
            "binary event-study and synthetic-control arms, which is what this run is for.",
            "",
            "**Untested is not the same as satisfied.** Nothing below claims an "
            "assumption holds.",
            "",
        ]
    else:
        lines += [
            f"{counts[GREEN]} GREEN, {counts[AMBER]} AMBER, {counts[RED]} RED across "
            f"{len(verdicts)} assumptions — but the tally is not the headline. What the "
            "treatment actually is, and how many clusters carry it, governs everything below.",
            "",
            *_treatment_narrative(sample),
            "",
            "**What that implies for the estimator set:**",
            "",
            f"- **Binary staggered DiD / event study on this encoding:** G = {n_treated}. "
            + (
                "Below five treated zones the cluster-robust interval is not credible and the "
                "wild bootstrap has little power, so the arm is a diagnostic with exact "
                "randomization inference, not a headline."
                if n_treated < int(cfg.get("estimation.few_treated_clusters", 5))
                else "Enough treated clusters for the cluster bootstrap to be informative; "
                "randomization inference is still reported alongside."
            ),
            "- **Continuous-dose DML:** identified off within-zone, over-time variation "
            "(zone and period effects partialled out). Whether that variation is rich "
            "enough is what the overlap and nuisance rows below measure, and the number of "
            "zones with any dose variation is the effective cluster count for it.",
            "- **Synthetic control on the flagship treated zone:** inference from donor "
            "permutation, which does not need many treated clusters -- provided the donor "
            "pool is measured clean (see the donor-pool row).",
            "",
        ]

    lines += [
        "## Verdict by assumption",
        "",
        "| Assumption | Estimator it protects | Verdict | Evidence |",
        "|---|---|---|---|",
    ]
    for v in verdicts:
        evidence = v.evidence.replace("|", "\\|")
        lines.append(f"| {v.assumption} | {v.estimators} | {v.badge} | {evidence} |")

    adaptations = [v for v in verdicts if v.adaptation]
    if adaptations:
        lines += ["", "## Recommended adaptations for Phase 5", ""]
        for v in adaptations:
            lines.append(f"- **{v.assumption}** ({v.badge}) — {v.adaptation}")

    lines += [
        "",
        "## Do the checks themselves work?",
        "",
        "A check that has never been shown to fail is not evidence. Every module runs "
        "against two sources: the real panel, and panels whose truth is known by "
        "construction. The tables below are regenerated by `make identify-validate`; the "
        "sentences are computed from them, not typed.",
        "",
        *_validation_section(cfg),
        "",
        "## Design decisions recorded in `conf/config.yaml`",
        "",
        f"1. **Primary arm: `{cfg.get('estimation.primary_arm', 'n/a')}`.** "
        f"`{', '.join(cfg.get('estimation.underpowered_arms', []) or [])}` are listed as "
        "underpowered on the realized binary encoding — they still triangulate, but their "
        "p-values are read against the exact randomization floor, never as headline evidence.",
        f"2. **Estimation sample ends `{cfg.get('estimation.sample_end', 'n/a')}`** "
        f"({sample.meta.get('rows_dropped_after_sample_end', 0)} zone-months after it "
        "dropped). This truncates the estimation sample, not the panel — one config key "
        "reverses it.",
        "",
        "## What Phase 5 must carry forward",
        "",
        "- **Two treatment encodings, never conflated.** The event study and Bacon "
        "diagnostics use the binarized onset; the DML checks use the continuous dose. "
        "Every table in this phase records which, in a `treatment_encoding` column.",
        "- **Realized and anticipatory doses are separate estimands.** The realized July "
        "peak speaks to energized load and the retail outcome; the forecast dose speaks to "
        "what the capacity auction priced. They are never merged into one column.",
        "- **Cluster by zone, and do not trust the analytical p-value.** With ~20 zones "
        "and fewer treated, cluster-robust asymptotics over-reject. Wild cluster "
        "bootstrap and randomization inference are the reported basis.",
        "- **X is not hand-assembled.** It is exactly `role == confounder` in "
        "`causal_roles.csv`. The mediators — system load, realized generation shares, "
        "LMP, capacity price — stay out at every lag.",
        "",
        f"_Generated by `src/report/identification.py`. Panel: "
        f"{sample.meta.get('n_zones')} PJM zones, "
        f"{sample.data[sample.time_col].nunique()} months, "
        f"treatment `{sample.treatment}`, {sample.n_treated_clusters} ever-treated._",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    """CLI entry point: sub-phase 4.8 -- the identification verdict report."""
    global SUFFIX
    args = source_argument(base_parser(__doc__)).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 4.8 -- IDENTIFICATION VERDICT")

    sample = sample_from_args(cfg, args)
    SUFFIX = artifact_suffix(sample)
    LOG.info(sample.describe())

    text = build(cfg, sample)
    destination = Path(cfg.dir("reports")) / f"identification{SUFFIX}.md"
    destination.write_text(text)
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
