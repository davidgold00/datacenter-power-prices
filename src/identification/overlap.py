"""Sub-phase 4.2b -- common support / positivity for the continuous DML treatment.

Positivity for a *binary* treatment is a statement about propensity scores staying away
from 0 and 1. Our treatment is a continuous dose (`dc_load_gw`), so there is no
propensity score to trim, and the analogous requirement is:

    for every region of X, the dose must retain genuine variation.

The object that carries this is the treatment-equation residual

    v = D - m(X),      m(X) = E[D | X]

estimated with the same learner and the same cross-fitting Phase 5 will use. If `v`
collapses toward zero anywhere in the covariate space, then in that region the dose is
effectively *determined* by X: there is no counterfactual variation left to identify a
dose response, and DML's partialling-out step is dividing by something close to noise.
That is the continuous-treatment analogue of a propensity score pinned at 0 or 1.

What the check reports:

* the cross-fitted R² of `m(X)`. High R² is a warning here, not a success. A treatment
  perfectly predicted by covariates has no exogenous variation left.
* the residual spread overall and **within bins of the fitted value**, which is where
  thin support actually shows up. A healthy panel has residual SD of roughly the same
  order in every bin; a bin whose residual SD collapses relative to the pooled SD is a
  region to trim.
* the share of the sample sitting in such regions, which is the number that decides
  whether Phase 5 needs to trim to common support.

Cross-fitting is by **zone**, not by row. Splitting rows at random would let a zone's
own months train the model that predicts them, and with serially correlated load that
leaks almost the whole answer -- the fitted R² would look excellent and mean nothing.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold

from src.identification.sample import (
    CONTINUOUS,
    IdentificationSample,
    artifact_suffix,
    dose_support_reason,
    not_estimable_row,
    sample_from_args,
    source_argument,
    without_dose_support,
)
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger
from src.utils.io import write_csv

LOG = get_logger("identification.overlap")

# A bin whose residual SD falls below this fraction of the pooled residual SD has
# lost most of its identifying variation.
THIN_SUPPORT_RATIO = 0.25
N_BINS = 10


def make_learner(cfg, *, seed: int):
    """The same nuisance learner Phase 5 will use, from config -- never a local guess."""
    kind = str(cfg.get("estimation.learner.kind", "lightgbm"))
    if kind == "lightgbm":
        from lightgbm import LGBMRegressor

        params = dict(cfg.get("estimation.learner.lightgbm", {}) or {})
        params.setdefault("verbose", -1)
        return LGBMRegressor(random_state=seed, **params)
    from sklearn.ensemble import RandomForestRegressor

    params = dict(cfg.get("estimation.learner.random_forest", {}) or {})
    return RandomForestRegressor(random_state=seed, n_jobs=-1, **params)


def design_matrix(data: pd.DataFrame, controls: list[str]) -> pd.DataFrame:
    """X as the learner sees it: numeric columns plus one-hot categoricals."""
    numeric = [c for c in controls if pd.api.types.is_numeric_dtype(data[c])]
    categorical = [c for c in controls if c not in numeric]
    X = data[numeric].copy()
    if categorical:
        X = pd.concat([X, pd.get_dummies(data[categorical], drop_first=True)], axis=1)
    return X


def cross_fit(
    data: pd.DataFrame,
    controls: list[str],
    target: str,
    *,
    unit_col: str,
    n_folds: int,
    cfg,
    seed: int,
) -> pd.Series:
    """Out-of-fold predictions with folds grouped by unit (leakage-free by design)."""
    X = design_matrix(data, controls)
    y = data[target]
    groups = data[unit_col]
    n_splits = min(n_folds, groups.nunique())
    if n_splits < 2:
        raise ValueError("need at least two units to cross-fit by unit")

    preds = pd.Series(np.nan, index=data.index, dtype=float)
    splitter = GroupKFold(n_splits=n_splits)
    for train_idx, test_idx in splitter.split(X, y, groups=groups):
        model = make_learner(cfg, seed=seed)
        model.fit(X.iloc[train_idx], y.iloc[train_idx])
        preds.iloc[test_idx] = model.predict(X.iloc[test_idx])
    return preds


def overlap_diagnostics(
    data: pd.DataFrame, fitted: pd.Series, residual: pd.Series, sample: IdentificationSample
) -> tuple[pd.DataFrame, dict[str, float]]:
    """Residual spread within bins of m(X): where thin support becomes visible."""
    pooled_sd = float(residual.std(ddof=1))
    d = data[sample.treatment]

    ss_res = float(((d - fitted) ** 2).sum())
    ss_tot = float(((d - d.mean()) ** 2).sum())
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else np.nan

    # Rank-based bins so the split does not fail on a heavily skewed fitted value.
    bins = pd.qcut(fitted.rank(method="first"), N_BINS, labels=False, duplicates="drop")
    rows = []
    for b in sorted(pd.unique(bins.dropna())):
        mask = bins == b
        rows.append(
            {
                "bin": int(b),
                "n_obs": int(mask.sum()),
                "fitted_min": float(fitted[mask].min()),
                "fitted_max": float(fitted[mask].max()),
                "dose_mean": float(d[mask].mean()),
                "residual_sd": float(residual[mask].std(ddof=1)),
                "residual_sd_ratio": float(residual[mask].std(ddof=1) / pooled_sd)
                if pooled_sd > 0
                else np.nan,
            }
        )
    binned = pd.DataFrame(rows)
    binned["thin_support"] = binned["residual_sd_ratio"] < THIN_SUPPORT_RATIO

    thin_share = (
        float(binned.loc[binned["thin_support"], "n_obs"].sum() / binned["n_obs"].sum())
        if len(binned)
        else np.nan
    )
    summary = {
        "m_cross_fit_r2": float(r2),
        "residual_sd": pooled_sd,
        "dose_sd": float(d.std(ddof=1)),
        "residual_share_of_dose_variance": float(pooled_sd**2 / d.var(ddof=1))
        if d.var(ddof=1) > 0
        else np.nan,
        "n_thin_bins": int(binned["thin_support"].sum()),
        "share_obs_in_thin_bins": thin_share,
    }
    return binned, summary


def verdict(summary: dict[str, float]) -> str:
    """GREEN / AMBER / RED on overlap, with the reason attached.

    A negative cross-fit R² is handled separately and deliberately. It does not mean
    overlap is excellent -- it means `m(X)` predicts the held-out dose worse than the
    sample mean does, so the large residual is a symptom of a useless treatment model
    rather than of healthy exogenous variation. Reporting that as GREEN would invert
    the finding. It matters here because folds are grouped by zone and the dose is
    substantially a fixed zone characteristic: hold a zone out and `X` alone genuinely
    cannot place it. The consequence is a design point, not a bug -- identification
    then rests on *within-zone, over-time* dose variation, and the nuisance fit is
    adjudicated in sub-phase 4.6, not here.
    """
    thin = summary.get("share_obs_in_thin_bins", np.nan)
    resid_share = summary.get("residual_share_of_dose_variance", np.nan)
    r2 = summary.get("m_cross_fit_r2", np.nan)
    if not np.isfinite(thin) or not np.isfinite(resid_share):
        return "not assessable"
    if np.isfinite(r2) and r2 < 0:
        return (
            f"AMBER -- m(X) is uninformative out-of-fold (R² = {r2:.2f}); residual "
            "spread reflects an unpredictive treatment model, not demonstrated overlap. "
            "Identification rests on within-zone dose variation; see sub-phase 4.6"
        )
    if resid_share < 0.05:
        return "RED -- dose is nearly determined by X; <5% of its variance survives"
    if thin > 0.10:
        return f"AMBER -- {thin:.0%} of observations sit in thin-support regions; trim in Phase 5"
    if thin > 0:
        return f"AMBER -- {thin:.0%} of observations in thin-support regions; monitor"
    return "GREEN -- dose retains variation across the covariate space"


def plot_overlap(
    data: pd.DataFrame,
    fitted: pd.Series,
    residual: pd.Series,
    binned: pd.DataFrame,
    summary: dict[str, float],
    sample: IdentificationSample,
    destination,
) -> None:
    """Histogram of the dose residual after X with thin-support bins shaded."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 3, figsize=(15.5, 5.0))
    d = data[sample.treatment]

    # (1) predicted vs actual dose
    ax = axes[0]
    ax.scatter(fitted, d, s=8, alpha=0.28, color="#1f4e79", edgecolors="none")
    lims = [min(fitted.min(), d.min()), max(fitted.max(), d.max())]
    ax.plot(lims, lims, color="firebrick", lw=1.2, ls="--", label="45°")
    ax.set_xlabel("Cross-fitted  m(X) = E[D | X]")
    ax.set_ylabel(f"Actual dose  {sample.treatment}  (GW)")
    ax.set_title(
        f"Treatment model fit\ncross-fit R² = {summary['m_cross_fit_r2']:.3f}",
        fontsize=10.5,
        loc="left",
    )
    ax.legend(fontsize=8)
    ax.grid(alpha=0.22, ls=":")

    # (2) residual distribution -- the object that must not collapse
    ax = axes[1]
    ax.hist(residual, bins=45, color="#2e8b57", alpha=0.8, edgecolor="white", linewidth=0.4)
    ax.axvline(0, color="black", lw=0.9)
    ax.set_xlabel("v = D − m(X)   (GW)")
    ax.set_ylabel("zone-months")
    ax.set_title(
        f"Residual dose variation\n"
        f"{summary['residual_share_of_dose_variance']:.0%} of dose variance survives X",
        fontsize=10.5,
        loc="left",
    )
    ax.grid(alpha=0.22, ls=":")

    # (3) residual spread by bin of m(X) -- where thin support shows up
    ax = axes[2]
    colors = ["#c0392b" if t else "#1f4e79" for t in binned["thin_support"]]
    ax.bar(binned["bin"], binned["residual_sd_ratio"], color=colors, alpha=0.85)
    ax.axhline(
        THIN_SUPPORT_RATIO,
        color="#c0392b",
        ls="--",
        lw=1.2,
        label=f"thin-support bar ({THIN_SUPPORT_RATIO:.2f})",
    )
    ax.axhline(1.0, color="#888888", ls=":", lw=1.0, label="pooled residual SD")
    ax.set_xlabel("Decile of fitted m(X)")
    ax.set_ylabel("residual SD ÷ pooled residual SD")
    ax.set_title(
        f"Common support by region of X\n{verdict(summary).split(' -- ')[0]}",
        fontsize=10.5,
        loc="left",
    )
    ax.legend(fontsize=8)
    ax.grid(axis="y", alpha=0.22, ls=":")

    src = "PJM zone × month panel" if sample.source == "real" else "Phase 1 synthetic DGP"
    fig.suptitle(
        f"Overlap / positivity for the continuous dose — {src}   ·   "
        f"treatment = {CONTINUOUS}",
        fontsize=12.5,
        x=0.01,
        ha="left",
    )
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig.savefig(destination, dpi=160)
    plt.close(fig)


