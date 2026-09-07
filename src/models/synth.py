"""Synthetic control on Dominion: the primary arm.

**Estimand.** The mean post-onset gap between Dominion's observed residential retail
price and the price of a synthetic Dominion built as a convex combination of donor
zones that match Dominion's pre-onset price path and confounder profile, in $/MWh.
Onset is the first month DOM's realized data-center load reaches 1 GW (2017-07). The
gap is also expressed per GW by dividing it by the increase in DOM's evidenced
data-center load over its pre-onset level, so the headline reads in the study's unit.

**Why this is the arm that can carry a headline.** Only one zone crosses the threshold
inside most of the window, and a panel design with one treated cluster cannot support
inference (see `estimation` in conf/config.yaml and AUDIT.md S2-1). Synthetic control
draws its inference from **in-space placebos**: every donor is treated as if it were
Dominion, and the question is whether Dominion's post/pre fit ratio is unusual among
them. That needs no cluster asymptotics at all.

**Donor pool.** PJM zones only, minus zones with measured data-center exposure (AEP,
COMED, PSEG have realized data-center load; DAY was marked up sharply in PJM's own
forecast), per docs/donor_pool_assessment.md. Variants report the drop-PPL/PECO pool,
the non-PJM balancing authorities (unverified cleanliness), the pre-registered
2024-12 window, and leave-one-donor-out.

**Convergence gate.** The earlier version of this module wrote a failed optimization
(NaN objective, uniform 1/12 weights) as an estimate (AUDIT.md S1-3). A fit is now
accepted only if every weight is finite, the weights sum to one, and the pre-period
loss is strictly below the loss of uniform weights; otherwise it raises.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from pysyncon import Dataprep, Synth

from src.models.results import Estimate
from src.models.workflow import load_analysis_panel
from src.utils.config import Config, base_parser, load_config
from src.utils.io import write_csv
from src.utils.logging import banner, get_logger

LOG = get_logger("models.synth")


class SynthFitError(RuntimeError):
    """The optimizer did not produce a usable donor combination."""


@dataclass(frozen=True)
class SyntheticFit:
    """Synthetic-control scalar result plus pre-treatment fit diagnostics."""

    result: Estimate
    treated_unit: str
    treatment_period: int
    pre_mspe: float
    weights: dict[str, float]
    path: pd.DataFrame = field(default_factory=pd.DataFrame, compare=False)
    loss_uniform: float = float("nan")
    post_mspe: float = float("nan")

    @property
    def pre_rmspe(self) -> float:
        return float(np.sqrt(self.pre_mspe))

    @property
    def post_rmspe(self) -> float:
        return float(np.sqrt(self.post_mspe))

    @property
    def rmspe_ratio(self) -> float:
        return self.post_rmspe / self.pre_rmspe if self.pre_rmspe > 0 else float("nan")


def _uniform_pre_loss(z0: pd.DataFrame, z1: pd.Series) -> float:
    w = np.full(z0.shape[1], 1.0 / z0.shape[1])
    return float(np.mean((z1.to_numpy() - z0.to_numpy() @ w) ** 2))


def fit_synthetic_control(
    df: pd.DataFrame,
    *,
    treated_unit: str,
    donor_units: list[str],
    treatment_period: int,
    predictors: list[str],
    outcome: str = "retail_price_usd_mwh",
    unit_col: str = "zone",
    time_col: str = "time_idx",
    n_outcome_predictors: int = 10,
    optimizer_maxiter: int = 350,
    require_improvement_over_uniform: bool = True,
) -> SyntheticFit:
    """Fit a convex donor combination and return its mean post-treatment gap.

    Raises `SynthFitError` when the optimizer fails (non-finite weights, weights that
    do not sum to one, or a pre-period loss no better than uniform weights).
    """
    periods = np.sort(df[time_col].unique())
    pre = periods[periods < treatment_period].tolist()
    post = periods[periods >= treatment_period].tolist()
    if not pre or not post:
        raise ValueError("Synthetic control requires nonempty pre and post periods")
    units = [treated_unit, *donor_units]
    work = df[df[unit_col].isin(units)]
    # Predictors with any missing value among the units would poison the optimizer
    # with NaN and produce exactly the silent failure this module guards against.
    usable = [c for c in predictors if c in work.columns and work[c].notna().all()]
    dropped = sorted(set(predictors) - set(usable))
    if dropped:
        LOG.warning("synthetic control: dropping predictors with missing values: %s", dropped)
    if work[outcome].isna().any():
        raise SynthFitError(f"outcome {outcome} has missing values among the units")

    outcome_periods = np.linspace(
        pre[0], pre[-1], min(n_outcome_predictors, len(pre)), dtype=int
    )
    special = [(outcome, [int(period)], "mean") for period in outcome_periods]
    dataprep = Dataprep(
        foo=work,
        predictors=usable,
        predictors_op="mean",
        dependent=outcome,
        unit_variable=unit_col,
        time_variable=time_col,
        treatment_identifier=treated_unit,
        controls_identifier=donor_units,
        time_predictors_prior=pre,
        time_optimize_ssr=pre,
        special_predictors=special,
    )
    model = Synth()
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        try:
            model.fit(
                dataprep,
                optim_method="Nelder-Mead",
                optim_options={"maxiter": optimizer_maxiter},
            )
        except RuntimeWarning as exc:
            raise SynthFitError(f"optimizer raised a numerical warning: {exc}") from exc

    w = np.asarray(model.W, dtype=float)
    if not np.all(np.isfinite(w)) or abs(w.sum() - 1.0) > 1e-6 or (w < -1e-9).any():
        raise SynthFitError("optimizer returned non-finite or non-convex weights")
    z0, z1 = dataprep.make_outcome_mats(time_period=pre)
    uniform_loss = _uniform_pre_loss(z0, z1)
    pre_mspe = float(model.mspe())
    if require_improvement_over_uniform and not (pre_mspe < uniform_loss - 1e-12):
        raise SynthFitError(
            f"pre-period loss {pre_mspe:.4g} is not below uniform-weights loss "
            f"{uniform_loss:.4g}; the optimizer did not find a fit"
        )

    z0_all, z1_all = dataprep.make_outcome_mats(time_period=list(periods))
    synthetic = pd.Series(z0_all.to_numpy() @ w, index=z0_all.index)
    path = pd.DataFrame(
        {
            time_col: z1_all.index.to_numpy(),
            "actual": z1_all.to_numpy(),
            "synthetic": synthetic.to_numpy(),
        }
    )
    path["gap"] = path["actual"] - path["synthetic"]
    path["post"] = path[time_col] >= treatment_period
    post_mspe = float(np.mean(path.loc[path["post"], "gap"] ** 2))

    att = model.att(post)
    estimate = float(att["att"])
    std_error = float(att["se"])
    return SyntheticFit(
        result=Estimate(
            estimator="Classic synthetic control",
            estimand="mean post-treatment gap ($/MWh)",
            estimate=estimate,
            std_error=std_error,
            ci_low=estimate - 1.96 * std_error,
            ci_high=estimate + 1.96 * std_error,
        ),
        treated_unit=str(treated_unit),
        treatment_period=int(treatment_period),
        pre_mspe=pre_mspe,
        weights={str(k): float(v) for k, v in zip(z0.columns, w)},
        path=path,
        loss_uniform=uniform_loss,
        post_mspe=post_mspe,
    )


# ---------------------------------------------------------------------------
# real-data design
# ---------------------------------------------------------------------------


def estimation_frame(cfg: Config, panel: pd.DataFrame, sample_end: str | None) -> pd.DataFrame:
    """PJM zones and donor BAs with an observed outcome, truncated to the sample end."""
    work = panel.copy()
    if sample_end:
        work = work[work["period"].astype(str) <= str(sample_end)]
    return work.dropna(subset=["retail_price_usd_mwh"])


def donor_pools(cfg: Config, panel: pd.DataFrame, treated: str) -> dict[str, list[str]]:
    """Named donor pools, each with its rationale in conf/config.yaml."""
    pjm = [z for z in cfg.get("markets.pjm_zones", []) if z != treated]
    excluded = set(cfg.get("estimation.synthetic_control.exclude_donors", []) or [])
    caution = set(cfg.get("estimation.synthetic_control.caution_donors", []) or [])
    primary = [z for z in pjm if z not in excluded]
    return {
        "primary_pjm_screened": primary,
        "drop_caution_donors": [z for z in primary if z not in caution],
        "non_pjm_unverified": list(cfg.get("markets.donor_bas", [])),
    }


def onset_time_idx(panel: pd.DataFrame, treated: str) -> tuple[int, str]:
    """Index of the onset period inside the estimation frame's time axis (the first post period)."""
    rows = panel[(panel["zone"] == treated) & (panel["treated_post"] == 1)]
    if rows.empty:
        raise ValueError(f"{treated} never crosses the configured threshold")
    row = rows.sort_values("time_idx").iloc[0]
    return int(row["time_idx"]), str(row["period"])


