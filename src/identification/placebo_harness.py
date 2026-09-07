"""Sub-phases 4.7 and 6 -- the placebo harness.

A placebo test asks: when we run this design somewhere the effect *cannot* exist, does
it still find one? If it does, the design is picking up something other than the
treatment, and no amount of significance in the real specification rescues it.

Each placebo is a `Placebo`: a name, a transformation that produces a world, and the
phase that owns it. Two kinds of world are registered and the verdict treats them
differently:

* **Null worlds** (no true effect can exist): the in-time placebo, the in-space
  placebo, and the negative-control outcome. A non-null estimate here is a finding
  against the design.
* **Sensitivities** (a true effect may exist; the question is whether the estimate
  moves): leave-one-zone-out and the winsorized outcome. They are reported, not judged.

How a placebo is scored matters as much as which placebo is run. Placebo worlds have
one or two pseudo-treated zones, and at that count a cluster-robust confidence interval
over-rejects badly (`results/tables/inference_validation.csv`). So every estimate is
scored twice -- the two-way fixed-effects CRV1 interval, and **exact randomization
inference** over which zones carry the fake onsets -- and the null verdict uses the
randomization p-value. Both are written so the reader can apply their own bar.

Donor-permutation inference for the synthetic control lives with that estimator
(`results/tables/synthetic_control_placebos.csv`); it is listed here as delegated so the
registry stays complete.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pyfixest as pf

from src.identification.inference import randomization_inference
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

LOG = get_logger("identification.placebo_harness")

PHASE_4 = 4
PHASE_6 = 6
NULL_WORLD = "null_world"
SENSITIVITY = "sensitivity"
DELEGATED = "delegated"


@dataclass(frozen=True)
class PlaceboResult:
    """One placebo world's outcome: its kind (null_world, sensitivity, delegated), the estimate, the randomization p-value and the verdict."""
    name: str
    phase: int
    status: str
    kind: str = NULL_WORLD
    estimate: float = np.nan
    std_error: float = np.nan
    ci_low: float = np.nan
    ci_high: float = np.nan
    p_value: float = np.nan
    ri_p_value: float = np.nan
    ri_n_assignments: int = 0
    n_obs: int = 0
    n_treated_clusters: int = 0
    reason: str = ""
    detail: dict[str, object] = field(default_factory=dict)

    @property
    def ci_covers_zero(self) -> bool:
        if not np.isfinite(self.ci_low) or not np.isfinite(self.ci_high):
            return False
        return self.ci_low <= 0 <= self.ci_high

    @property
    def is_null(self) -> bool:
        """Null = the randomization p-value does not reject; the CRV1 CI is the fallback."""
        if np.isfinite(self.ri_p_value):
            return self.ri_p_value > 0.05
        return self.ci_covers_zero

    def as_row(self) -> dict[str, object]:
        return {
            "placebo": self.name,
            "phase": self.phase,
            "kind": self.kind,
            "status": self.status,
            "estimate": self.estimate,
            "std_error": self.std_error,
            "ci_low": self.ci_low,
            "ci_high": self.ci_high,
            "p_value_crv1": self.p_value,
            "ri_p_value": self.ri_p_value,
            "ri_n_assignments": self.ri_n_assignments,
            "ci_covers_zero": self.ci_covers_zero,
            "is_null": self.is_null if self.kind == NULL_WORLD else np.nan,
            "n_obs": self.n_obs,
            "n_treated_clusters": self.n_treated_clusters,
            "reason": self.reason,
            **self.detail,
        }


@dataclass(frozen=True)
class Placebo:
    """One placebo: a name, the world it builds, the phase that owns it, and its kind."""

    name: str
    phase: int
    build: Callable[[IdentificationSample, np.random.Generator], object]
    description: str
    kind: str = NULL_WORLD


# ---------------------------------------------------------------------------
# the estimator every placebo is scored with
# ---------------------------------------------------------------------------


def fixed_effects_estimate(
    sample: IdentificationSample, treatment_col: str = "treated_post", outcome: str | None = None
) -> dict[str, float]:
    """Two-way FE estimate clustered by zone -- deliberately the SIMPLEST estimator.

    A placebo should be scored with a specification at least as permissive as the real
    one. Using something more sophisticated (and more conservative) here would let a
    design flaw hide behind the estimator's own robustness.
    """
    outcome = outcome or sample.outcome
    data = sample.data.dropna(subset=[outcome, treatment_col])
    if data[treatment_col].nunique() < 2:
        raise ValueError(f"{treatment_col} has no variation")
    fml = f"{outcome} ~ {treatment_col} | {sample.unit_col} + {sample.time_col}"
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