def run(cfg, sample: IdentificationSample) -> dict[str, object]:
    """Run the overlap/positivity diagnostics on the configured sample and write overlap{suffix}.csv and the figure."""
    if not sample.estimable:
        return {"binned": not_estimable_row("overlap", sample), "summary": None, "sample": sample}
    thin = dose_support_reason(sample)
    if thin:
        sample = without_dose_support(sample, thin)
        return {"binned": not_estimable_row("overlap", sample), "summary": None, "sample": sample}

    controls = [c for c in sample.controls if c in sample.data.columns]
    needed = [sample.treatment, *controls]
    data = sample.data.dropna(subset=needed).copy()
    if data.empty or not controls:
        return {"binned": not_estimable_row("overlap", sample), "summary": None}

    seed = int(cfg.get("seed", 0))
    n_folds = int(cfg.get("estimation.n_folds", 5))
    fitted = cross_fit(
        data,
        controls,
        sample.treatment,
        unit_col=sample.unit_col,
        n_folds=n_folds,
        cfg=cfg,
        seed=seed,
    )
    residual = data[sample.treatment] - fitted

    binned, summary = overlap_diagnostics(data, fitted, residual, sample)
    binned["source"] = sample.source
    binned["treatment_encoding"] = CONTINUOUS
    summary["verdict"] = verdict(summary)
    summary["source"] = sample.source
    summary["n_obs"] = int(len(data))
    summary["n_folds"] = int(min(n_folds, data[sample.unit_col].nunique()))
    summary["fold_grouping"] = sample.unit_col
    summary["treatment_encoding"] = CONTINUOUS
    return {
        "binned": binned,
        "summary": summary,
        "data": data,
        "fitted": fitted,
        "residual": residual,
    }