def per_gw_reading(panel: pd.DataFrame, treated: str, onset: int, att: float) -> dict[str, float]:
    """Translate the mean gap into $/MWh per GW using the evidenced dose path.

    The synthetic unit holds DOM at its pre-onset data-center load, so the gap
    corresponds to the *increase* in load over that level. The pre-onset level is the
    mean of the evidenced July peaks before onset; the post level is the mean of the
    evidenced July peaks at or after onset within the sample.
    """
    dose = panel[(panel["zone"] == treated)].dropna(subset=["dc_load_gw"]).sort_values("time_idx")
    pre = dose[dose["time_idx"] < onset]["dc_load_gw"]
    post = dose[dose["time_idx"] >= onset]["dc_load_gw"]
    pre_level = float(pre.mean()) if len(pre) else float("nan")
    post_level = float(post.mean()) if len(post) else float("nan")
    increment = post_level - pre_level if np.isfinite(pre_level) else float("nan")
    return {
        "dose_pre_onset_gw": pre_level,
        "dose_post_mean_gw": post_level,
        # The last evidenced July peak in the sample. The per-GW reading divides by the
        # POST-PERIOD MEAN increment, not by this endpoint; reporting both stops a reader
        # from re-deriving the ratio against the wrong denominator.
        "dose_end_gw": float(post.iloc[-1]) if len(post) else float("nan"),
        "dose_increment_gw": increment,
        "per_gw_incremental": att / increment if increment and np.isfinite(increment) else float("nan"),
        "per_gw_gross": att / post_level if post_level and np.isfinite(post_level) else float("nan"),
        "n_post_dose_obs": int(len(post)),
    }


