"""The zero protocol: an unevidenced zone-month must be missing, never zero.

These tests exist because the opposite behaviour shipped once. Filling the
zone-month grid with zeros manufactured a clean 19-zone control group out of the
absence of research, which is the most damaging error available to this study --
it does not look like missing data, it looks like a finding.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.treatment import build_treatment_panel
from src.utils.config import load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def events() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"zone": "DOM", "project_name": "A", "event_date": "2016-03", "mw": 40.0,
             "status": "in_service", "source_url": "https://example.org/a",
             "source_note": "test"},
            {"zone": "DOM", "project_name": "B", "event_date": "2018-09", "mw": 60.0,
             "status": "in_service", "source_url": "https://example.org/b",
             "source_note": "test"},
        ]
    )


def test_zones_without_evidence_are_missing_not_zero(cfg, events):
    panel = build_treatment_panel(cfg, events)
    others = panel[panel["zone"] != "DOM"]
    assert not others.empty, "fixture should leave most zones unevidenced"
    # The whole point: no value, and no zero masquerading as one.
    assert others["dc_load_gw"].isna().all()
    assert (others["value_status"] == "missing").all()
    assert (others["dc_load_gw"] == 0).sum() == 0


def test_months_before_a_zones_first_event_are_missing(cfg, events):
    panel = build_treatment_panel(cfg, events)
    dom = panel[panel["zone"] == "DOM"].sort_values("month")
    before = dom[dom["month"] < "2016-03"]
    assert not before.empty
    assert before["dc_load_gw"].isna().all(), (
        "months before the first evidenced event assert a level we do not have"
    )


def test_cumulation_holds_between_events_after_evidence_begins(cfg, events):
    panel = build_treatment_panel(cfg, events)
    dom = panel[panel["zone"] == "DOM"].set_index("month")["dc_load_gw"]
    # Between the two events the stock genuinely holds: capacity does not vanish.
    assert dom["2017-06"] == pytest.approx(0.040)
    assert dom["2019-01"] == pytest.approx(0.100)


def test_named_facilities_yield_a_lower_bound_not_a_value(cfg, events):
    panel = build_treatment_panel(cfg, events)
    dom = panel[(panel["zone"] == "DOM") & panel["dc_load_gw"].notna()]
    assert (dom["value_status"] == "lower_bound").all(), (
        "a sum over named facilities cannot be a level unless a source establishes "
        "that the facility list is complete"
    )


def test_lower_bound_below_threshold_leaves_treatment_undetermined(cfg, events):
    """Monotonicity is one-directional and the encoding must respect that."""
    panel = build_treatment_panel(cfg, events)
    dom = panel[(panel["zone"] == "DOM") & panel["dc_load_gw"].notna()]
    threshold = float(cfg.get("treatment.threshold_gw", 1.0))
    assert dom["dc_load_gw"].max() < threshold
    # Below the threshold a bound rules nothing out, so treated_post is null -- not 0.
    assert dom["treated_post"].isna().all()


def test_lower_bound_above_threshold_establishes_treatment(cfg):
    big = pd.DataFrame(
        [{"zone": "DOM", "project_name": "Huge", "event_date": "2017-01", "mw": 2500.0,
          "status": "in_service", "source_url": "https://example.org/h",
          "source_note": "test"}]
    )
    panel = build_treatment_panel(cfg, big)
    dom = panel[(panel["zone"] == "DOM") & (panel["month"] >= "2017-01")]
    assert (dom["treated_post"] == 1.0).all(), (
        "a bound at or above the threshold establishes treatment whatever the "
        "unfound remainder adds"
    )
