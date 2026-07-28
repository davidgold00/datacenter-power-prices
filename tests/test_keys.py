"""Primary-key integrity: no duplicate keys survive standardization.

A duplicate (zone, period) row silently becomes a weighted average or a
row-multiplying join in Phase 3, so it must fail here instead.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.base import SchemaDrift, dedupe_key_check
from src.data.crosswalk import CrosswalkBuilder
from src.data.eia import (
    DegreeDayFetcher,
    FuelTypeFetcher,
    HenryHubFetcher,
    RegionDataFetcher,
    RetailSalesFetcher,
)
from src.data.imm import ImmAttributionLoader
from src.data.pjm import CapacityFetcher, DayAheadLmpFetcher
from src.utils.config import load_config

KEYED_SOURCES = [
    CrosswalkBuilder,
    RetailSalesFetcher,
    HenryHubFetcher,
    DegreeDayFetcher,
    RegionDataFetcher,
    FuelTypeFetcher,
    CapacityFetcher,
    DayAheadLmpFetcher,
    ImmAttributionLoader,
]


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.mark.parametrize("factory", KEYED_SOURCES, ids=lambda f: f.__name__)
def test_no_duplicate_keys(cfg, factory) -> None:
    fetcher = factory(cfg)
    keys = list(fetcher.KEY_COLUMNS)
    assert keys, f"{factory.__name__} declares no KEY_COLUMNS"
    try:
        df = fetcher.load(validate=False)
    except FileNotFoundError as exc:
        pytest.skip(f"{factory.__name__} not fetched: {exc}")
    if df.empty:
        pytest.skip(f"{factory.__name__} is empty")
    missing = [k for k in keys if k not in df.columns]
    assert not missing, f"{factory.__name__} is missing key columns {missing}"
    dupes = df.duplicated(keys).sum()
    assert dupes == 0, f"{factory.__name__} has {dupes} duplicate rows on {keys}"


def test_dedupe_key_check_raises_on_duplicates() -> None:
    df = pd.DataFrame({"zone": ["DOM", "DOM"], "month": ["2020-01", "2020-01"], "v": [1, 2]})
    with pytest.raises(SchemaDrift):
        dedupe_key_check(df, ("zone", "month"), "test")


def test_dedupe_key_check_passes_on_unique_keys() -> None:
    df = pd.DataFrame({"zone": ["DOM", "DOM"], "month": ["2020-01", "2020-02"], "v": [1, 2]})
    dedupe_key_check(df, ("zone", "month"), "test")


def test_capacity_covers_every_zone_per_delivery_year(cfg) -> None:
    """A missing zone-year would silently drop that zone from the capacity outcome."""
    fetcher = CapacityFetcher(cfg)
    try:
        df = fetcher.load()
    except FileNotFoundError as exc:
        pytest.skip(f"capacity not built: {exc}")
    zones = set(cfg.get("markets.pjm_zones", []))
    per_year = df.groupby("delivery_year")["zone"].apply(set)
    for year, present in per_year.items():
        assert present == zones, f"{year} missing zones {sorted(zones - present)}"


def test_crosswalk_states_are_all_configured(cfg) -> None:
    """Every state a unit maps to must be in the configured EIA facet list."""
    xw = CrosswalkBuilder(cfg).load()
    configured = set(cfg.get("data.states", []))
    used = set(xw["state"])
    assert used <= configured, f"crosswalk uses unconfigured states: {sorted(used - configured)}"
