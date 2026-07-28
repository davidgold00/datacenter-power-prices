"""Coverage-report integrity and the configured coverage floors.

These tests assert that the report *tells the truth*, not that every source is
present -- on a fresh checkout most sources are legitimately pending. What must
never happen is a pending source being reported as fine.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.report.coverage import SOURCES, apply_thresholds, collect, render_markdown
from src.utils.config import load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def coverage(cfg) -> pd.DataFrame:
    return apply_thresholds(cfg, collect(cfg))


def test_every_source_appears(cfg, coverage) -> None:
    """A source must never vanish from the report; absence reads as success."""
    assert len(coverage) == len(SOURCES)
    assert coverage["flags"].notna().all()
    assert (coverage["flags"].str.len() > 0).all()


def test_empty_sources_are_flagged(coverage) -> None:
    """Zero rows must always carry a non-ok flag."""
    empty = coverage[coverage["rows"] == 0]
    assert (empty["flags"] != "ok").all(), (
        f"unflagged empty sources: {empty.loc[empty.flags == 'ok', 'source'].tolist()}"
    )


def test_populated_sources_have_a_date_range_or_are_reference(coverage) -> None:
    populated = coverage[coverage["rows"] > 0]
    for _, row in populated.iterrows():
        # The crosswalk is a-temporal reference data; everything else is dated.
        if row["source"] == "crosswalk":
            continue
        assert row["date_min"] and row["date_max"], f"{row['source']} has no date range"


def test_threshold_flags_apply(cfg) -> None:
    """A short, gappy source must be flagged against the configured floors."""
    min_months = int(cfg.get("data.coverage.min_months", 120))
    df = pd.DataFrame([{
        "source": "fake", "table": "t", "rows": 10, "date_min": "2024-01",
        "date_max": "2024-06", "n_units": 1, "unit_kind": "state",
        "pct_missing_key": 50.0, "key_column": "v", "fetch_timestamp": "",
        "flags": "", "notes": "",
    }])
    out = apply_thresholds(cfg, df)
    assert out["months_spanned"].iloc[0] == 6
    assert "SHORT SPAN" in out["flags"].iloc[0]
    assert "MISSINGNESS" in out["flags"].iloc[0]
    assert min_months > 6


def test_compliant_source_is_not_flagged(cfg) -> None:
    df = pd.DataFrame([{
        "source": "fake", "table": "t", "rows": 5000, "date_min": "2015-01",
        "date_max": "2026-06", "n_units": 41, "unit_kind": "state",
        "pct_missing_key": 0.1, "key_column": "v", "fetch_timestamp": "",
        "flags": "", "notes": "",
    }])
    out = apply_thresholds(cfg, df)
    assert out["flags"].iloc[0] == "ok"
    assert out["months_spanned"].iloc[0] == 138


def test_markdown_renders_and_names_flagged_sources(cfg, coverage) -> None:
    md = render_markdown(cfg, coverage)
    assert "# Data coverage" in md
    assert "## Flagged sources" in md
    # Bracket access, not `.flags`: DataFrame.flags is a pandas property.
    for _, row in coverage[coverage["flags"] != "ok"].iterrows():
        assert row["source"] in md


def test_crosswalk_meets_zone_floor(cfg, coverage) -> None:
    min_zones = int(cfg.get("data.coverage.min_pjm_zones", 20))
    row = coverage[coverage["source"] == "crosswalk"]
    if row.empty or row["rows"].iloc[0] == 0:
        pytest.skip("crosswalk not built")
    from src.data.crosswalk import CrosswalkBuilder

    xw = CrosswalkBuilder(cfg).load()
    n_zones = xw.loc[xw.unit_kind == "pjm_zone", "unit"].nunique()
    assert n_zones >= min_zones


def test_source_availability_floors_are_declared(cfg) -> None:
    """A source that cannot reach the panel start must say so in config.

    EIA-930 begins 2019-01 while the panel begins 2015-01. Recording that as
    `available_from` keeps the fetcher from issuing requests the source cannot
    answer, and keeps the shortfall visible instead of looking like a silent
    empty result.
    """
    panel_start = str(cfg.get("data.window.start"))
    tables = cfg.get("data.eia.tables", {})
    floors = {t: s.get("available_from") for t, s in tables.items() if s.get("available_from")}
    assert floors, "no availability floors declared; EIA-930 needs one"
    for table, floor in floors.items():
        assert str(floor) >= panel_start, f"{table} floor {floor} precedes panel start"


def test_hourly_chunking_starts_at_the_availability_floor(cfg) -> None:
    """year_chunks must begin at the floor, not the panel start."""
    from src.data.base import year_chunks

    floor = str(cfg.get("data.eia.tables.rto_region.available_from"))
    end = str(cfg.get("data.window.end"))
    chunks = year_chunks(floor, end)
    assert chunks[0][0] == int(floor[:4])
    assert chunks[0][1] == floor
    # Nothing before the floor is ever requested.
    assert all(lo >= floor for _, lo, _ in chunks)