def randomization_score(sample: IdentificationSample, *, seed: int, outcome: str | None = None) -> dict:
    """Exact (or sampled) randomization p-value for the same fixed-effects estimate."""
    world = sample
    if outcome and outcome != sample.outcome:
        world = IdentificationSample(
            data=sample.data, source=sample.source, outcome=outcome, treatment=sample.treatment,
            controls=sample.controls, reason=None, meta=sample.meta,
        )
    data = world.data.dropna(subset=[world.outcome]).copy()
    data["treated_post"] = (
        (data[world.cohort_col] > 0) & (data[world.time_col] >= data[world.cohort_col])
    ).astype(int)
    return randomization_inference(data, world, seed=seed)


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
# null worlds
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


NEGATIVE_CONTROL_OUTCOME = "cooling_degree_days"


def build_negative_control_outcome(sample: IdentificationSample, rng: np.random.Generator):
    """The real design run on an outcome data centers cannot move: cooling degree days.

    Same zones, same onsets, same estimator. A data center does not change the weather,
    so an "effect" here means the design responds to timing or composition, not to load.
    """
    if NEGATIVE_CONTROL_OUTCOME not in sample.data.columns:
        return None
    if sample.data[NEGATIVE_CONTROL_OUTCOME].notna().sum() < 100:
        return None
    return ("outcome", NEGATIVE_CONTROL_OUTCOME, sample)


# ---------------------------------------------------------------------------
# sensitivities (a true effect may exist)
# ---------------------------------------------------------------------------


def build_leave_one_zone_out(sample: IdentificationSample, rng: np.random.Generator):
    """Drop each never-treated zone in turn: is any single comparison zone carrying it?"""
    cohort_by_unit = sample.data.groupby(sample.unit_col)[sample.cohort_col].first()
    never_units = sorted(cohort_by_unit.index[cohort_by_unit == 0].tolist())
    if len(never_units) < 4:
        return None
    worlds = []
    for dropped in never_units:
        data = sample.data[sample.data[sample.unit_col] != dropped]
        worlds.append((dropped, _rebuild(sample, data, dropped_zone=dropped)))
    return ("many", worlds)


def build_winsorized_outcome(sample: IdentificationSample, rng: np.random.Generator):
    """Re-run on the 1/99 winsorized outcome; price spikes are signal, so this is a check."""
    col = f"{sample.outcome}_winsor"
    if col not in sample.data.columns or sample.data[col].notna().sum() < 100:
        return None
    return ("outcome", col, sample)


def build_donor_permutation(sample: IdentificationSample, rng: np.random.Generator):
    """Delegated: synthetic-control in-space placebos live with that estimator."""
    return ("delegated", "results/tables/synthetic_control_placebos.csv")


REGISTRY: tuple[Placebo, ...] = (
    Placebo("in_time", PHASE_4, build_in_time,
            "fake onset inside the pre-period, estimated on pre-treatment data only"),
    Placebo("in_space", PHASE_4, build_in_space,
            "real onset timing assigned to never-treated zones; treated zones dropped"),
    Placebo("negative_control_outcome", PHASE_6, build_negative_control_outcome,
            f"the real design on {NEGATIVE_CONTROL_OUTCOME}, which data centers cannot move"),
    Placebo("leave_one_zone_out", PHASE_6, build_leave_one_zone_out,
            "drop each comparison zone in turn; does the estimate move", kind=SENSITIVITY),
    Placebo("winsorized_outcome", PHASE_6, build_winsorized_outcome,
            "re-estimate on the 1/99 winsorized outcome", kind=SENSITIVITY),
    Placebo("donor_permutation", PHASE_6, build_donor_permutation,
            "synthetic-control in-space placebos over the donor pool", kind=DELEGATED),
)


def _score(world: IdentificationSample, *, seed: int, outcome: str | None = None) -> dict:
    est = fixed_effects_estimate(world, outcome=outcome)
    ri = randomization_score(world, seed=seed, outcome=outcome)
    return {
        **est,
        "ri_p_value": float(ri.get("p_value", np.nan)),
        "ri_n_assignments": int(ri.get("n_permutations", 0) or 0),
    }