def duplicate_series(frame: pd.DataFrame, units: list[str], outcome: str = "retail_price_usd_mwh") -> dict[str, str]:
    """Units whose outcome path is identical to an earlier unit's.

    Retail prices are state-level series blended into zones, so zones served from one
    state (the three New Jersey zones; five Pennsylvania zones) carry the same outcome.
    They are legitimate donors for the fit, but for the permutation test they are one
    unit, not several: counting each copy would overstate the number of placebos.
    """
    wide = frame.pivot(index="time_idx", columns="zone", values=outcome)
    dup: dict[str, str] = {}
    seen: list[str] = []
    for unit in units:
        if unit not in wide.columns:
            continue
        for other in seen:
            if np.allclose(wide[unit].fillna(-1e9), wide[other].fillna(-1e9), atol=1e-6):
                dup[unit] = other
                break
        else:
            seen.append(unit)
    return dup


def in_space_placebos(
    frame: pd.DataFrame,
    *,
    treated: str,
    donors: list[str],
    treatment_period: int,
    predictors: list[str],
    n_outcome_predictors: int,
    maxiter: int,
    require_improvement: bool,
) -> pd.DataFrame:
    """Fit every donor as the pseudo-treated unit; the treated unit is never a donor.

    Donors whose outcome series duplicates another donor's are recorded as such and
    excluded from the permutation count (see `duplicate_series`).
    """
    dup = duplicate_series(frame, donors)
    rows = []
    for unit in donors:
        if unit in dup:
            rows.append({"unit": unit, "status": f"duplicate_series_of:{dup[unit]}", "att": np.nan,
                         "pre_rmspe": np.nan, "post_rmspe": np.nan, "rmspe_ratio": np.nan})
            continue
        pool = [d for d in donors if d != unit]
        try:
            fit = fit_synthetic_control(
                frame, treated_unit=unit, donor_units=pool, treatment_period=treatment_period,
                predictors=predictors, n_outcome_predictors=n_outcome_predictors,
                optimizer_maxiter=maxiter, require_improvement_over_uniform=require_improvement,
            )
            rows.append({"unit": unit, "status": "fitted", "att": fit.result.estimate,
                         "pre_rmspe": fit.pre_rmspe, "post_rmspe": fit.post_rmspe,
                         "rmspe_ratio": fit.rmspe_ratio})
        except (SynthFitError, ValueError) as exc:
            rows.append({"unit": unit, "status": f"failed: {exc}", "att": np.nan,
                         "pre_rmspe": np.nan, "post_rmspe": np.nan, "rmspe_ratio": np.nan})
    return pd.DataFrame(rows)


