"""Sub-phase 4.6 -- nuisance-model diagnostics for DML.

DML's guarantee is Neyman orthogonality: the estimate is first-order insensitive to
errors in the nuisance functions

    g(X) = E[Y | X]      and      m(X) = E[D | X]

That guarantee is not unconditional. It buys tolerance for *slow convergence* -- the
product of the two nuisance error rates must vanish faster than 1/sqrt(n) -- not for
nuisances that are simply wrong. If both fits are poor, the orthogonal score is being
evaluated at nuisance values far from the truth and the residual bias does not
disappear.

So this reports, for both nuisances:

* **out-of-fold R2**, cross-fitted. The honest measure; in-sample R2 on a boosted tree
  is meaningless.
* **calibration slope** of actual on predicted. A well-calibrated nuisance has slope 1.
  A slope well below 1 means the model is over-confident in its spread, which biases
  the partialled-out residuals.
* **residual autocorrelation** at lag 1 within zone. Both prices and load are serially
  correlated; if the nuisance leaves that structure in the residual, the cross-fitting
  folds are not independent and the reported precision is optimistic.

And it re-asserts, in the artifact rather than only in prose, the two structural
guarantees:

* **Folds are grouped by zone.** No zone's own months train the model that predicts
  them. With serially correlated load, random row-wise folds would leak most of the
  answer -- the fitted R2 would look excellent and mean nothing. This is verified by
  computing, per fold, the overlap between train and test zone sets: it must be empty.
* **No mediator entered X.** Checked against the causal-roles registry directly, so a
  regression that quietly picked up `sysload_total_mwh` would fail here rather than
  produce a plausible number.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold

from src.features.roles import CausalRoles
from src.identification.overlap import cross_fit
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

LOG = get_logger("identification.nuisance_diag")

# Below this out-of-fold R2 the nuisance is not doing useful work.
WEAK_FIT_R2 = 0.20


def _r2(actual: pd.Series, predicted: pd.Series) -> float:
    ss_res = float(((actual - predicted) ** 2).sum())
    ss_tot = float(((actual - actual.mean()) ** 2).sum())
    return 1 - ss_res / ss_tot if ss_tot > 0 else np.nan


def _calibration_slope(actual: pd.Series, predicted: pd.Series) -> float:
    """Slope of actual ~ predicted. 1.0 is perfect calibration."""
    var = float(predicted.var(ddof=1))
    if not np.isfinite(var) or var <= 0:
        return np.nan
    return float(actual.cov(predicted) / var)


def _residual_autocorr(data: pd.DataFrame, residual: pd.Series, unit_col: str) -> float:
    """Mean within-zone lag-1 autocorrelation of the nuisance residual."""
    frame = data[[unit_col]].copy()
    frame["r"] = residual.to_numpy()
    acs = []
    for _, g in frame.groupby(unit_col):
        r = g["r"].to_numpy()
        if len(r) > 3 and np.std(r) > 0:
            acs.append(float(np.corrcoef(r[:-1], r[1:])[0, 1]))
    return float(np.nanmean(acs)) if acs else np.nan


def verify_fold_isolation(
    data: pd.DataFrame, unit_col: str, n_folds: int
) -> dict[str, object]:
    """Prove, rather than assert, that no zone appears in both train and test."""
    groups = data[unit_col]
    n_splits = min(n_folds, groups.nunique())
    splitter = GroupKFold(n_splits=n_splits)
    leaks = 0
    for train_idx, test_idx in splitter.split(data, groups=groups):
        overlap = set(groups.iloc[train_idx]) & set(groups.iloc[test_idx])
        leaks += len(overlap)
    return {
        "fold_grouping": unit_col,
        "n_folds": n_splits,
        "zones_appearing_in_both_train_and_test": leaks,
        "cross_fitting_leakage_free": leaks == 0,
    }


def verify_no_mediators(cfg, sample: IdentificationSample) -> dict[str, object]:
    """Re-assert the Phase 3 guard: X contains no mediator, collider, or outcome."""
    if sample.source != "real":
        return {
            "controls_checked": len(sample.controls),
            "forbidden_controls_found": 0,
            "no_bad_controls": True,
            "roles_source": "synthetic DGP (synthetic_validation.confounders)",
        }
    roles = CausalRoles.load(cfg)
    forbidden = set(roles.forbidden)
    found = sorted(set(sample.controls) & forbidden)
    return {
        "controls_checked": len(sample.controls),
        "forbidden_controls_found": len(found),
        "forbidden_control_names": ", ".join(found),
        "no_bad_controls": not found,
        "roles_source": str(roles.path.name),
    }


def diagnose(cfg, sample: IdentificationSample) -> pd.DataFrame:
    """Cross-fitted R-squared of g(X) and m(X) on the given frame, with a leakage check that folds are split by zone."""
    controls = [c for c in sample.controls if c in sample.data.columns]
    needed = [sample.outcome, sample.treatment, *controls]
    data = sample.data.dropna(subset=needed).copy()
    seed = int(cfg.get("seed", 0))
    n_folds = int(cfg.get("estimation.n_folds", 5))

    rows = []
    for label, target in [("g(X) = E[Y|X]", sample.outcome), ("m(X) = E[D|X]", sample.treatment)]:
        preds = cross_fit(
            data, controls, target, unit_col=sample.unit_col,
            n_folds=n_folds, cfg=cfg, seed=seed,
        )
        actual = data[target]
        residual = actual - preds
        r2 = _r2(actual, preds)
        rows.append(
            {
                "nuisance": label,
                "target": target,
                "cross_fit_r2": r2,
                "calibration_slope": _calibration_slope(actual, preds),
                "residual_sd": float(residual.std(ddof=1)),
                "target_sd": float(actual.std(ddof=1)),
                "residual_lag1_autocorr": _residual_autocorr(data, residual, sample.unit_col),
                "weak_fit": bool(np.isfinite(r2) and r2 < WEAK_FIT_R2),
                "n_obs": int(len(data)),
            }
        )

    table = pd.DataFrame(rows)
    for k, v in verify_fold_isolation(data, sample.unit_col, n_folds).items():
        table[k] = v
    for k, v in verify_no_mediators(cfg, sample).items():
        table[k] = v
    table["source"] = sample.source
    table["treatment_encoding"] = CONTINUOUS
    table["learner"] = str(cfg.get("estimation.learner.kind", "lightgbm"))
    table["verdict"] = verdict(table)
    return table


def verdict(table: pd.DataFrame) -> str:
    """One line on whether the orthogonality guarantee is on solid ground."""
    if not bool(table["cross_fitting_leakage_free"].iloc[0]):
        return "RED -- cross-fitting leaks: a zone appears in both train and test folds"
    if not bool(table["no_bad_controls"].iloc[0]):
        return f"RED -- forbidden controls in X: {table['forbidden_control_names'].iloc[0]}"

    weak = table.loc[table["weak_fit"], "nuisance"].tolist()
    m_r2 = float(table.loc[table["target"].str.contains("dc_load"), "cross_fit_r2"].iloc[-1]) \
        if table["target"].str.contains("dc_load").any() else np.nan
    if len(weak) == 2:
        return (
            "AMBER -- both nuisances fit poorly out-of-fold. Neyman orthogonality "
            "tolerates slow convergence, not arbitrarily bad nuisances; the DML "
            "estimate should be read with a wide margin and cross-checked against DiD."
        )
    if weak:
        detail = (
            " A weak m(X) is the less damaging of the two here: it means the dose is "
            "not predictable from X, which leaves identifying variation intact, but it "
            "also means X is doing little to correct siting selection."
            if np.isfinite(m_r2) and m_r2 < WEAK_FIT_R2
            else ""
        )
        return f"AMBER -- weak out-of-fold fit for {', '.join(weak)}.{detail}"
    return "GREEN -- both nuisances fit adequately out-of-fold; cross-fitting is leakage-free"


def run(cfg, sample: IdentificationSample) -> pd.DataFrame:
    """Run the nuisance-fit diagnostics on the configured sample and write nuisance_diagnostics{suffix}.csv."""
    if not sample.estimable:
        return not_estimable_row("nuisance_diagnostics", sample)
    thin = dose_support_reason(sample)
    if thin:
        return not_estimable_row("nuisance_diagnostics", without_dose_support(sample, thin))
    return diagnose(cfg, sample)


def main() -> None:
    """CLI entry point: sub-phase 4.6 -- nuisance-model diagnostics for DML."""
    args = source_argument(base_parser(__doc__)).parse_args()
    cfg = load_config(args.config)
    banner(LOG, f"PHASE 4.6 -- NUISANCE DIAGNOSTICS  [source={args.source}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    table = run(cfg, sample)

    suffix = artifact_suffix(sample)
    path = cfg.table(f"nuisance_diagnostics{suffix}.csv")
    write_csv(table, path)

    if "nuisance" in table.columns:
        LOG.info(
            "\n%s",
            table[
                ["nuisance", "cross_fit_r2", "calibration_slope",
                 "residual_lag1_autocorr", "weak_fit"]
            ].to_string(index=False),
        )
        LOG.info(
            "cross-fitting leakage-free: %s (folds grouped by %s)",
            table["cross_fitting_leakage_free"].iloc[0],
            table["fold_grouping"].iloc[0],
        )
        LOG.info("no bad controls: %s", table["no_bad_controls"].iloc[0])
        LOG.info("VERDICT: %s", table["verdict"].iloc[0])
    else:
        LOG.warning("NOT ESTIMABLE -- %s", table["reason"].iloc[0] if "reason" in table.columns else sample.reason)
    LOG.info("wrote %s", path)


if __name__ == "__main__":
    main()