def main() -> None:
    """CLI entry point: sub-phase 4.2b -- common support / positivity for the continuous DML treatment."""
    args = source_argument(base_parser(__doc__)).parse_args()
    cfg = load_config(args.config)
    banner(LOG, f"PHASE 4.2b -- OVERLAP / POSITIVITY  [source={args.source}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    out = run(cfg, sample)

    suffix = artifact_suffix(sample)
    binned_path = cfg.table(f"overlap_diagnostics{suffix}.csv")
    write_csv(out["binned"], binned_path)

    summary_path = cfg.table(f"overlap_summary{suffix}.csv")
    fig_path = cfg.figure(f"overlap_treatment{suffix}.png")

    if out["summary"] is not None:
        write_csv(pd.DataFrame([out["summary"]]), summary_path)
        plot_overlap(
            out["data"], out["fitted"], out["residual"], out["binned"],
            out["summary"], sample, fig_path,
        )
        s = out["summary"]
        LOG.info("cross-fit R² of m(X) = %.3f  (high is a WARNING here, not a win)",
                 s["m_cross_fit_r2"])
        LOG.info("residual dose variance surviving X: %.1f%%",
                 100 * s["residual_share_of_dose_variance"])
        LOG.info("thin-support bins: %d of %d; %.1f%% of observations",
                 s["n_thin_bins"], len(out["binned"]), 100 * s["share_obs_in_thin_bins"])
        LOG.info("VERDICT: %s", s["verdict"])
    else:
        # The run may have marked the sample not estimable itself (too few dosed
        # zones); use that copy so the artifact and the log carry the reason.
        sample = out.get("sample", sample)
        write_csv(not_estimable_row("overlap_summary", sample), summary_path)
        from src.identification.pretrends import plot_unavailable

        plot_unavailable(sample, fig_path, "Overlap / positivity")
        LOG.warning("NOT ESTIMABLE -- %s", sample.reason)

    for p in (binned_path, summary_path, fig_path):
        LOG.info("wrote %s", p)


if __name__ == "__main__":
    main()
