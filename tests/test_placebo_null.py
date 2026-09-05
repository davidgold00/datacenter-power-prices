"""Placebos must return nulls on worlds where no effect can exist.

The in-time and in-space placebos are the harness's own correctness check: each builds
a world with no true treatment effect, so a non-null estimate means the specification is
manufacturing effects out of serial correlation, differential trends, or timing alone.

Also asserted here: the Phase 6 placebos stay *registered but deferred*, so the suite
cannot silently lose a test between phases.
"""

from __future__ import annotations

import numpy as np
import pytest

from src.identification.placebo_harness import (
    PHASE_4,
    PHASE_6,
    REGISTRY,
    build_in_space,
    build_in_time,
    fixed_effects_estimate,
    run_suite,
)
from src.identification.sample import make_parallel_trends_panel
from src.utils.config import load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config("conf/config.yaml")


@pytest.fixture
def null_panel():
    """A panel with a real treatment effect but no pre-period or cross-zone contamination."""
    return make_parallel_trends_panel(trend_strength=0.0, effect=5.0, seed=3)


def test_in_time_placebo_returns_null(cfg, null_panel):
    """A fake onset inside the pre-period must not produce an effect."""
    rng = np.random.default_rng(0)
    world = build_in_time(null_panel, rng)
    assert world is not None, "the in-time placebo could not be constructed"

    # The placebo world must contain no genuinely post-treatment observation.
    assert world.data["time_idx"].max() < min(null_panel.cohorts), (
        "in-time placebo leaked post-treatment periods into the sample"
    )

    est = fixed_effects_estimate(world)
    assert est["ci_low"] <= 0 <= est["ci_high"], (
        f"in-time placebo found an effect where none exists: "
        f"{est['estimate']:.3f} [{est['ci_low']:.3f}, {est['ci_high']:.3f}]"
    )


def test_in_space_placebo_returns_null(cfg, null_panel):
    """Real onset timing given to never-treated zones must not produce an effect."""
    rng = np.random.default_rng(0)
    world = build_in_space(null_panel, rng)
    assert world is not None, "the in-space placebo could not be constructed"

    # No genuinely treated zone may survive into the placebo world.
    cohort_by_zone = null_panel.data.groupby("zone")["cohort_idx"].first()
    really_treated = set(cohort_by_zone.index[cohort_by_zone > 0])
    assert not (set(world.data["zone"]) & really_treated), (
        "in-space placebo retained genuinely treated zones"
    )

    est = fixed_effects_estimate(world)
    assert est["ci_low"] <= 0 <= est["ci_high"], (
        f"in-space placebo found an effect among never-treated zones: "
        f"{est['estimate']:.3f} [{est['ci_low']:.3f}, {est['ci_high']:.3f}]"
    )


def test_suite_runs_phase4_and_defers_phase6(cfg, null_panel):
    table = run_suite(cfg, null_panel, phases=(PHASE_4,))

    phase4 = table[table["phase"] == PHASE_4]
    phase6 = table[table["phase"] == PHASE_6]

    assert set(phase4["status"]) == {"estimated"}, (
        f"a Phase 4 placebo did not run: {phase4[['placebo', 'status', 'reason']].to_dict('records')}"
    )
    assert set(phase6["status"]) == {"deferred"}
    assert phase4["ci_covers_zero"].all(), "a Phase 4 placebo returned a non-null estimate"
    assert str(table["verdict"].iloc[0]).startswith("GREEN")


def test_registry_covers_every_phase6_placebo_the_brief_names():
    """Phase 6's suite must already be registered, so nothing is lost between phases."""
    registered = {p.name for p in REGISTRY}
    required = {
        "leave_one_zone_out",
        "donor_permutation",
        "winsorized_outcome",
        "negative_control_outcome",
    }
    assert required <= registered, f"missing Phase 6 placebo stubs: {required - registered}"
    assert {p.name for p in REGISTRY if p.phase == PHASE_4} == {"in_time", "in_space"}


def test_placebo_on_a_panel_with_a_real_effect_is_not_automatically_null(cfg):
    """The harness must be capable of failing -- otherwise a null proves nothing.

    Scored on the genuinely treated panel with its real onsets, the same estimator does
    detect the injected effect. That is what makes the placebo nulls above informative
    rather than a property of an inert test.
    """
    sample = make_parallel_trends_panel(trend_strength=0.0, effect=8.0, seed=3)
    est = fixed_effects_estimate(sample)
    assert not (est["ci_low"] <= 0 <= est["ci_high"]), (
        "the scoring estimator failed to detect an 8 $/MWh effect, so a placebo null "
        "from it would carry no information"
    )
