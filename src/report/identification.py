"""Sub-phase 4.8 -- the identification verdict report.

Reads every Phase 4 artifact and renders `reports/identification.md`: one GREEN / AMBER
/ RED verdict per assumption, the one-line evidence behind it, and -- for anything not
GREEN -- the concrete design adaptation recommended for Phase 5.

Written for a partner, not a statistician. The rule the whole report follows: **an
assumption that could not be tested is reported as untested, never as satisfied.**
Those are different claims, and collapsing them is the failure mode this phase exists
to prevent.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src.identification.sample import load_real
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("report.identification")

GREEN, AMBER, RED, BLOCKED = "GREEN", "AMBER", "RED", "BLOCKED"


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
    path = cfg.table(name)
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
    return default


# ---------------------------------------------------------------------------
# one verdict per assumption
# ---------------------------------------------------------------------------


def _driving_lead(cfg: Config) -> str:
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
    onset = _onset_period(cfg)
    if onset is not None:
        month = f" ({onset + int(top['rel_time'])})"
    return (
        f" The statistic is a maximum, and it is driven by k = {int(top['rel_time'])}"
        f"{month} at {top['estimate']:+.1f} $/MWh (|t| = {t.max():.1f}); "
        f"{n_sig} of {len(leads)} leads exceed |t| = 2."
    )


def _onset_period(cfg: Config):
    """The single treatment cohort, as a pandas Period, when there is exactly one."""
    try:
        sample = load_real(cfg)
        cohorts = sample.cohorts
        if len(cohorts) != 1:
            return None
        row = sample.data[sample.data[sample.time_col] == cohorts[0]]
        return pd.Period(str(row["period"].iloc[0]), freq="M") if len(row) else None
    except Exception:
        return None


def verdict_parallel_trends(cfg: Config, blocked_reason: str) -> Verdict:
    tests = _read(cfg, "pretrends_joint_test.csv")
    if _blocked(tests):
        return Verdict(
            "Parallel trends",
            "Staggered DiD / event study",
            BLOCKED,
            f"Not testable: {blocked_reason}",
            "Curate `data/reference/dc_load_events.csv`, rerun `make data panel identify`. "
            "Until then no claim about parallel trends is available in either direction.",
        )
    sa = tests[tests["estimator"] == "sun_abraham"]
    row = sa.iloc[0] if not sa.empty else tests.iloc[0]
    p, slope_p = row.get("p_value"), row.get("lead_slope_p")
    ok = pd.notna(p) and float(p) > 0.05 and (pd.isna(slope_p) or float(slope_p) > 0.05)
    driver = _driving_lead(cfg)
    return Verdict(
        "Parallel trends",
        "Staggered DiD / event study",
        GREEN if ok else RED,
        f"Sun–Abraham leads: bootstrap sup-t p = {p:.3f}, "
        f"precision-weighted lead slope p = {slope_p:.3f} "
        f"({int(row.get('n_leads', 0))} pre-treatment leads, "
        f"{int(row.get('n_treated_clusters', 0))} treated zone(s))."
        + driver
        + " See the smooth-ramp caveat in the Bottom line before reading this as a "
        "parallel-trends failure.",
        ""
        if ok
        else "Leads are not flat. But read the smooth-ramp caveat first: with a "
        "continuously ramping dose and an arbitrary threshold crossing, an event study "
        "will report the ramp itself as a pre-trend. The indicated response is to drop "
        "the binarized event-study framing for this treatment in favour of "
        "dose-response or synthetic control, NOT to patch the event study with "
        "zone-specific trends.",
    )


def verdict_anticipation(cfg: Config, blocked_reason: str) -> Verdict:
    near = _read(cfg, "anticipation_near_onset.csv")
    if _blocked(near):
        return Verdict(
            "No anticipation",
            "Staggered DiD / event study",
            BLOCKED,
            f"Not testable: {blocked_reason}",
            "Highest-priority check once the treatment exists: capacity auctions clear "
            "against forecast load three delivery years ahead, so anticipation is the "
            "single most likely violation in this setting.",
        )
    rec = str(near["recommendation"].iloc[0]) if "recommendation" in near else ""
    status = GREEN if rec.startswith("GREEN") else (AMBER if rec.startswith("AMBER") else RED)
    joint = near[near["check"] == "near_onset_joint_test"]
    p = float(joint["p_value"].iloc[0]) if not joint.empty else float("nan")
    return Verdict(
        "No anticipation",
        "Staggered DiD / event study",
        status,
        f"Near-onset leads (reference pushed back to k = −4) jointly test p = {p:.3f}.",
        "" if status == GREEN else rec,
    )


def verdict_staggering(cfg: Config, blocked_reason: str) -> Verdict:
    summary = _read(cfg, "bacon_summary.csv")
    if _blocked(summary):
        return Verdict(
            "Staggered-timing handling",
            "Staggered DiD",
            BLOCKED,
            f"Not testable: {blocked_reason}",
            "The design already uses Sun–Abraham and Callaway–Sant'Anna, which never use "
            "an already-treated unit as a control. The Bacon weight quantifies what "
            "naive TWFE would have got wrong; it is a justification, not a gate.",
        )
    bad = float(summary.loc[summary["forbidden"], "weight"].sum())
    return Verdict(
        "Staggered-timing handling",
        "Staggered DiD",
        GREEN,
        f"{bad:.1%} of a naive TWFE estimand would rest on forbidden "
        "already-treated-as-control comparisons. The headline estimators use clean "
        "controls only, so this is diagnosed rather than suffered.",
        "",
    )


def verdict_overlap(cfg: Config, blocked_reason: str) -> Verdict:
    summary = _read(cfg, "overlap_summary.csv")
    if _blocked(summary):
        return Verdict(
            "Overlap / positivity",
            "Double ML",
            BLOCKED,
            f"Not testable: {blocked_reason}",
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
        f"{row['share_obs_in_thin_bins']:.1%} of observations in thin-support bins.",
        "" if status == GREEN else v,
    )


def verdict_ignorability(cfg: Config, blocked_reason: str) -> Verdict:
    oster = _read(cfg, "oster_bound.csv")
    if _blocked(oster):
        return Verdict(
            "Conditional ignorability",
            "Double ML",
            BLOCKED,
            f"Not boundable: {blocked_reason}",
            "Untestable in principle. Once estimable, report Oster's δ and treat δ > 1 "
            "as the bar; a δ below 1 means unobservables weaker than the observed "
            "controls could null the effect.",
        )
    primary = oster[oster["is_primary"]]
    row = primary.iloc[0] if not primary.empty else oster.iloc[0]
    v = str(row["verdict"])
    status = GREEN if v.startswith("GREEN") else (AMBER if v.startswith("AMBER") else RED)
    return Verdict(
        "Conditional ignorability",
        "Double ML",
        status,
        f"Oster δ = {row['delta']:.2f} at R²max = {row['r2_max']:.3f} "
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
            f"Not testable: {blocked_reason}",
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


def verdict_donor_pool(cfg: Config, blocked_reason: str, treatment_known: bool) -> Verdict:
    panel_path = REPO_ROOT / str(
        cfg.get("panel_build.outputs.monthly", "data/processed/panel_monthly.parquet")
    )
    if not panel_path.exists():
        return Verdict("Valid donor pool", "Synthetic control", BLOCKED, "panel missing", "")
    panel = pd.read_parquet(panel_path)
    donors = panel[panel["unit_kind"].eq("donor_ba")]
    n_donors = int(donors["zone"].nunique())
    treated_donors = (
        int(donors.loc[donors["dc_load_gw"].fillna(0) > 0, "zone"].nunique())
        if "dc_load_gw" in donors
        else 0
    )
    outcome_cov = float(donors["retail_price_usd_mwh"].notna().mean())
    caveat = (
        "The zero is uninformative: the curated events file only covers DOM, so no "
        "donor could have shown load even if it hosts data centers "
        "(see docs/treatment_coverage.md)."
        if treatment_known
        else f"The treatment series that would verify it does not exist ({blocked_reason})."
    )
    return Verdict(
        "Valid donor pool",
        "Synthetic control",
        AMBER,
        f"{n_donors} non-PJM donor balancing authorities, {outcome_cov:.1%} outcome "
        f"coverage, {treated_donors} with any recorded data-center load. Donors were "
        "selected for minimal data-center growth, but that selection remains an "
        f"assumption rather than a measurement. {caveat}",
        "Screen donors for data-center growth from an independent source before the "
        "synthetic control is run. A donor that quietly hosts data centers biases the "
        "estimate toward zero, and this is now the study's primary arm.",
    )


def verdict_inference(cfg: Config, sample) -> Verdict:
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
            "Report the treated-cluster count next to every p-value in Phase 5, and "
            "state the wild-bootstrap p-value floor of 2^−G explicitly.",
        )
    row = table.iloc[0]
    return Verdict(
        "Inference valid at this cluster count",
        "All estimators",
        AMBER,
        f"{int(row['n_treated_clusters'])} treated cluster(s); smallest attainable "
        f"wild-bootstrap p = {row['min_attainable_wcb_p']:.4g}. {row['divergence']}",
        "Headline the wild cluster bootstrap p-value, not the analytical one.",
    )


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def build(cfg: Config) -> str:
    sample = load_real(cfg)
    # The full reason is stated once, in the bottom line. Repeating it verbatim in
    # every row of a nine-row table buries the verdicts it is supposed to explain.
    blocked_reason = (
        "no treatment series in the panel (see Bottom line)" if sample.reason else ""
    )

    verdicts = [
        verdict_parallel_trends(cfg, blocked_reason),
        verdict_anticipation(cfg, blocked_reason),
        verdict_staggering(cfg, blocked_reason),
        verdict_overlap(cfg, blocked_reason),
        verdict_ignorability(cfg, blocked_reason),
        verdict_nuisance(cfg, blocked_reason),
        verdict_bad_controls(cfg),
        verdict_donor_pool(cfg, blocked_reason, sample.estimable),
        verdict_inference(cfg, sample),
    ]

    counts = {s: sum(1 for v in verdicts if v.status == s) for s in (GREEN, AMBER, RED, BLOCKED)}
    n_blocked = counts[BLOCKED]
    n_treated = sample.n_treated_clusters
    n_zones = int(sample.data[sample.unit_col].nunique())

    lines = [
        "# Identification: is this design credible?",
        "",
        "_Phase 4. This report contains **no treatment-effect estimates** — that is Phase 5. "
        "Its job is to say, in advance, whether a Phase 5 number would be worth believing._",
        "",
        "## Bottom line",
        "",
    ]

    if n_blocked:
        lines += [
            f"**The design cannot yet be assessed on real data.** {n_blocked} of "
            f"{len(verdicts)} assumptions are untestable right now for a single upstream "
            "reason: `data/reference/dc_load_events.csv` holds no curated data-center "
            "load events, so the treatment variable does not exist in the panel. Phase 3 "
            "wrote those columns as **missing rather than zero**, which was the right "
            "call — zero would assert that no data center energized anywhere in PJM "
            "between 2015 and 2026.",
            "",
            "Everything else in the panel is real and complete: 4,416 zone-months, "
            "99.3% outcome coverage, and all 12 confounders fully populated. The gap is "
            "the treatment alone.",
            "",
            "**Untested is not the same as satisfied.** Nothing below claims an "
            "assumption holds. The checks themselves are built, validated against panels "
            "with known truth, and run for real the moment the events file is populated.",
            "",
        ]
    else:
        lines += [
            f"{counts[GREEN]} GREEN, {counts[AMBER]} AMBER, {counts[RED]} RED across "
            f"{len(verdicts)} assumptions — but the tally is not the headline.",
            "",
            f"**Only {n_treated} of {n_zones} PJM zones has a documented treatment "
            "series.** The curated events file covers Dominion (DOM) alone, because it "
            "is the only zone for which a realised, citable data-center load history "
            "could be found; `docs/treatment_coverage.md` records what was searched and "
            "rejected. That single fact governs everything below:",
            "",
            f"- **Inference is bounded by design, not by data.** With {n_treated} "
            f"treated cluster the wild cluster bootstrap admits only 2^{n_treated} "
            "distinct draws, so no p-value below "
            f"**{2.0 ** -n_treated:.2g}** is attainable at any effect size. Nothing in "
            "a clustered panel design can be significant here.",
            "- **The staggered-DiD arm is not viable.** One cohort means no staggering: "
            "the Goodman–Bacon decomposition finds 0% forbidden weight because there "
            "are no two-cohort comparisons to make. GREEN there is trivially true, not "
            "reassuring.",
            "- **The DML arm is barely identified.** A dose that is nonzero in one zone "
            "is close to collinear with that zone's fixed effect; what remains is "
            "within-DOM variation over time, which is exactly what the pre-trends "
            "check flags below.",
            "- **Synthetic control on DOM is the credible arm**, and the one "
            "`conf/config.yaml` already names. Its inference comes from "
            "donor-permutation RMSPE ratios, which do not need many treated clusters.",
            "",
            "### One caveat that changes how the two REDs should be read",
            "",
            "The DOM treatment is a **smooth ten-year ramp** (0.54 GW in 2015-01 to "
            "3.58 GW in 2024-12), not an event. The 1.0 GW threshold crossing at "
            "2018-05 is an arbitrary point on that ramp, and the published series is "
            "annual, interpolated to months — so onset timing is resolved to roughly "
            "±6 months at best.",
            "",
            "This means the pre-trends and anticipation REDs are **partly mechanical**: "
            "the \"pre-period\" already carries 0.54–1.0 GW of treatment. An event "
            "study asked to find a discontinuity in a smooth ramp will detect the ramp "
            "and report it as a pre-trend. That is a misspecification of the binarized "
            "design for this treatment, not independent evidence that parallel trends "
            "fails — and it is a further argument for a dose-response or "
            "synthetic-control framing over an event study.",
            "",
        ]

    lines += [
        "## Verdict by assumption",
        "",
        "| Assumption | Estimator it protects | Verdict | Evidence |",
        "|---|---|---|---|",
    ]
    for v in verdicts:
        lines.append(f"| {v.assumption} | {v.estimators} | {v.badge} | {v.evidence} |")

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
        "construction. That validation caught two defects that would each have produced "
        "a confident, wrong verdict:",
        "",
        "1. **Unclustered standard errors.** `pyfixest`'s saturated (Sun–Abraham) event "
        "study returns iid standard errors unless `cluster=` is passed. Left unclustered, "
        "the pre-trends check flagged **80% of true-null panels**.",
        "2. **Miscalibrated joint test.** Even clustered, the aggregated Sun–Abraham "
        "standard errors are about **2.5× too small** (measured against 60 draws from a "
        "known null; the point estimates are unbiased). The joint test now uses a "
        "zone-level cluster bootstrap and a sup-t statistic, which inverts no covariance "
        "matrix and so avoids the small-sample inflation a bootstrap Wald form suffers.",
        "",
        "Current calibration on purpose-built panels is in "
        "`results/tables/pretrends_validation.csv`.",
        "",
        "## Design decisions taken as a result of this phase",
        "",
        "Both are recorded in `conf/config.yaml` under `estimation`, so the reasoning "
        "travels with the number.",
        "",
        f"1. **Primary arm: `{cfg.get('estimation.primary_arm', 'n/a')}`.** With "
        f"{n_treated} treated zone the panel arms cannot carry a headline. "
        f"`{', '.join(cfg.get('estimation.underpowered_arms', []) or [])}` are reported "
        "as explicitly underpowered cross-checks — they still triangulate, but their "
        "p-values must never be read as evidence when the attainable floor is "
        f"{2.0 ** -n_treated:.2g}.",
        f"2. **Estimation sample ends `{cfg.get('estimation.sample_end', 'n/a')}`.** "
        "The treatment is observed only through then; later months would carry a "
        "knowingly flat dose. This truncates the estimation sample, not the panel — "
        "one config key reverses it.",
        "",
        "## What Phase 5 must carry forward",
        "",
        "- **Two treatment encodings, never conflated.** The event study and Bacon "
        "diagnostics use the binarized onset; DML uses the continuous dose. Every table "
        "in this phase records which, in a `treatment_encoding` column.",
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
        f"{sample.n_treated_clusters} ever-treated._",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 4.8 -- IDENTIFICATION VERDICT")

    text = build(cfg)
    destination = Path(cfg.dir("reports")) / "identification.md"
    destination.write_text(text)
    LOG.info("wrote %s", destination)


if __name__ == "__main__":
    main()
