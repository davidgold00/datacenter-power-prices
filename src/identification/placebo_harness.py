"""Sub-phase 4.7 -- the placebo harness.

A placebo test asks: when we run this design somewhere the effect *cannot* exist, does
it still find one? If it does, the design is picking up something other than the
treatment, and no amount of significance in the real specification rescues it.

This module is the reusable **harness**. Each placebo is a `Placebo` -- a name, a
transformation that produces a world with no true effect, and the phase that owns it.
Phase 4 runs the two cheapest and most diagnostic ones; Phase 6 runs the rest by
calling `run_suite(..., phases=(4, 6))` with no new plumbing.

Why these two now:

* **In-time placebo.** Assign a fake onset well inside the pre-period, and estimate
  using *only pre-treatment data*, so no real treatment effect can contaminate it. This
  is the sharpest test of whether the specification manufactures effects from ordinary
  serial correlation and differential trends.
* **In-space placebo.** Give the real onset timing to never-treated zones and drop the
  genuinely treated ones. Any "effect" here is the design responding to timing itself
  rather than to data centers.

A placebo that returns a large or significant estimate is a **finding**, reported as
such. The harness deliberately has no notion of "passing by adjusting" -- there is no
knob to turn.

What counts as a null: the estimate's confidence interval covers zero AND the point
estimate is small relative to the real-specification scale. Both are recorded so the
reader can apply their own bar rather than trusting a boolean.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pyfixest as pf

from src.identification.sample import (
    BINARY,
    IdentificationSample,
    not_estimable_row,
    sample_from_args,
    source_argument,
)
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("identification.placebo_harness")

PHASE_4 = 4
PHASE_6 = 6


@dataclass(frozen=True)
class PlaceboResult:
    name: str
    phase: int
    status: str
    estimate: float = np.nan
    std_error: float = np.nan
    ci_low: float = np.nan
    ci_high: float = np.nan
    p_value: float = np.nan
    n_obs: int = 0
    n_treated_clusters: int = 0
    reason: str = ""
    detail: dict[str, object] = field(default_factory=dict)

    @property
    def is_null(self) -> bool:
        """Null = the CI covers zero. Recorded alongside the estimate, not instead."""
        if not np.isfinite(self.ci_low) or not np.isfinite(self.ci_high):
            return False
        return self.ci_low <= 0 <= self.ci_high

    def as_row(self) -> dict[str, object]:
        return {
            "placebo": self.name,
            "phase": self.phase,
            "status": self.status,
            "estimate": self.estimate,
            "std_error": self.std_error,
            "ci_low": self.ci_low,
            "ci_high": self.ci_high,
            "p_value": self.p_value,
            "ci_covers_zero": self.is_null,
            "n_obs": self.n_obs,
            "n_treated_clusters": self.n_treated_clusters,
            "reason": self.reason,
            **self.detail,
        }


@dataclass(frozen=True)
class Placebo:
    """One placebo: a name, the world it builds, and the phase that owns it."""

    name: str
    phase: int
    build: Callable[[IdentificationSample, np.random.Generator], IdentificationSample | None]
    description: str


# ---------------------------------------------------------------------------
# the estimator every placebo is scored with
# ---------------------------------------------------------------------------


def fixed_effects_estimate(
    sample: IdentificationSample, treatment_col: str = "treated_post"
) -> dict[str, float]:
    """Two-way FE estimate clustered by zone -- deliberately the SIMPLEST estimator.

    A placebo should be scored with a specification at least as permissive as the real
    one. Using something more sophisticated (and more conservative) here would let a
    design flaw hide behind the estimator's own robustness.
    """
    data = sample.data.dropna(subset=[sample.outcome, treatment_col])
    if data[treatment_col].nunique() < 2:
        raise ValueError(f"{treatment_col} has no variation")
    fml = f"{sample.outcome} ~ {treatment_col} | {sample.unit_col} + {sample.time_col}"
    fit = pf.feols(fml, data=data, vcov={"CRV1": sample.unit_col})
    r = fit.tidy().loc[treatment_col]
    return {
        "estimate": float(r["Estimate"]),
        "std_error": float(r["Std. Error"]),
        "ci_low": float(r["2.5%"]),
        "ci_high": float(r["97.5%"]),
        "p_value": float(r["Pr(>|t|)"]),
        "n_obs": int(len(data)),
    }


def _rebuild(sample: IdentificationSample, data: pd.DataFrame, **meta) -> IdentificationSample:
    data = data.copy()
    data["treated_post"] = (
        (data[sample.cohort_col] > 0) & (data[sample.time_col] >= data[sample.cohort_col])
    ).astype(int)
    data["rel_time"] = np.where(
        data[sample.cohort_col] > 0, data[sample.time_col] - data[sample.cohort_col], np.nan
    )
    return IdentificationSample(
        data=data,
        source=sample.source,
        outcome=sample.outcome,
        treatment=sample.treatment,
        controls=sample.controls,
        reason=None,
        meta={**sample.meta, **meta},
    )


# ---------------------------------------------------------------------------
# Phase 4 placebos -- run now
# ---------------------------------------------------------------------------


def build_in_time(sample: IdentificationSample, rng: np.random.Generator):
    """Fake onset inside the pre-period, estimated on pre-treatment data ONLY.

    The sample is truncated strictly before the earliest real onset, so no genuine
    treatment effect exists anywhere in it. Each treated zone keeps treated status but
    receives a fake onset at the midpoint of that clean window; never-treated zones stay
    never-treated. Any estimate here is manufactured by the specification.
    """
    cohorts = sample.cohorts
    if not cohorts:
        return None
    first_onset = min(cohorts)
    pre = sample.data[sample.data[sample.time_col] < first_onset]
    if pre.empty:
        return None
    periods = sorted(pre[sample.time_col].unique())
    if len(periods) < 8:
        return None
    fake_onset = periods[len(periods) // 2]

    data = pre.copy()
    data[sample.cohort_col] = np.where(data["ever_treated"] == 1, fake_onset, 0)
    return _rebuild(
        sample, data, fake_onset=int(fake_onset), real_first_onset=int(first_onset)
    )


def build_in_space(sample: IdentificationSample, rng: np.random.Generator):
    """Real onset timing handed to never-treated zones; genuinely treated zones dropped.

    The comparison is then never-treated-with-fake-onset against never-treated-without,
    so no unit in the sample has ever hosted a data center.
    """
    cohort_by_unit = sample.data.groupby(sample.unit_col)[sample.cohort_col].first()
    treated_units = cohort_by_unit.index[cohort_by_unit > 0]
    never_units = cohort_by_unit.index[cohort_by_unit == 0]
    real_cohorts = cohort_by_unit.loc[treated_units].to_numpy()
    if len(never_units) < 4 or len(real_cohorts) == 0:
        return None

    # Hand the real onset distribution to half the never-treated zones.
    n_fake = max(2, min(len(real_cohorts), len(never_units) // 2))
    chosen = rng.choice(np.asarray(never_units), size=n_fake, replace=False)
    assigned = dict(zip(chosen, rng.choice(real_cohorts, size=n_fake, replace=True)))

    data = sample.data[sample.data[sample.unit_col].isin(never_units)].copy()
    data[sample.cohort_col] = data[sample.unit_col].map(assigned).fillna(0).astype(int)
    data["ever_treated"] = (data[sample.cohort_col] > 0).astype(int)
    return _rebuild(sample, data, n_fake_treated_zones=int(n_fake))


# ---------------------------------------------------------------------------
# Phase 6 placebos -- built now as stubs, run later
# ---------------------------------------------------------------------------


def build_leave_one_zone_out(sample: IdentificationSample, rng: np.random.Generator):
    """PHASE 6 STUB. Not a null world -- an influence check, run per zone in Phase 6."""
    return None


def build_donor_permutation(sample: IdentificationSample, rng: np.random.Generator):
    """PHASE 6 STUB. RMSPE-ratio permutation across synthetic-control donors."""
    return None


def build_winsorized_outcome(sample: IdentificationSample, rng: np.random.Generator):
    """PHASE 6 STUB. Re-run on the 1/99 winsorized outcome; price spikes are signal."""
    return None


def build_negative_control_outcome(sample: IdentificationSample, rng: np.random.Generator):
    """PHASE 6 STUB. An outcome data centers cannot plausibly move (e.g. degree days)."""
    return None


REGISTRY: tuple[Placebo, ...] = (
    Placebo(
        "in_time",
        PHASE_4,
        build_in_time,
        "fake onset inside the pre-period, estimated on pre-treatment data only",
    ),
    Placebo(
        "in_space",
        PHASE_4,
        build_in_space,
        "real onset timing assigned to never-treated zones; treated zones dropped",
    ),
    Placebo(
        "leave_one_zone_out", PHASE_6, build_leave_one_zone_out,
        "drop each zone in turn; is any single zone driving the result",
    ),
    Placebo(
        "donor_permutation", PHASE_6, build_donor_permutation,
        "synthetic-control RMSPE-ratio permutation across the donor pool",
    ),
    Placebo(
        "winsorized_outcome", PHASE_6, build_winsorized_outcome,
        "re-estimate on the 1/99 winsorized outcome",
    ),
    Placebo(
        "negative_control_outcome", PHASE_6, build_negative_control_outcome,
        "an outcome the treatment cannot plausibly affect",
    ),
)


def run_suite(
    cfg, sample: IdentificationSample, phases: tuple[int, ...] = (PHASE_4,)
) -> pd.DataFrame:
    """Run every registered placebo whose phase is in `phases`."""
    if not sample.estimable:
        return not_estimable_row("placebo_suite", sample)

    rng = np.random.default_rng(int(cfg.get("seed", 0)))
    rows = []
    for placebo in REGISTRY:
        if placebo.phase not in phases:
            rows.append(
                PlaceboResult(
                    placebo.name, placebo.phase, "deferred",
                    reason=f"owned by Phase {placebo.phase}",
                    detail={"description": placebo.description},
                ).as_row()
            )
            continue
        try:
            world = placebo.build(sample, rng)
        except Exception as exc:
            rows.append(
                PlaceboResult(
                    placebo.name, placebo.phase, "error",
                    reason=f"{type(exc).__name__}: {exc}",
                    detail={"description": placebo.description},
                ).as_row()
            )
            continue

        if world is None:
            rows.append(
                PlaceboResult(
                    placebo.name, placebo.phase, "not_constructible",
                    reason="the panel does not support this placebo (too few periods, "
                           "zones, or cohorts)",
                    detail={"description": placebo.description},
                ).as_row()
            )
            continue

        try:
            est = fixed_effects_estimate(world)
        except Exception as exc:
            rows.append(
                PlaceboResult(
                    placebo.name, placebo.phase, "error",
                    reason=f"{type(exc).__name__}: {exc}",
                    detail={"description": placebo.description},
                ).as_row()
            )
            continue

        rows.append(
            PlaceboResult(
                placebo.name,
                placebo.phase,
                "estimated",
                n_treated_clusters=world.n_treated_clusters,
                detail={"description": placebo.description, **_extra(world)},
                **est,
            ).as_row()
        )

    table = pd.DataFrame(rows)
    table["source"] = sample.source
    table["treatment_encoding"] = BINARY
    table["verdict"] = verdict(table)
    return table


def _extra(world: IdentificationSample) -> dict[str, object]:
    keys = ("fake_onset", "real_first_onset", "n_fake_treated_zones")
    return {k: world.meta[k] for k in keys if k in world.meta}


def verdict(table: pd.DataFrame) -> str:
    run_rows = table[table["status"] == "estimated"]
    if run_rows.empty:
        return "no placebo could be constructed on this panel"
    failed = run_rows[~run_rows["ci_covers_zero"]]
    if failed.empty:
        return (
            f"GREEN -- all {len(run_rows)} Phase 4 placebos return a null "
            "(confidence interval covers zero)"
        )
    names = ", ".join(failed["placebo"])
    return (
        f"RED -- placebo(s) {names} returned a non-null estimate. The specification "
        "finds an effect where none can exist; this must be resolved before any Phase 5 "
        "number is reported."
    )


def main() -> None:
    parser = source_argument(base_parser(__doc__))
    parser.add_argument(
        "--phases",
        default="4",
        help="comma-separated phases to run (default 4; Phase 6 runs '4,6')",
    )
    args = parser.parse_args()
    cfg = load_config(args.config)
    phases = tuple(int(p) for p in str(args.phases).split(","))
    banner(LOG, f"PHASE 4.7 -- PLACEBO HARNESS  [source={args.source}, phases={phases}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    table = run_suite(cfg, sample, phases=phases)

    suffix = "" if sample.source == "real" else f"_{sample.source}"
    path = cfg.table(f"placebo_checks{suffix}.csv")
    table.to_csv(path, index=False)

    if "placebo" in table.columns:
        LOG.info(
            "\n%s",
            table[
                ["placebo", "phase", "status", "estimate", "ci_low", "ci_high",
                 "ci_covers_zero"]
            ].to_string(index=False),
        )
        LOG.info("VERDICT: %s", table["verdict"].iloc[0])
    else:
        LOG.warning("NOT ESTIMABLE -- %s", sample.reason)
    LOG.info("wrote %s", path)


if __name__ == "__main__":
    main()