def run_suite(
    cfg, sample: IdentificationSample, phases: tuple[int, ...] = (PHASE_4,)
) -> pd.DataFrame:
    """Run every registered placebo whose phase is in `phases`."""
    if not sample.estimable:
        return not_estimable_row("placebo_suite", sample)

    seed = int(cfg.get("seed", 0))
    rng = np.random.default_rng(seed)
    rows = []
    for placebo in REGISTRY:
        base = {"description": placebo.description}
        if placebo.phase not in phases:
            rows.append(PlaceboResult(placebo.name, placebo.phase, "deferred", placebo.kind,
                                      reason=f"owned by Phase {placebo.phase}", detail=base).as_row())
            continue
        try:
            world = placebo.build(sample, rng)
        except Exception as exc:
            rows.append(PlaceboResult(placebo.name, placebo.phase, "error", placebo.kind,
                                      reason=f"{type(exc).__name__}: {exc}", detail=base).as_row())
            continue
        if world is None:
            rows.append(PlaceboResult(
                placebo.name, placebo.phase, "not_constructible", placebo.kind,
                reason="the panel does not support this placebo (too few periods, zones, "
                       "cohorts, or the required column is absent)", detail=base).as_row())
            continue
        if isinstance(world, tuple) and world[0] == "delegated":
            rows.append(PlaceboResult(placebo.name, placebo.phase, "delegated", placebo.kind,
                                      reason=f"see {world[1]}", detail=base).as_row())
            continue
        try:
            if isinstance(world, tuple) and world[0] == "outcome":
                _, outcome, base_world = world
                est = _score(base_world, seed=seed, outcome=outcome)
                rows.append(PlaceboResult(
                    placebo.name, placebo.phase, "estimated", placebo.kind,
                    n_treated_clusters=base_world.n_treated_clusters,
                    detail={**base, "outcome": outcome}, **est).as_row())
            elif isinstance(world, tuple) and world[0] == "many":
                for dropped, w in world[1]:
                    est = _score(w, seed=seed)
                    rows.append(PlaceboResult(
                        placebo.name, placebo.phase, "estimated", placebo.kind,
                        n_treated_clusters=w.n_treated_clusters,
                        detail={**base, "dropped_zone": dropped}, **est).as_row())
            else:
                est = _score(world, seed=seed)
                rows.append(PlaceboResult(
                    placebo.name, placebo.phase, "estimated", placebo.kind,
                    n_treated_clusters=world.n_treated_clusters,
                    detail={**base, **_extra(world)}, **est).as_row())
        except Exception as exc:
            rows.append(PlaceboResult(placebo.name, placebo.phase, "error", placebo.kind,
                                      reason=f"{type(exc).__name__}: {exc}", detail=base).as_row())

    table = pd.DataFrame(rows)
    table["source"] = sample.source
    table["treatment_encoding"] = BINARY
    table["verdict"] = verdict(table)
    return table


def _extra(world: IdentificationSample) -> dict[str, object]:
    keys = ("fake_onset", "real_first_onset", "n_fake_treated_zones")
    return {k: world.meta[k] for k in keys if k in world.meta}


def verdict(table: pd.DataFrame) -> str:
    """Only null worlds are judged; sensitivities are reported."""
    nulls = table[(table["status"] == "estimated") & (table["kind"] == NULL_WORLD)]
    if nulls.empty:
        return "no null-world placebo could be constructed on this panel"
    failed = nulls[~nulls["is_null"].astype(bool)]
    basis = "randomization p > 0.05" if nulls["ri_p_value"].notna().all() else "CI covers zero"
    if failed.empty:
        return (
            f"GREEN -- all {len(nulls)} null-world placebos return a null ({basis})"
        )
    names = ", ".join(failed["placebo"])
    return (
        f"RED -- placebo(s) {names} returned a non-null estimate ({basis}). The "
        "specification finds an effect where none can exist; this must be resolved "
        "before any number from this encoding is reported."
    )


def main() -> None:
    """CLI entry point: sub-phases 4.7 and 6 -- the placebo harness."""
    parser = source_argument(base_parser(__doc__))
    parser.add_argument(
        "--phases",
        default="4",
        help="comma-separated phases to run (default 4; the robustness pass runs '4,6')",
    )
    args = parser.parse_args()
    cfg = load_config(args.config)
    phases = tuple(int(p) for p in str(args.phases).split(","))
    banner(LOG, f"PLACEBO HARNESS  [source={args.source}, phases={phases}]")

    sample = sample_from_args(cfg, args)
    LOG.info(sample.describe())
    table = run_suite(cfg, sample, phases=phases)

    suffix = artifact_suffix(sample)
    name = "placebo_checks" if phases == (PHASE_4,) else "robustness_placebos"
    path = write_csv(table, cfg.table(f"{name}{suffix}.csv"))

    if "placebo" in table.columns:
        show = [c for c in ("placebo", "kind", "status", "estimate", "ci_low", "ci_high",
                            "ri_p_value", "is_null", "dropped_zone", "outcome") if c in table.columns]
        LOG.info("\n%s", table[show].to_string(index=False))
        LOG.info("VERDICT: %s", table["verdict"].iloc[0])
    else:
        LOG.warning("NOT ESTIMABLE -- %s", sample.reason)
    LOG.info("wrote %s", path)


if __name__ == "__main__":
    main()
