"""The zone-month panel is a derived target: every cell must trace to an input.

The reconciliation gate is what distinguishes a regenerable dataset from a
spreadsheet. If a cell can be typed in by hand and survive, the file's
provenance columns are decoration.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.dc_panel import assert_reconciles, build_registry


@pytest.fixture
def registry() -> pd.DataFrame:
    events = pd.DataFrame(
        [
            {"zone": "DOM", "project_name": "A", "event_date": "2016-03", "mw": 40.0,
             "status": "in_service", "source_url": "https://example.org/a",
             "source_note": "t"},
            {"zone": "DOM", "project_name": "B", "event_date": "2018-09", "mw": 60.0,
             "status": "in_service", "source_url": "https://example.org/b",
             "source_note": "t"},
        ]
    )
    return build_registry(events)


@pytest.fixture
def levels() -> pd.DataFrame:
    return pd.DataFrame(
        [{"zone": "COMED", "period": "2019", "mw": 500.0,
          "source_url": "https://example.org/lvl"}]
    )


def _panel_row(**kw):
    base = {
        "zone": "DOM", "month": "2016-03", "dc_load_mw": 40.0, "value_status": "lower_bound",
        "contributing_ids": "DOM-001",
    }
    base.update(kw)
    return base


def test_a_reconciling_panel_passes(registry, levels):
    panel = pd.DataFrame([
        _panel_row(),
        _panel_row(month="2018-09", dc_load_mw=100.0, contributing_ids="DOM-001;DOM-002"),
        _panel_row(zone="COMED", month="2019-06", dc_load_mw=500.0,
                   value_status="evidenced_value", contributing_ids="LVL-COMED-2019"),
        _panel_row(zone="AECO", month="2019-06", dc_load_mw=float("nan"),
                   value_status="missing", contributing_ids=""),
    ])
    assert_reconciles(panel, registry, levels)


def test_hand_edited_value_is_rejected(registry, levels):
    """The failure this gate exists for: a number nudged in a text editor."""
    panel = pd.DataFrame([_panel_row(dc_load_mw=45.0)])
    with pytest.raises(ValueError, match="do not reconcile"):
        assert_reconciles(panel, registry, levels)


def test_value_without_provenance_is_rejected(registry, levels):
    panel = pd.DataFrame([_panel_row(contributing_ids="")])
    with pytest.raises(ValueError, match="no contributing ids"):
        assert_reconciles(panel, registry, levels)


def test_missing_cell_carrying_a_value_is_rejected(registry, levels):
    panel = pd.DataFrame([
        _panel_row(value_status="missing", dc_load_mw=40.0, contributing_ids="")
    ])
    with pytest.raises(ValueError, match="missing but carries a value"):
        assert_reconciles(panel, registry, levels)


def test_unknown_id_is_rejected(registry, levels):
    panel = pd.DataFrame([_panel_row(contributing_ids="DOM-999")])
    with pytest.raises(ValueError, match="not in any input"):
        assert_reconciles(panel, registry, levels)


def test_pre_window_energizations_are_kept_as_initial_stock():
    events = pd.DataFrame(
        [{"zone": "DOM", "project_name": "Old", "event_date": "2013-01", "mw": 13.0,
          "status": "in_service", "source_url": "https://example.org/o", "source_note": "t"}]
    )
    reg = build_registry(events)
    assert bool(reg["is_initial_stock"].iloc[0]), (
        "cumulative stock at the window's first month depends on pre-window "
        "energizations; dropping them understates the opening level"
    )