def permutation_pvalues(fit: SyntheticFit, placebos: pd.DataFrame) -> dict[str, float]:
    """Share of units (treated included) at least as extreme as the treated unit."""
    ok = placebos[(placebos["status"] == "fitted") & np.isfinite(placebos["rmspe_ratio"])]
    ratios = np.append(ok["rmspe_ratio"].to_numpy(dtype=float), fit.rmspe_ratio)
    atts = np.append(ok["att"].to_numpy(dtype=float), fit.result.estimate)
    n = ratios.size
    return {
        "p_rmspe_ratio": float(np.mean(ratios >= fit.rmspe_ratio - 1e-12)),
        "p_abs_gap": float(np.mean(np.abs(atts) >= abs(fit.result.estimate) - 1e-12)),
        "n_placebo_units": int(len(ok)),
        "n_placebo_duplicates": int(placebos["status"].str.startswith("duplicate_series_of").sum()),
        "n_placebo_failed": int((~placebos["status"].isin(["fitted"])
                                 & ~placebos["status"].str.startswith("duplicate_series_of")).sum()),
        "placebo_floor": 1.0 / n if n else np.nan,
        "placebo_att_q025": float(np.quantile(ok["att"], 0.025)) if len(ok) else np.nan,
        "placebo_att_q975": float(np.quantile(ok["att"], 0.975)) if len(ok) else np.nan,
    }


def run_variant(
    cfg: Config,
    panel: pd.DataFrame,
    *,
    label: str,
    donors: list[str],
    sample_end: str | None,
    with_placebos: bool = True,
) -> tuple[dict, SyntheticFit | None, pd.DataFrame]:
    """Fit one synthetic-control variant (donor pool x sample window), run its in-space placebos, and return the estimate row with its path, weights and placebo tables."""
    sc = cfg.get("estimation.synthetic_control", {}) or {}
    treated = str(sc.get("treated_unit", "DOM"))
    predictors = [c for c in sc.get("predictors", []) if c in panel.columns]
    n_out = int(sc.get("n_outcome_predictors", 10))
    maxiter = int(sc.get("optimizer_maxiter", 2000))
    require = bool(sc.get("require_improvement_over_uniform", True))
    frame = estimation_frame(cfg, panel, sample_end)
    onset, onset_period = onset_time_idx(frame, treated)
    donors = [d for d in donors if d in set(frame["zone"])]
    n_pre = int((frame[frame["zone"] == treated]["time_idx"] < onset).sum())
    base = {
        "estimator": "Classic synthetic control",
        "variant": label,
        "treated_unit": treated,
        "onset_period": onset_period,
        "sample_end": sample_end or "",
        "n_donors": len(donors),
        "donors": ";".join(donors),
        "pre_periods": n_pre,
    }
    if n_pre < int(sc.get("min_pre_periods", 18)):
        return {**base, "status": "not_estimable",
                "reason": f"only {n_pre} pre-onset months"}, None, pd.DataFrame()
    try:
        fit = fit_synthetic_control(
            frame, treated_unit=treated, donor_units=donors, treatment_period=onset,
            predictors=predictors, n_outcome_predictors=n_out, optimizer_maxiter=maxiter,
            require_improvement_over_uniform=require,
        )
    except (SynthFitError, ValueError) as exc:
        LOG.error("%s: synthetic control failed and is NOT written as an estimate: %s", label, exc)
        return {**base, "status": "not_estimable", "reason": str(exc)}, None, pd.DataFrame()

    dup = duplicate_series(frame, donors)
    top = sorted(fit.weights.items(), key=lambda kv: -kv[1])[:4]
    row = {
        **base, **fit.result.as_dict(), "status": "estimated", "reason": "",
        "estimand": "mean post-onset gap ($/MWh)",
        "n_distinct_donor_series": len(donors) - len(dup),
        "top_weights": "; ".join(f"{u} {w:.2f}" for u, w in top if w > 0.005),
        "pre_rmspe": fit.pre_rmspe, "post_rmspe": fit.post_rmspe,
        "rmspe_ratio": fit.rmspe_ratio, "uniform_pre_rmspe": float(np.sqrt(fit.loss_uniform)),
        "post_periods": int(fit.path["post"].sum()),
        **per_gw_reading(frame, treated, onset, fit.result.estimate),
    }
    placebos = pd.DataFrame()
    if with_placebos and bool(sc.get("placebo_inference", True)):
        placebos = in_space_placebos(
            frame, treated=treated, donors=donors, treatment_period=onset,
            predictors=predictors, n_outcome_predictors=n_out, maxiter=maxiter,
            require_improvement=require,
        )
        placebos["variant"] = label
        row.update(permutation_pvalues(fit, placebos))
    return row, fit, placebos


