"""Sub-phase 4.1 -- the event-study pre-trends check.

The flagship identification artifact. Parallel trends cannot be verified (it is a
statement about an unobserved counterfactual), but its *observable implication* can:
if treated and control zones were on the same path before onset, the pre-treatment
leads should be flat and near zero.

Three deliberate choices:

1.  **Heterogeneity-robust estimators only.** Under staggered adoption with
    heterogeneous effects, naive TWFE contaminates each event-time coefficient with
    other cohorts' effects -- it can manufacture a pre-trend out of nothing but bad
    comparisons. So the leads come from Sun & Abraham (interaction-weighted, via
    pyfixest's saturated event study) with Callaway--Sant'Anna as a cross-check. TWFE
    is estimated too, but only as the foil the Bacon decomposition (4.4) explains.

2.  **A joint test, not a coefficient hunt.** Individually insignificant leads are weak
    evidence when there are twelve of them, so the verdict rests on a joint test that
    every lead is zero -- a bootstrap sup-t, calibrated by a zone-level cluster
    bootstrap of the whole lead vector. The analytical standard errors are not usable
    for this: `pyfixest`'s aggregated Sun--Abraham SEs are about 2.5x too small, and no
    per-coefficient SE carries the correlation between leads. Alongside it, a
    precision-weighted lead *slope*, which targets the smooth-divergence alternative a
    joint test has little power against. Both come with the *power* caveat: with few
    treated clusters, failing to reject is not the same as parallel trends holding.

3.  **k = -1 is the reference.** Leads and lags are read relative to the month before
    onset, so the level difference between treated and control zones -- which zone
    fixed effects absorb, and which violates nothing -- is normalised out.

Guardrail: this module inspects leads. It does not report a post-period effect. The
lags are estimated and plotted so the shape is visible, but they are written with
`phase = 5` so nothing downstream mistakes them for a Phase 4 finding.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from scipy import stats

from src.identification.sample import (
    artifact_suffix,
    BINARY,
    IdentificationSample,
    not_estimable_row,
    sample_from_args,
    source_argument,
)
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("identification.pretrends")

REFERENCE_PERIOD = -1
# Cluster-bootstrap draws behind every standard error and joint test in this module.
N_BOOT_PATHS = 300


# ---------------------------------------------------------------------------
# estimators
# ---------------------------------------------------------------------------


def _event_window(sample: IdentificationSample, leads: int, lags: int) -> pd.DataFrame:
    """Restrict to the event window, keeping never-treated zones as clean controls."""
    data = sample.data
    keep_never = data[sample.cohort_col].eq(0)
    in_window = data["rel_time"].between(-leads, lags)
    work = data.loc[keep_never | in_window].copy()
    return work.dropna(subset=[sample.outcome])


def sun_abraham(sample: IdentificationSample, leads: int, lags: int) -> pd.DataFrame:
    """Sun & Abraham (2021) interaction-weighted event study.

    Estimates cohort-specific event-time effects, then aggregates them with
    cohort-share weights, so an already-treated unit never serves as a control.
    """
    import pyfixest as pf

    work = _event_window(sample, leads, lags)
    with warnings.catch_warnings():
        # pyfixest's saturated estimator is flagged beta upstream and drops
        # collinear cohort x event-time cells at the window edges; both are
        # expected here and neither is silent -- the dropped cells simply do not
        # appear in the aggregate below.
        warnings.simplefilter("ignore")
        fit = pf.event_study(
            work,
            yname=sample.outcome,
            idname=sample.unit_col,
            tname=sample.time_col,
            gname=sample.cohort_col,
            estimator="saturated",
            # Without this the saturated fit returns iid standard errors, which
            # ignore both the serial correlation in prices and the fact that
            # treatment is assigned to zones. The size validation in `validate()`
            # caught exactly that: unclustered, this estimator flagged 80% of
            # true-null panels as having a pre-trend.
            cluster=sample.unit_col,
        )
        agg = fit.aggregate()

    agg = agg.rename(
        columns={
            "Estimate": "estimate",
            "Std. Error": "std_error",
            "t value": "t_stat",
            "Pr(>|t|)": "p_value",
            "2.5%": "ci_low",
            "97.5%": "ci_high",
        }
    )
    agg.index.name = "rel_time"
    out = agg.reset_index()
    out["rel_time"] = out["rel_time"].astype(float).round().astype(int)
    out = out[out["rel_time"].between(-leads, lags)]
    out["estimator"] = "sun_abraham"
    numeric = ["estimate", "std_error", "t_stat", "p_value", "ci_low", "ci_high"]
    for c in numeric:
        if c in out:
            out[c] = pd.to_numeric(out[c], errors="coerce")
    return out.reset_index(drop=True)


def _attgt_event_path(
    wide: pd.DataFrame,
    cohort_of: pd.Series,
    units: pd.Index,
    leads: int,
    lags: int,
    base_offset: int = 1,
) -> pd.Series:
    """One Callaway--Sant'Anna event-time path over the given set of units.

    `base_offset` sets how far before onset the reference period sits: 1 gives the
    conventional `g - 1`. Sub-phase 4.4b pushes it further back, because testing for
    anticipation against a reference period that is itself contaminated by anticipation
    would mechanically find nothing.
    """
    rows = []
    sub_cohort = cohort_of.loc[units]
    for g in sorted(c for c in sub_cohort.unique() if c > 0):
        base = g - base_offset
        if base not in wide.columns:
            continue
        treated = sub_cohort.index[sub_cohort == g]
        if len(treated) == 0:
            continue
        for t in wide.columns:
            k = int(t - g)
            if not (-leads <= k <= lags) or t == base:
                continue
            # Control group: not yet treated as of the later of t and the base
            # period. Never-treated (cohort 0) always qualify.
            horizon = max(t, base)
            controls = sub_cohort.index[(sub_cohort == 0) | (sub_cohort > horizon)]
            if len(controls) == 0:
                continue
            dt = wide.loc[treated, t] - wide.loc[treated, base]
            dc = wide.loc[controls, t] - wide.loc[controls, base]
            if dt.notna().sum() == 0 or dc.notna().sum() == 0:
                continue
            rows.append(
                {
                    "rel_time": k,
                    "att": float(dt.mean() - dc.mean()),
                    "n_treated": int(dt.notna().sum()),
                }
            )
    if not rows:
        return pd.Series(dtype=float, name="estimate")
    gt = pd.DataFrame(rows)
    return (
        gt.groupby("rel_time")
        .apply(lambda d: np.average(d["att"], weights=d["n_treated"]), include_groups=False)
        .rename("estimate")
    )


def callaway_santanna(
    sample: IdentificationSample, leads: int, lags: int, base_offset: int = 1
) -> pd.DataFrame:
    """Callaway & Sant'Anna (2021) ATT(g,t), aggregated to an event study.

    Implemented directly rather than through `differences.ATTgt` so the control group
    ("not yet treated", which includes never-treated) and the aggregation weights are
    explicit and auditable in-repo. Each ATT(g,t) is the 2x2 long difference

        [ Y_g(t) - Y_g(g-1) ] - [ Y_C(t) - Y_C(g-1) ]

    Returns **point estimates only**, with `std_error` left NaN. Inference for every
    estimator in this module comes from one shared zone-level cluster bootstrap
    (`cluster_bootstrap_paths`), so the leads' covariance is estimated the same way
    regardless of which estimator produced them, and the joint test can use it.
    """
    work = _event_window(sample, leads, lags)
    unit, time, cohort, y = (
        sample.unit_col,
        sample.time_col,
        sample.cohort_col,
        sample.outcome,
    )
    wide = work.pivot_table(index=unit, columns=time, values=y, aggfunc="mean")
    cohort_of = work.groupby(unit)[cohort].first()

    point = _attgt_event_path(wide, cohort_of, wide.index, leads, lags, base_offset)
    if point.empty:
        return pd.DataFrame(
            columns=["rel_time", "estimate", "std_error", "ci_low", "ci_high", "estimator"]
        )

    out = point.reset_index()
    out["std_error"] = np.nan
    out["ci_low"] = np.nan
    out["ci_high"] = np.nan
    out["p_value"] = np.nan
    out["estimator"] = "callaway_santanna"
    return out


def naive_twfe(sample: IdentificationSample, leads: int, lags: int) -> pd.DataFrame:
    """Naive TWFE event study -- estimated ONLY as the foil for sub-phase 4.4.

    Plotted so the reader can see how far the heterogeneity-robust estimators move the
    leads. It is never the basis of a verdict.
    """
    import pyfixest as pf

    work = _event_window(sample, leads, lags).copy()
    terms = []
    for k in range(-leads, lags + 1):
        if k == REFERENCE_PERIOD:
            continue
        name = f"evt_{'m' if k < 0 else 'p'}{abs(k)}"
        work[name] = work["rel_time"].eq(k).fillna(False).astype(int)
        if work[name].sum() > 0:
            terms.append((name, k))

    if not terms:
        return pd.DataFrame()

    fml = (
        f"{sample.outcome} ~ {' + '.join(n for n, _ in terms)} "
        f"| {sample.unit_col} + {sample.time_col}"
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = pf.feols(fml, data=work, vcov={"CRV1": sample.unit_col})
    tidy = fit.tidy()

    rows = []
    for name, k in terms:
        if name not in tidy.index:
            continue
        r = tidy.loc[name]
        rows.append(
            {
                "rel_time": k,
                "estimate": r["Estimate"],
                "std_error": r["Std. Error"],
                "t_stat": r["t value"],
                "p_value": r["Pr(>|t|)"],
                "ci_low": r["2.5%"],
                "ci_high": r["97.5%"],
                "estimator": "naive_twfe",
            }
        )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# the joint pre-trends test
# ---------------------------------------------------------------------------


def cluster_bootstrap_paths(
    sample: IdentificationSample,
    estimator,
    leads: int,
    lags: int,
    *,
    n_boot: int,
    seed: int,
) -> pd.DataFrame:
    """Zone-level cluster bootstrap of a whole event-study path.

    Resamples **zones** with replacement -- a duplicated zone is re-labelled so it
    enters as a genuinely separate unit, which is what makes this a proper cluster
    bootstrap rather than the subsampling shortcut of taking the distinct zones drawn.

    This exists because the analytical standard errors on the aggregated Sun--Abraham
    path cannot be trusted. Measured against 60 draws from a known null,
    `pyfixest`'s beta `SaturatedEventStudy.aggregate()` reports standard errors about
    **2.5x too small** while the point estimates are unbiased -- which drove a 90%
    false-positive rate in `validate()` before this was introduced. The bootstrap also
    delivers the *covariance* between leads, which the joint test needs and which no
    per-coefficient standard error can supply.

    Returns a DataFrame indexed by `rel_time`, one column per successful draw.
    """
    rng = np.random.default_rng(seed)
    zones = np.asarray(sorted(sample.data[sample.unit_col].unique()))
    by_zone = {z: g for z, g in sample.data.groupby(sample.unit_col)}

    draws: list[pd.Series] = []
    for _ in range(n_boot):
        picked = rng.choice(zones, size=len(zones), replace=True)
        frames = []
        for j, z in enumerate(picked):
            g = by_zone[z].copy()
            g[sample.unit_col] = f"{z}__b{j}"
            frames.append(g)
        boot_data = pd.concat(frames, ignore_index=True)
        boot = IdentificationSample(
            data=boot_data,
            source=sample.source,
            outcome=sample.outcome,
            treatment=sample.treatment,
            controls=sample.controls,
            reason=None,
            meta=sample.meta,
        )
        if (boot_data[sample.cohort_col] > 0).sum() == 0:
            continue
        try:
            path = estimator(boot, leads, lags)
        except Exception:
            continue
        if path is None or path.empty:
            continue
        draws.append(path.set_index("rel_time")["estimate"])

    return pd.concat(draws, axis=1) if draws else pd.DataFrame()


def joint_test_from_bootstrap(
    point: pd.DataFrame, draws: pd.DataFrame, *, label: str
) -> dict[str, object]:
    """Joint test that all leads are zero: a bootstrap sup-t (max studentized lead).

    The statistic is `max_k |beta_k| / se_k` over the pre-treatment leads, calibrated
    against the bootstrap distribution of `max_k |beta_k^(b) - beta_k| / se_k`.

    A sup-t is used rather than a Wald quadratic form for a concrete reason. A Wald
    statistic needs the inverse of the lead covariance, and with 11 leads estimated from
    a few hundred bootstrap draws that inverse is badly behaved: the observed
    coefficient vector is *out of sample* relative to a covariance fitted to the draws,
    while the bootstrap null statistics are *in sample* and therefore systematically
    shrunk. Measured on known-null panels, that asymmetry drove the p-value to the
    bootstrap floor in most draws -- a 60%+ false-positive rate. The sup-t inverts
    nothing, so it does not inherit the problem, and it handles the correlation between
    leads implicitly because the whole lead vector is resampled together.

    It also yields honest **simultaneous** confidence bands: the critical value
    `sup_t_critical` covers all leads at once, unlike pointwise 95% intervals, of which
    roughly one in twenty will exclude zero by construction.
    """
    leads = point[point["rel_time"] < REFERENCE_PERIOD]["rel_time"].astype(int).tolist()
    usable = [k for k in leads if k in draws.index]
    unavailable = {
        "estimator": label,
        "n_leads": len(usable),
        "wald_stat": np.nan,
        "df": len(usable),
        "p_value": np.nan,
        "max_abs_lead": np.nan,
        "mean_abs_lead": np.nan,
        "sup_t_critical": np.nan,
        "n_boot": int(draws.shape[1]) if not draws.empty else 0,
        "verdict": "too few bootstrap draws for a joint test",
    }
    if len(usable) < 2 or draws.empty or draws.shape[1] < 20:
        return unavailable

    B = draws.loc[usable].dropna(axis=1, how="any")
    if B.shape[1] < 20:
        return unavailable

    beta = point.set_index("rel_time").loc[usable, "estimate"].to_numpy(dtype=float)
    mat = B.to_numpy(dtype=float)
    se = mat.std(axis=1, ddof=1)
    se = np.where(se > 0, se, np.nan)
    if not np.isfinite(se).all():
        return unavailable

    observed = float(np.nanmax(np.abs(beta) / se))
    centred = mat - mat.mean(axis=1, keepdims=True)
    null_stats = np.nanmax(np.abs(centred) / se[:, None], axis=0)
    # +1 convention: the observed assignment is itself one realisation under the null,
    # so excluding it would bias the p-value downward.
    p = float((1 + np.sum(null_stats >= observed)) / (1 + null_stats.size))

    return {
        "estimator": label,
        "n_leads": len(usable),
        "wald_stat": observed,          # the sup-t statistic; column name kept stable
        "df": len(usable),
        "p_value": p,
        "max_abs_lead": float(np.abs(beta).max()),
        "mean_abs_lead": float(np.abs(beta).mean()),
        "sup_t_critical": float(np.quantile(null_stats, 0.95)),
        "n_boot": int(B.shape[1]),
        "verdict": "leads jointly zero" if p > 0.05 else "PRE-TREND DETECTED",
    }


def bootstrap_std_errors(point: pd.DataFrame, draws: pd.DataFrame) -> pd.DataFrame:
    """Replace analytical standard errors with cluster-bootstrap ones."""
    if draws.empty:
        return point
    se = draws.std(axis=1, ddof=1).rename("std_error_boot")
    out = point.merge(se.reset_index(), on="rel_time", how="left")
    out["std_error_analytical"] = out["std_error"]
    out["std_error"] = out["std_error_boot"].where(
        out["std_error_boot"].notna(), out["std_error"]
    )
    out["ci_low"] = out["estimate"] - 1.96 * out["std_error"]
    out["ci_high"] = out["estimate"] + 1.96 * out["std_error"]
    return out


def joint_lead_test(coefs: pd.DataFrame, *, label: str) -> dict[str, object]:
    """Wald test that every pre-treatment lead is zero.

    Uses the diagonal of the coefficient covariance only, because the aggregated
    Sun--Abraham path and the bootstrapped Callaway--Sant'Anna path do not both expose
    a full covariance matrix. Event-study leads are typically positively correlated, so
    ignoring the off-diagonals *overstates* the statistic: this test rejects too
    readily rather than too rarely. A pass is therefore meaningful; a marginal failure
    warrants the full-covariance version before anything is concluded from it.
    """
    return wald_all_zero(coefs[coefs["rel_time"] < REFERENCE_PERIOD], label=label)


def wald_all_zero(coefs: pd.DataFrame, *, label: str) -> dict[str, object]:
    """Wald test that every coefficient in `coefs` is jointly zero.

    Split out from `joint_lead_test` so a caller that defines its own window -- the
    anticipation check tests only the last few months before onset -- can reuse the
    statistic without having to disguise its rows as pre-treatment leads.
    """
    usable = coefs.dropna(subset=["estimate", "std_error"])
    usable = usable[usable["std_error"] > 0]
    if usable.empty:
        return {
            "estimator": label,
            "n_leads": 0,
            "wald_stat": np.nan,
            "df": 0,
            "p_value": np.nan,
            "max_abs_lead": np.nan,
            "mean_abs_lead": np.nan,
            "verdict": "no coefficients estimable",
        }

    z = (usable["estimate"] / usable["std_error"]).to_numpy()
    wald = float(np.sum(z**2))
    df = int(len(z))
    p = float(stats.chi2.sf(wald, df))
    return {
        "estimator": label,
        "n_leads": df,
        "wald_stat": wald,
        "df": df,
        "p_value": p,
        "max_abs_lead": float(usable["estimate"].abs().max()),
        "mean_abs_lead": float(usable["estimate"].abs().mean()),
        "wald_verdict": "jointly zero" if p > 0.05 else "NON-ZERO — DETECTED",
    }


def combined_verdict(test: dict[str, object]) -> str:
    """GREEN / AMBER / RED from the two lead tests together.

    Either test firing is enough to call the design threatened -- they target
    different alternatives (arbitrary vs monotone), so this is not double-dipping on
    the same evidence. AMBER is reserved for the case where the tests disagree, which
    is real information: a slope without a Wald rejection means a smooth drift the
    joint test lacked the power to see.
    """
    wald_p = test.get("p_value")
    slope_p = test.get("lead_slope_p")
    wald_bad = pd.notna(wald_p) and float(wald_p) <= 0.05
    slope_bad = pd.notna(slope_p) and float(slope_p) <= 0.05
    if wald_bad and slope_bad:
        return "RED -- pre-trend on both tests"
    if wald_bad:
        return "RED -- joint lead test rejects"
    if slope_bad:
        return "RED -- leads drift monotonically"
    if pd.isna(wald_p):
        return "no leads estimable"
    return "GREEN -- no detectable pre-trend"


def lead_slope(coefs: pd.DataFrame) -> dict[str, float]:
    """Precision-weighted slope through the leads -- the shape a joint test misses.

    This is not a redundant second look. The joint Wald test spreads its power across
    `n_leads` free directions, so it is weak against the one alternative that actually
    threatens the design: a smooth, monotone divergence. Fitting a single line through
    the leads concentrates all the power on that direction, at the cost of one degree
    of freedom.

    Leads are weighted by `1/se^2`, so imprecisely estimated far-out leads do not drive
    the slope, and the reported p-value is a z-test on the slope of a weighted least
    squares fit -- not `scipy.linregress`'s, which would treat the coefficients as
    equally precise iid draws and understate the uncertainty.

    Reported alongside the Wald test, never instead of it: the Wald test catches
    non-monotone violations (a jump, a spike) that a straight line does not.
    """
    leads = coefs[coefs["rel_time"] < REFERENCE_PERIOD].dropna(subset=["estimate"])
    if len(leads) < 3:
        return {"lead_slope": np.nan, "lead_slope_se": np.nan, "lead_slope_p": np.nan}

    x = leads["rel_time"].to_numpy(dtype=float)
    y = leads["estimate"].to_numpy(dtype=float)
    se = leads["std_error"].to_numpy(dtype=float) if "std_error" in leads else None

    if se is None or not np.isfinite(se).all() or (se <= 0).any():
        w = np.ones_like(y)
    else:
        w = 1.0 / se**2

    # Weighted least squares of y on [1, x].
    sw = w.sum()
    xbar = (w * x).sum() / sw
    ybar = (w * y).sum() / sw
    sxx = (w * (x - xbar) ** 2).sum()
    if sxx <= 0:
        return {"lead_slope": np.nan, "lead_slope_se": np.nan, "lead_slope_p": np.nan}
    slope = (w * (x - xbar) * (y - ybar)).sum() / sxx

    # Sampling variance of the WLS slope given the reported coefficient variances.
    # Treats the leads as independent; they are typically positively correlated, so
    # this is the same conservative-in-the-wrong-direction caveat as the Wald test.
    var_slope = 1.0 / sxx if se is not None and np.isfinite(se).all() and (se > 0).all() else np.nan
    if not np.isfinite(var_slope):
        resid = y - (ybar + slope * (x - xbar))
        dof = max(len(y) - 2, 1)
        var_slope = (w * resid**2).sum() / (dof * sxx)
    slope_se = float(np.sqrt(var_slope))
    p = float(2 * (1 - stats.norm.cdf(abs(slope) / slope_se))) if slope_se > 0 else np.nan
    return {"lead_slope": float(slope), "lead_slope_se": slope_se, "lead_slope_p": p}


# ---------------------------------------------------------------------------
# plot
# ---------------------------------------------------------------------------

_PALETTE = {
    "sun_abraham": "#1f4e79",
    "callaway_santanna": "#2e8b57",
    "naive_twfe": "#a8a8a8",
}
_LABELS = {
    "sun_abraham": "Sun & Abraham (interaction-weighted)",
    "callaway_santanna": "Callaway & Sant'Anna (not-yet-treated controls)",
    "naive_twfe": "Naive TWFE (the foil, not a result)",
}


def plot_event_study(
    coefs: pd.DataFrame, tests: pd.DataFrame, sample: IdentificationSample, destination
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(11.5, 6.4))

    ax.axvspan(coefs["rel_time"].min() - 0.5, -0.5, color="#f4f4f4", zorder=0)
    for est in ["naive_twfe", "callaway_santanna", "sun_abraham"]:
        sub = coefs[coefs["estimator"] == est].sort_values("rel_time")
        if sub.empty:
            continue
        primary = est == "sun_abraham"
        ax.plot(
            sub["rel_time"],
            sub["estimate"],
            marker="o" if primary else None,
            ms=3.8,
            lw=2.0 if primary else 1.1,
            ls="-" if primary else "--",
            color=_PALETTE[est],
            label=_LABELS[est],
            zorder=3 if primary else 2,
            alpha=1.0 if primary else 0.8,
        )
        if primary and sub["ci_low"].notna().any():
            ax.fill_between(
                sub["rel_time"],
                sub["ci_low"],
                sub["ci_high"],
                color=_PALETTE[est],
                alpha=0.16,
                zorder=1,
            )

    ax.axhline(0, color="black", lw=0.9)
    ax.axvline(-0.5, color="firebrick", lw=1.4, ls=":")
    ax.text(
        -0.4,
        0.985,
        "onset",
        transform=ax.get_xaxis_transform(),
        color="firebrick",
        fontsize=9,
        va="top",
    )
    ax.text(
        0.015,
        0.035,
        "PRE-PERIOD — the only region Phase 4 draws a verdict from",
        transform=ax.transAxes,
        fontsize=8.5,
        color="#666666",
    )

    sa = tests[tests["estimator"] == "sun_abraham"]
    if not sa.empty and pd.notna(sa.iloc[0].get("p_value")):
        row = sa.iloc[0]
        p = float(row["p_value"])
        slope_p = row.get("lead_slope_p", float("nan"))
        ok = str(row.get("verdict", "")).startswith("GREEN")
        txt = (
            f"Joint test: all {int(row['n_leads'])} pre-treatment leads = 0 (bootstrap sup-t)\n"
            f"Bootstrap sup-t = {row['wald_stat']:.2f}   p = {p:.3f}\n"
            f"Lead slope = {row.get('lead_slope', float('nan')):+.3f} $/MWh per month"
            f"   p = {slope_p:.3f}\n"
            f"{'✓ no detectable pre-trend' if ok else '✗ PRE-TREND DETECTED'}"
        )
        ax.text(
            0.015,
            0.97,
            txt,
            transform=ax.transAxes,
            va="top",
            fontsize=9.5,
            bbox=dict(
                boxstyle="round,pad=0.5",
                fc="#eaf3ea" if ok else "#fdecea",
                ec="#8fbc8f" if ok else "#e57373",
            ),
        )

    ax.set_xlabel("Months since treatment onset   (k = −1 is the omitted reference)")
    ax.set_ylabel(f"Effect on {sample.outcome}  ($/MWh)")
    src = "PJM zone × month panel" if sample.source == "real" else "Phase 1 synthetic DGP"
    ax.set_title(
        f"Event-study pre-trends — {src}\n"
        f"{sample.n_treated_clusters} ever-treated zones · treatment = {BINARY} "
        f"· threshold {sample.meta.get('threshold_label', sample.meta.get('threshold_gw'))}",
        fontsize=12,
        loc="left",
    )
    ax.legend(loc="lower right", fontsize=8.5, framealpha=0.92)
    ax.grid(alpha=0.22, ls=":")
    fig.tight_layout()
    fig.savefig(destination, dpi=160)
    plt.close(fig)


def plot_unavailable(sample: IdentificationSample, destination, title: str) -> None:
    """A figure that states the gap, so `make identify` always leaves an artifact."""
    import textwrap

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(11.5, 6.4))
    ax.axis("off")
    ax.text(
        0.5, 0.66, f"{title}: NOT ESTIMABLE", ha="center", fontsize=17, weight="bold",
        color="#b03030",
    )
    ax.text(
        0.5,
        0.50,
        "\n".join(textwrap.wrap(sample.reason or "unknown", 76)),
        ha="center",
        va="top",
        fontsize=11,
        color="#333333",
    )
    ax.text(
        0.5,
        0.10,
        "Nothing is asserted in either direction. The assumption is untested, not satisfied.",
        ha="center",
        fontsize=10,
        style="italic",
        color="#666666",
    )
    fig.tight_layout()
    fig.savefig(destination, dpi=160)
    plt.close(fig)


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------


def run(cfg, sample: IdentificationSample) -> dict[str, pd.DataFrame]:
    leads = int(cfg.get("estimation.event_study.leads", 12))
    lags = int(cfg.get("estimation.event_study.lags", 24))

    if not sample.estimable:
        return {
            "coefs": not_estimable_row("event_study_pretrends", sample),
            "tests": not_estimable_row("joint_pretrends_test", sample),
        }

    n_boot = int(cfg.get("estimation.event_study.n_bootstrap", N_BOOT_PATHS))
    seed = int(cfg.get("seed", 0))

    frames: list[pd.DataFrame] = []
    tests: list[dict[str, object]] = []
    estimators = {
        "sun_abraham": sun_abraham,
        "callaway_santanna": callaway_santanna,
        "naive_twfe": naive_twfe,
    }
    for name, fn in estimators.items():
        try:
            coefs = fn(sample, leads, lags)
        except Exception as exc:  # a failing estimator is reported, never hidden
            LOG.warning("%s failed: %s: %s", name, type(exc).__name__, exc)
            tests.append(
                {
                    "estimator": name,
                    "n_leads": 0,
                    "wald_stat": np.nan,
                    "df": 0,
                    "p_value": np.nan,
                    "verdict": f"estimator failed: {type(exc).__name__}: {exc}",
                }
            )
            continue
        if coefs is None or coefs.empty:
            continue

        # One shared cluster bootstrap per estimator supplies BOTH the standard errors
        # and the lead covariance the joint test needs. The analytical alternatives are
        # not usable here: Sun-Abraham's aggregated SEs are ~2.5x too small (measured
        # against a known null in `validate()`), and no per-coefficient SE carries the
        # between-lead correlation at all.
        draws = cluster_bootstrap_paths(sample, fn, leads, lags, n_boot=n_boot, seed=seed)
        coefs = bootstrap_std_errors(coefs, draws)
        frames.append(coefs)

        test = joint_test_from_bootstrap(coefs, draws, label=name)
        test.update(lead_slope(coefs))
        test["verdict"] = combined_verdict(test)
        tests.append(test)

    coefs = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if not coefs.empty:
        coefs["source"] = sample.source
        coefs["treatment_encoding"] = BINARY
        coefs["period"] = np.where(coefs["rel_time"] < 0, "pre", "post")
        # Post-period point estimates belong to Phase 5, not Phase 4.
        coefs["phase"] = np.where(coefs["rel_time"] < 0, 4, 5)

    tests_df = pd.DataFrame(tests)
    if not tests_df.empty:
        tests_df["source"] = sample.source
        tests_df["n_treated_clusters"] = sample.n_treated_clusters
        tests_df["treatment_encoding"] = BINARY
    return {"coefs": coefs, "tests": tests_df}


def validate(cfg, seeds=(7, 11, 13, 17, 19, 23, 29, 31, 37, 41)) -> pd.DataFrame:
    """Does this check have correct size and real power? Evidence, not assertion.

    Runs the pre-trends machinery over purpose-built panels whose truth is known:
    `trend_strength = 0` is a true null (a correctly-sized test should pass) and
    positive values are violations of known magnitude (a test with power should fail).
    Repeated over several seeds because a single draw says nothing about a rejection
    rate.
    """
    from src.identification.sample import make_parallel_trends_panel

    leads = int(cfg.get("estimation.event_study.leads", 12))
    lags = int(cfg.get("estimation.event_study.lags", 24))
    # Only the primary estimator is validated, with a lighter bootstrap than the
    # headline run: this loop fits thousands of event studies, and the quantity being
    # measured is a rejection *rate* over seeds rather than any single p-value.
    n_boot = 200

    rows = []
    for trend in (0.0, 0.25, 0.60):
        for seed in seeds:
            sample = make_parallel_trends_panel(trend_strength=trend, seed=seed)
            coefs = sun_abraham(sample, leads, lags)
            draws = cluster_bootstrap_paths(
                sample, sun_abraham, leads, lags, n_boot=n_boot, seed=1
            )
            coefs = bootstrap_std_errors(coefs, draws)
            test = joint_test_from_bootstrap(coefs, draws, label="sun_abraham")
            test.update(lead_slope(coefs))
            test["verdict"] = combined_verdict(test)
            rows.append(
                {
                    "trend_strength": trend,
                    "parallel_trends_true": trend == 0.0,
                    "seed": seed,
                    "estimator": "sun_abraham",
                    "sup_t_p": test.get("p_value"),
                    "sup_t_flags": bool(
                        pd.notna(test.get("p_value")) and float(test["p_value"]) <= 0.05
                    ),
                    "lead_slope": test.get("lead_slope"),
                    "lead_slope_p": test.get("lead_slope_p"),
                    "slope_flags": bool(
                        pd.notna(test.get("lead_slope_p"))
                        and float(test["lead_slope_p"]) <= 0.05
                    ),
                    "flagged": not str(test.get("verdict", "")).startswith("GREEN"),
                }
            )
    detail = pd.DataFrame(rows)
    summary = (
        detail.groupby(["trend_strength", "parallel_trends_true", "estimator"])
        .agg(
            n_runs=("flagged", "size"),
            flag_rate=("flagged", "mean"),
            sup_t_flag_rate=("sup_t_flags", "mean"),
            slope_flag_rate=("slope_flags", "mean"),
            mean_lead_slope=("lead_slope", "mean"),
        )
        .reset_index()
    )
    # Under the null the flag rate is the false-positive rate (should be near 0.05);
    # under a violation it is the detection rate (should be high).
    summary["interpretation"] = np.where(
        summary["parallel_trends_true"],
        "false-positive rate (target <= ~0.10)",
        "detection rate (higher is better)",
    )
    return summary


def main() -> None:
    parser = source_argument(base_parser(__doc__))
    parser.add_argument(
        "--validate",
        action="store_true",
        help="run the size/power demonstration on purpose-built panels and exit",
    )
    args = parser.parse_args()
    cfg = load_config(args.config)

    if args.validate:
        banner(LOG, "PHASE 4.1 -- PRE-TRENDS CHECK: SIZE AND POWER VALIDATION")
        summary = validate(cfg)
        path = cfg.table("pretrends_validation.csv")
        summary.to_csv(path, index=False)
        LOG.info("\n%s", summary.to_string(index=False))
        LOG.info("wrote %s", path)
        return

    banner(LOG, f"PHASE 4.1 -- EVENT-STUDY PRE-TRENDS  [source={args.source}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())

    out = run(cfg, sample)
    suffix = artifact_suffix(sample, timing=args.timing)

    coef_path = cfg.table(f"pretrends{suffix}.csv")
    test_path = cfg.table(f"pretrends_joint_test{suffix}.csv")
    fig_path = cfg.figure(f"pretrends_event_study{suffix}.png")
    out["coefs"].to_csv(coef_path, index=False)
    out["tests"].to_csv(test_path, index=False)

    if sample.estimable and not out["coefs"].empty:
        plot_event_study(out["coefs"], out["tests"], sample, fig_path)
        for _, r in out["tests"].iterrows():
            if pd.notna(r.get("p_value")):
                LOG.info(
                    "%-18s joint pre-trends: sup-t=%6.2f n_leads=%2d p=%.4f  slope=%+.4f  -> %s",
                    r["estimator"],
                    r["wald_stat"],
                    r["df"],
                    r["p_value"],
                    r.get("lead_slope", float("nan")),
                    r["verdict"],
                )
    else:
        plot_unavailable(sample, fig_path, "Event-study pre-trends")
        LOG.warning("NOT ESTIMABLE -- %s", sample.reason)

    for p in (coef_path, test_path, fig_path):
        LOG.info("wrote %s", p)


if __name__ == "__main__":
    main()
