"""Sub-phase 4.3 -- coefficient stability and sensitivity to unobservables.

Conditional ignorability is the assumption DML rests on, and it is untestable: no
amount of data reveals whether an unobserved confounder is lurking. What *can* be done
is bound it, and the bound has two parts.

**Part 1 -- movement.** Estimate the treatment-outcome association across nested
control sets: fixed effects only, then + weather, then + fuel cost, then the full `X`.
If the coefficient barely moves as informative controls are added, the remaining
selection has to be of an unusual kind to overturn it. If it swings, observables are
doing real work and unobservables plausibly could too.

**Part 2 -- Oster's delta.** Movement alone is not enough, and this is the part most
write-ups get wrong. A coefficient can be stable simply because the added controls
explain nothing -- stability with no R2 gain is uninformative, not reassuring. Oster
(2019) makes that precise: how much coefficient stability tells you depends on how much
of the outcome's variance the controls actually explain, and on how much is explainable
in principle (`R2_max`).

Two numbers are reported:

* **delta** -- how strongly selection on unobservables would have to run, relative to
  selection on observables, to drive the effect to zero. `delta > 1` means unobservables
  would need to matter *more* than everything already controlled for, the conventional
  bar for a robust result.
* **beta_star** -- the bias-adjusted coefficient at `delta = 1` (equal selection): the
  point estimate if unobservables are exactly as important as observables.

`R2_max` is an assumption, not a datum. The convention `R2_max = min(1, 1.3 x R2_full)`
is used, reported *as an assumption*, and varied in a sensitivity, because delta is
genuinely sensitive to it.

The blocks come from `conf/config.yaml`, but every entry is intersected against the
causal-roles registry first: the config orders the table, the registry decides what is
admissible.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pyfixest as pf

from src.features.roles import CausalRoles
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

LOG = get_logger("identification.coef_stability")

# Oster's convention. Stated here, reported in the artifact, and varied in the
# sensitivity -- never buried as a magic number.
R2_MAX_MULTIPLIER = 1.3
R2_MAX_SENSITIVITIES = (1.0, 1.3, 1.5, 2.0)


def admissible_blocks(cfg, sample: IdentificationSample) -> dict[str, list[str]]:
    """Config block order, filtered to variables the roles registry calls confounders.

    `confounders.blocks` exists to *order* this table. It is not the authority on what
    X is -- `causal_roles.csv` is -- so anything in a block not tagged `confounder`
    there is dropped, loudly.
    """
    if sample.source != "real":
        # The synthetic DGP names its own confounders; split them so the nesting
        # structure is still exercised.
        controls = sample.numeric_controls()
        half = max(1, len(controls) // 2)
        return {"none": [], "first_half": controls[:half], "second_half": controls[half:]}

    blocks = cfg.get("confounders.blocks", {}) or {}
    allowed = set(CausalRoles.load(cfg).control_set)
    out: dict[str, list[str]] = {}
    for name, entries in blocks.items():
        entries = list(entries or [])
        admissible = [e for e in entries if e in allowed and e in sample.data.columns]
        rejected = sorted(set(entries) - set(admissible))
        if rejected:
            LOG.warning(
                "block %r: dropped %s (not tagged `confounder` in causal_roles.csv, "
                "or absent from the panel)",
                name,
                rejected,
            )
        out[name] = admissible
    return out


def _fit(
    data: pd.DataFrame, sample: IdentificationSample, controls: list[str]
) -> dict[str, float]:
    """Two-way fixed-effects fit of Y on D plus `controls`, clustered by zone.

    `r2_within` is the R2 handed to Oster's formulas: the fixed effects are partialled
    out of every specification, so the comparison is like-for-like. Using the total R2
    would let the constant explanatory power of the zone dummies swamp exactly the
    movement the bound is trying to read.
    """
    rhs = " + ".join([sample.treatment, *controls]) if controls else sample.treatment
    fml = f"{sample.outcome} ~ {rhs} | {sample.unit_col} + {sample.time_col}"
    fit = pf.feols(fml, data=data, vcov={"CRV1": sample.unit_col})
    row = fit.tidy().loc[sample.treatment]
    r2w, r2 = fit._r2_within, fit._r2
    return {
        "estimate": float(row["Estimate"]),
        "std_error": float(row["Std. Error"]),
        "p_value": float(row["Pr(>|t|)"]),
        "ci_low": float(row["2.5%"]),
        "ci_high": float(row["97.5%"]),
        "r2_within": float(r2w) if r2w is not None and np.isfinite(r2w) else np.nan,
        "r2": float(r2) if r2 is not None and np.isfinite(r2) else np.nan,
    }


def oster_delta(
    beta_full: float,
    r2_full: float,
    beta_restricted: float,
    r2_restricted: float,
    r2_max: float,
) -> float:
    """Selection on unobservables relative to observables needed to null the effect.

    The standard approximation (Oster 2019, eq. 4 solved at beta = 0):

        delta ~ [ beta_full * (R2_full - R2_restricted) ]
                / [ (beta_restricted - beta_full) * (R2_max - R2_full) ]

    Returns NaN when the denominator vanishes -- the controls moved the coefficient not
    at all, or `R2_max` equals `R2_full`. That is a genuinely *undefined* delta, not an
    infinite one, and it is reported as undefined rather than printed as a reassuringly
    large number.
    """
    denom = (beta_restricted - beta_full) * (r2_max - r2_full)
    if not np.isfinite(denom) or abs(denom) < 1e-12:
        return np.nan
    return float((beta_full * (r2_full - r2_restricted)) / denom)


def oster_beta_star(
    beta_full: float,
    r2_full: float,
    beta_restricted: float,
    r2_restricted: float,
    r2_max: float,
    delta: float = 1.0,
) -> float:
    """Bias-adjusted coefficient under proportional selection of strength `delta`."""
    gap = r2_full - r2_restricted
    if not np.isfinite(gap) or abs(gap) < 1e-12:
        return np.nan
    return float(beta_full - delta * (beta_restricted - beta_full) * (r2_max - r2_full) / gap)


def _oster_verdict(row: pd.Series) -> str:
    delta = row["delta"]
    if not np.isfinite(delta):
        return (
            "undefined -- the controls moved the coefficient by ~0, so delta has no "
            "finite value; stability here is uninformative, not reassuring"
        )
    if abs(delta) > 1 and row["sign_stable_at_delta_1"]:
        return f"GREEN -- |delta| = {abs(delta):.2f} > 1 and the sign survives equal selection"
    if abs(delta) > 1:
        return f"AMBER -- |delta| = {abs(delta):.2f} > 1 but the sign flips at delta = 1"
    return (
        f"RED -- |delta| = {abs(delta):.2f} < 1: unobservables weaker than observables "
        "would suffice to null the effect"
    )


def run(cfg, sample: IdentificationSample) -> dict[str, pd.DataFrame]:
    """Add confounder blocks sequentially, record how the dose coefficient moves, compute Oster's delta, and write coef_stability{suffix}.csv."""
    if not sample.estimable:
        return {
            "stability": not_estimable_row("coefficient_stability", sample),
            "oster": not_estimable_row("oster_bound", sample),
        }
    thin = dose_support_reason(sample)
    if thin:
        # One dosed zone leaves nothing for the zone fixed effect to compare against;
        # the coefficient would be that zone's own time-series slope, and Oster's bound
        # on it would be a statement about nothing.
        sample = without_dose_support(sample, thin)
    unavailable = {
        "stability": not_estimable_row("coefficient_stability", sample),
        "oster": not_estimable_row("oster_bound", sample),
    }
    if thin:
        return unavailable

    blocks = admissible_blocks(cfg, sample)
    all_controls = sorted({c for entries in blocks.values() for c in entries})
    needed = [
        c for c in [sample.outcome, sample.treatment, *all_controls] if c in sample.data.columns
    ]
    # ONE fixed sample across every specification. Letting the sample shrink as
    # controls are added would confound coefficient movement with composition change,
    # which is the easiest way to misread this table.
    data = sample.data.dropna(subset=needed).copy()
    if data.empty:
        return unavailable

    rows: list[dict[str, object]] = []
    controls: list[str] = []
    for name, entries in blocks.items():
        controls = controls + [c for c in entries if c not in controls]
        try:
            res = _fit(data, sample, controls)
        except Exception as exc:
            LOG.warning("block %r failed: %s: %s", name, type(exc).__name__, exc)
            continue
        rows.append(
            {
                "through_block": name,
                "n_controls": len(controls),
                "controls": ", ".join(controls) if controls else "(fixed effects only)",
                "n_obs": int(len(data)),
                **res,
            }
        )

    stability = pd.DataFrame(rows)
    if stability.empty:
        return unavailable

    stability["source"] = sample.source
    stability["treatment_encoding"] = CONTINUOUS
    base = float(stability.iloc[0]["estimate"])
    stability["pct_change_from_baseline"] = np.where(
        abs(base) > 1e-12, 100 * (stability["estimate"] - base) / abs(base), np.nan
    )

    restricted, full = stability.iloc[0], stability.iloc[-1]
    oster_rows = []
    for mult in R2_MAX_SENSITIVITIES:
        r2_max = min(1.0, mult * full["r2_within"])
        delta = oster_delta(
            full["estimate"], full["r2_within"],
            restricted["estimate"], restricted["r2_within"], r2_max,
        )
        beta_star = oster_beta_star(
            full["estimate"], full["r2_within"],
            restricted["estimate"], restricted["r2_within"], r2_max, delta=1.0,
        )
        oster_rows.append(
            {
                "r2_max_multiplier": mult,
                "r2_max": r2_max,
                "is_primary": mult == R2_MAX_MULTIPLIER,
                "beta_restricted": restricted["estimate"],
                "r2_restricted": restricted["r2_within"],
                "beta_full": full["estimate"],
                "r2_full": full["r2_within"],
                "delta": delta,
                "beta_star_at_delta_1": beta_star,
                "sign_stable_at_delta_1": bool(
                    np.isfinite(beta_star) and np.sign(beta_star) == np.sign(full["estimate"])
                ),
                "robust_delta_gt_1": bool(np.isfinite(delta) and abs(delta) > 1),
            }
        )
    oster = pd.DataFrame(oster_rows)
    oster["source"] = sample.source
    oster["treatment_encoding"] = CONTINUOUS
    oster["r2_max_assumption"] = (
        "R2_max = min(1, multiplier x R2_full) on the WITHIN R2 (fixed effects "
        "partialled out). R2_max is an ASSUMPTION about how much of the outcome is "
        "explainable in principle, not an estimate."
    )
    oster["verdict"] = [_oster_verdict(r) for _, r in oster.iterrows()]
    return {"stability": stability, "oster": oster}