def augmented_variant(cfg: Config, panel: pd.DataFrame, donors: list[str], sample_end: str | None) -> dict:
    """Ridge-augmented synthetic control (Ben-Michael, Feller & Rothstein 2021).

    Allows negative weights, so it is not bound by the convex hull of the donors; a
    cross-check on whether the sparse convex fit is driving the sign of the gap. No
    permutation inference is run for it; its role is the point estimate.
    """
    from pysyncon import AugSynth

    sc = cfg.get("estimation.synthetic_control", {}) or {}
    treated = str(sc.get("treated_unit", "DOM"))
    frame = estimation_frame(cfg, panel, sample_end)
    onset, onset_period = onset_time_idx(frame, treated)
    donors = [d for d in donors if d in set(frame["zone"])]
    predictors = [c for c in sc.get("predictors", []) if c in frame.columns]
    periods = sorted(frame["time_idx"].unique())
    pre = [p for p in periods if p < onset]
    post = [p for p in periods if p >= onset]
    base = {"estimator": "Augmented synthetic control (ridge)", "variant": "augmented_ridge",
            "treated_unit": treated, "onset_period": onset_period, "sample_end": sample_end or "",
            "n_donors": len(donors), "donors": ";".join(donors), "pre_periods": len(pre)}
    try:
        work = frame[frame["zone"].isin([treated, *donors])]
        usable = [c for c in predictors if work[c].notna().all()]
        dataprep = Dataprep(
            foo=work, predictors=usable, predictors_op="mean", dependent="retail_price_usd_mwh",
            unit_variable="zone", time_variable="time_idx", treatment_identifier=treated,
            controls_identifier=donors, time_predictors_prior=pre, time_optimize_ssr=pre,
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model = AugSynth()
            model.fit(dataprep, lambda_=None)
        w = np.asarray(model.W, dtype=float)
        if not np.all(np.isfinite(w)):
            raise SynthFitError("augmented fit returned non-finite weights")
        att = model.att(post)
        top = sorted(zip(donors, w), key=lambda kv: -abs(kv[1]))[:4]
        return {**base, "status": "estimated", "reason": "", "estimate": float(att["att"]),
                "std_error": float(att["se"]), "estimand": "mean post-onset gap ($/MWh)",
                "pre_rmspe": float(np.sqrt(model.mspe())), "post_periods": len(post),
                "top_weights": "; ".join(f"{u} {v:+.2f}" for u, v in top),
                **per_gw_reading(frame, treated, onset, float(att["att"]))}
    except Exception as exc:  # reported, never hidden
        return {**base, "status": "not_estimable", "reason": f"{type(exc).__name__}: {exc}"}


def leave_one_donor_out(cfg: Config, panel: pd.DataFrame, donors: list[str], sample_end: str | None) -> pd.DataFrame:
    """Refit the primary variant dropping each donor in turn; the range of gaps is the donor-sensitivity band."""
    rows = []
    for dropped in donors:
        row, _, _ = run_variant(
            cfg, panel, label=f"leave_out_{dropped}", donors=[d for d in donors if d != dropped],
            sample_end=sample_end, with_placebos=False,
        )
        row["dropped_donor"] = dropped
        rows.append(row)
    return pd.DataFrame(rows)


def dose_response_table(fit: SyntheticFit, panel: pd.DataFrame, treated: str, onset: int) -> pd.DataFrame:
    """The gap at each evidenced post-onset July against the dose that month.

    This is the study's observable dose-response: one point per year in which PJM
    published DOM's data-center July peak, with the synthetic gap that month.
    """
    dose = panel[(panel["zone"] == treated)].dropna(subset=["dc_load_gw"]).sort_values("time_idx")
    pre_level = float(dose[dose["time_idx"] < onset]["dc_load_gw"].mean())
    merged = dose.merge(fit.path, on="time_idx", how="inner")
    merged = merged[merged["time_idx"] >= onset]
    out = merged[["period", "time_idx", "dc_load_gw", "actual", "synthetic", "gap"]].copy()
    out["dose_increment_gw"] = out["dc_load_gw"] - pre_level
    out["gap_per_gw_increment"] = out["gap"] / out["dose_increment_gw"].where(out["dose_increment_gw"] > 0)
    # Twelve-month mean gap around each July, so a single month's noise does not carry it.
    gap_by_t = fit.path.set_index("time_idx")["gap"]
    out["gap_12m_mean"] = [
        float(gap_by_t.loc[(gap_by_t.index >= t - 6) & (gap_by_t.index <= t + 5)].mean())
        for t in out["time_idx"]
    ]
    out["gap_12m_per_gw_increment"] = out["gap_12m_mean"] / out["dose_increment_gw"].where(out["dose_increment_gw"] > 0)
    return out.reset_index(drop=True)


def main() -> None:
    """CLI entry point: synthetic control on Dominion: the primary arm."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 5 -- SYNTHETIC CONTROL ON DOMINION (primary arm)")
    panel = load_analysis_panel(cfg)
    treated = str(cfg.get("estimation.synthetic_control.treated_unit", "DOM"))
    sample_end = cfg.get("estimation.sample_end")
    robustness_end = cfg.get("estimation.robustness_sample_end")
    pools = donor_pools(cfg, panel, treated)

    rows, placebo_frames = [], []
    primary_fit = None
    for label, donors in pools.items():
        row, fit, placebos = run_variant(cfg, panel, label=label, donors=donors, sample_end=sample_end)
        rows.append(row)
        if not placebos.empty:
            placebo_frames.append(placebos)
        if label == "primary_pjm_screened":
            primary_fit = fit
            primary_donors = donors
    if robustness_end:
        row, _, placebos = run_variant(
            cfg, panel, label="preregistered_window_2024_12", donors=pools["primary_pjm_screened"],
            sample_end=robustness_end,
        )
        rows.append(row)
        if not placebos.empty:
            placebo_frames.append(placebos)

    rows.append(augmented_variant(cfg, panel, pools["primary_pjm_screened"], sample_end))

    table = pd.DataFrame(rows)
    table["is_primary"] = table["variant"].eq("primary_pjm_screened")
    write_csv(table, cfg.table("synthetic_control_estimate.csv"))
    if placebo_frames:
        write_csv(pd.concat(placebo_frames, ignore_index=True), cfg.table("synthetic_control_placebos.csv"))

    if primary_fit is not None:
        frame = estimation_frame(cfg, panel, sample_end)
        onset, _ = onset_time_idx(frame, treated)
        months = frame[frame["zone"] == treated][["time_idx", "period"]].drop_duplicates()
        path = primary_fit.path.merge(months, on="time_idx", how="left")
        write_csv(path[["period", "time_idx", "actual", "synthetic", "gap", "post"]],
                  cfg.table("synthetic_control_path.csv"))
        write_csv(
            pd.DataFrame([{"unit": u, "weight": w} for u, w in primary_fit.weights.items()])
            .sort_values("weight", ascending=False),
            cfg.table("synthetic_control_weights.csv"),
        )
        write_csv(dose_response_table(primary_fit, frame, treated, onset),
                  cfg.table("synthetic_control_dose_response.csv"))
        write_csv(leave_one_donor_out(cfg, panel, primary_donors, sample_end),
                  cfg.table("synthetic_control_leave_one_out.csv"))

    show = [c for c in ("variant", "status", "estimate", "pre_rmspe", "rmspe_ratio", "p_rmspe_ratio",
                        "p_abs_gap", "per_gw_incremental", "n_donors", "reason") if c in table.columns]
    LOG.info("\n%s", table[show].to_string(index=False))
    LOG.info("wrote %s", cfg.table("synthetic_control_estimate.csv"))


if __name__ == "__main__":
    main()
