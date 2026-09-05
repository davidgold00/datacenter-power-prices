"""Every source's cached output validates against its declared pandera schema.

Sources that are not yet fetched (pending a key, pending a manual download, or
awaiting curation) skip rather than fail, so the suite stays green on a clean
checkout while still catching schema drift the moment data lands.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.base import SchemaDrift
from src.data.crosswalk import CrosswalkBuilder
from src.data.eia import (
    DEGREE_DAY_SCHEMA,
    FUEL_SCHEMA,
    HENRY_HUB_SCHEMA,
    REGION_SCHEMA,
    RETAIL_SCHEMA,
    DegreeDayFetcher,
    FuelTypeFetcher,
    HenryHubFetcher,
    RegionDataFetcher,
    RetailSalesFetcher,
    fuel_shares,
)
from src.data.imm import ImmAttributionLoader
from src.data.noaa import NoaaDegreeDayFetcher
from src.data.pjm import CapacityFetcher, DayAheadLmpFetcher
from src.data.treatment import (
    TREATMENT_SCHEMA,
    DcLoadEventsLoader,
    PjmLargeLoadForecast,
    build_treatment_panel,
)
from src.utils.config import load_config

FETCHERS = [
    CrosswalkBuilder,
    RetailSalesFetcher,
    HenryHubFetcher,
    DegreeDayFetcher,
    RegionDataFetcher,
    FuelTypeFetcher,
    CapacityFetcher,
    DayAheadLmpFetcher,
    NoaaDegreeDayFetcher,
    ImmAttributionLoader,
    PjmLargeLoadForecast,
]


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.mark.parametrize("factory", FETCHERS, ids=lambda f: f.__name__)
def test_cached_source_validates(cfg, factory) -> None:
    fetcher = factory(cfg)
    try:
        df = fetcher.load()
    except FileNotFoundError as exc:
        pytest.skip(f"{factory.__name__} not fetched: {exc}")
    except SchemaDrift:
        raise
    assert isinstance(df, pd.DataFrame)
    if fetcher.SCHEMA is not None and not df.empty:
        fetcher.SCHEMA.validate(df, lazy=True)


@pytest.mark.parametrize(
    "schema",
    [RETAIL_SCHEMA, HENRY_HUB_SCHEMA, REGION_SCHEMA, FUEL_SCHEMA, DEGREE_DAY_SCHEMA],
    ids=lambda s: s.name,
)
def test_schema_declares_key_and_value_columns(schema) -> None:
    """A schema with no uniqueness constraint cannot protect the panel join."""
    assert schema.unique, f"{schema.name} declares no key columns"
    assert schema.columns, f"{schema.name} declares no columns"


def test_retail_schema_rejects_bad_units(cfg) -> None:
    """A cents/kWh value left unconverted must not pass as $/MWh."""
    good = pd.DataFrame({
        "period": ["2020-01"], "stateid": ["VA"], "sectorid": ["RES"],
        "price_cents_kwh": [11.5], "retail_price_usd_mwh": [115.0],
        "sales_mwh": [1.0], "revenue_musd": [1.0], "customers": [1.0],
    })
    RETAIL_SCHEMA.validate(good, lazy=True)

    bad = good.assign(price_cents_kwh=[9999.0])
    with pytest.raises(Exception):
        RETAIL_SCHEMA.validate(bad, lazy=True)


def test_treatment_panel_schema_holds_when_empty(cfg) -> None:
    """The empty-treatment case must still produce a well-formed panel."""
    events = DcLoadEventsLoader(cfg).load()
    panel = build_treatment_panel(cfg, events)
    TREATMENT_SCHEMA.validate(panel, lazy=True)
    zones = cfg.get("markets.pjm_zones", [])
    assert panel["zone"].nunique() == len(zones)
    # Observed cells are non-negative; unevidenced cells are NaN. The stronger
    # ">= 0 everywhere" this once asserted only held because the builder filled
    # the grid with zeros, which asserted the absence of data centres in every
    # zone it had no evidence for. See tests/test_zero_protocol.py.
    observed = panel["dc_load_gw"].dropna()
    assert (observed >= 0).all()
    assert panel["value_status"].isin(
        ["evidenced_value", "lower_bound", "evidenced_zero", "missing"]
    ).all()
    assert panel.loc[panel["value_status"] == "missing", "dc_load_gw"].isna().all()


def test_treatment_panel_accumulates_and_binarizes(cfg) -> None:
    """Cumulative load is a non-decreasing step function; the cohort is its crossing."""
    threshold = float(cfg.get("treatment.threshold_gw", 1.0))
    zone = cfg.get("estimation.synthetic_control.treated_unit", "DOM")
    events = pd.DataFrame([
        {"zone": zone, "project_name": "A", "event_date": "2019-03", "mw": 600.0,
         "status": "energized", "source_url": "https://example.org/a", "source_note": "test"},
        {"zone": zone, "project_name": "B", "event_date": "2021-07", "mw": 900.0,
         "status": "operational", "source_url": "https://example.org/b", "source_note": "test"},
    ])
    panel = build_treatment_panel(cfg, events)
    TREATMENT_SCHEMA.validate(panel, lazy=True)

    # Monotone over the evidenced span; before the first event the cells are
    # missing, and a leading NaN is not a decrease.
    series = panel[panel.zone == zone].sort_values("month")["dc_load_gw"]
    assert series.dropna().is_monotonic_increasing
    assert series.max() == pytest.approx(1.5)

    treated = panel[(panel.zone == zone) & (panel.treated_post == 1)]
    assert treated["month"].min() == "2021-07"
    assert (treated["dc_load_gw"] >= threshold).all()
    # Untouched zones are MISSING, not zero, and their treatment status is
    # unknown rather than untreated -- nothing was found for them because
    # nothing was looked for.
    others = panel[panel.zone != zone]
    assert others["dc_load_gw"].isna().all()
    assert others["treated_post"].isna().all()


def test_treatment_variants_are_independent(cfg) -> None:
    """Request-dated and energized-dated events must not contaminate each other."""
    zone = cfg.get("markets.pjm_zones", ["DOM"])[0]
    events = pd.DataFrame([
        {"zone": zone, "project_name": "Q", "event_date": "2018-01", "mw": 400.0,
         "status": "queued", "source_url": "https://example.org/q", "source_note": "t"},
        {"zone": zone, "project_name": "Q", "event_date": "2020-01", "mw": 400.0,
         "status": "energized", "source_url": "https://example.org/q", "source_note": "t"},
    ])
    panel = build_treatment_panel(cfg, events)
    row_2018 = panel[(panel.zone == zone) & (panel.month == "2018-06")].iloc[0]
    row_2020 = panel[(panel.zone == zone) & (panel.month == "2020-06")].iloc[0]
    assert row_2018["dc_load_gw_request"] == pytest.approx(0.4)
    # The energized series has no evidence yet in 2018: a queue request is not
    # an energization, so the energized cell is missing rather than zero.
    assert pd.isna(row_2018["dc_load_gw_energized"])
    assert row_2020["dc_load_gw_energized"] == pytest.approx(0.4)


def test_fuel_shares_are_bounded(cfg) -> None:
    fuel = pd.DataFrame([
        {"period": "2020-01", "respondent": "PJM", "fueltype": "NG",
         "generation_mwh": 60.0, "n_hours": 744},
        {"period": "2020-01", "respondent": "PJM", "fueltype": "COL",
         "generation_mwh": 30.0, "n_hours": 744},
        {"period": "2020-01", "respondent": "PJM", "fueltype": "WND",
         "generation_mwh": 10.0, "n_hours": 744},
    ])
    shares = fuel_shares(fuel)
    assert shares["gas_share"].iloc[0] == pytest.approx(0.6)
    assert shares["coal_share"].iloc[0] == pytest.approx(0.3)
    assert shares["renewable_share"].iloc[0] == pytest.approx(0.1)


def test_pjm_large_load_is_forecast_only_and_zone_keyed(cfg) -> None:
    """PJM Table B-9b must stay labelled a forecast; it is not realized load."""
    fetcher = PjmLargeLoadForecast(cfg)
    try:
        df = fetcher.load()
    except FileNotFoundError as exc:
        pytest.skip(f"large-load forecast not built: {exc}")
    zones = set(cfg.get("markets.pjm_zones", []))
    assert set(df["zone"]) <= zones
    assert (df["series_kind"] == "forecast").all()
    assert (df["large_load_gw"] * 1000 - df["large_load_mw"]).abs().max() < 1e-6
    # It must not masquerade as history: nothing before the panel window ends.
    assert df["month"].min() > "2015-01"
    treated = cfg.get("estimation.synthetic_control.treated_unit", "DOM")
    assert df[df.zone == treated]["large_load_gw"].max() > 0, "treated zone has no large load"