def main() -> None:
    """CLI entry point: sub-phase 4.3 -- coefficient stability and sensitivity to unobservables."""
    args = source_argument(base_parser(__doc__)).parse_args()
    cfg = load_config(args.config)
    banner(LOG, f"PHASE 4.3 -- COEFFICIENT STABILITY & OSTER BOUND  [source={args.source}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    out = run(cfg, sample)

    suffix = artifact_suffix(sample)
    stab_path = cfg.table(f"coef_stability{suffix}.csv")
    oster_path = cfg.table(f"oster_bound{suffix}.csv")
    write_csv(out["stability"], stab_path)
    write_csv(out["oster"], oster_path)

    if "estimate" in out["stability"].columns:
        LOG.info(
            "\n%s",
            out["stability"][
                ["through_block", "n_controls", "estimate", "std_error", "r2_within",
                 "pct_change_from_baseline"]
            ].to_string(index=False),
        )
        primary = out["oster"][out["oster"]["is_primary"]]
        if not primary.empty:
            r = primary.iloc[0]
            LOG.info(
                "Oster (R2_max = %.3f): delta = %s, beta* at delta=1 = %s",
                r["r2_max"],
                f"{r['delta']:.3f}" if np.isfinite(r["delta"]) else "undefined",
                f"{r['beta_star_at_delta_1']:.3f}"
                if np.isfinite(r["beta_star_at_delta_1"])
                else "undefined",
            )
            LOG.info("VERDICT: %s", r["verdict"])
    else:
        LOG.warning("NOT ESTIMABLE -- %s", out['stability']["reason"].iloc[0] if "reason" in out['stability'].columns else sample.reason)

    for p in (stab_path, oster_path):
        LOG.info("wrote %s", p)


if __name__ == "__main__":
    main()
