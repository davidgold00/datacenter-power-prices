"""Live API smoke tests. Skipped without credentials, so CI stays runnable.

Run explicitly with:  uv run pytest -m live

These do two things no offline test can: confirm the credential actually works,
and reconcile each route's *live* schema against conf/config.yaml. Schema drift
at the source is the failure mode most likely to corrupt the study silently.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.base import has_key
from src.data.eia import EiaClient, build_params, reconcile_route
from src.data.pjm import DayAheadLmpFetcher
from src.utils.config import load_config

pytestmark = pytest.mark.live

EIA_TABLES = ["retail_sales", "henry_hub", "rto_region", "rto_fuel", "steo_degree_days"]


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def eia(cfg):
    if not has_key(cfg.get("data.eia.api_key_env", "EIA_API_KEY")):
        pytest.skip("EIA_API_KEY not set")
    return EiaClient(cfg)


@pytest.mark.parametrize("table", EIA_TABLES)
def test_eia_route_metadata_matches_config(cfg, eia, table) -> None:
    """The live route must still offer the facets, columns, and frequency we assume."""
    report = reconcile_route(eia, cfg, table)
    assert report.facets or report.data_columns, f"{table} returned no metadata"
    assert not report.missing_facets, f"{table} missing facets: {report.missing_facets}"
    assert not report.missing_data_columns, (
        f"{table} missing data columns: {report.missing_data_columns}"
    )
    assert report.frequency_ok, f"{table} does not offer the configured frequency"


def test_eia_retail_price_one_month(cfg, eia) -> None:
    """A one-month window must return sane residential prices for a known state."""
    spec = cfg.get("data.eia.tables.retail_sales")
    params = build_params(
        frequency="monthly",
        data_cols=["price"],
        facets={"sectorid": ["RES"], "stateid": ["VA"]},
        start="2023-01",
        end="2023-01",
    )
    df = eia.fetch_data(spec["route"], params, 100)
    assert not df.empty
    price = pd.to_numeric(df["price"], errors="coerce").dropna()
    assert len(price) >= 1
    # Residential cents/kWh: single digits to low tens, everywhere in the US.
    assert price.between(3, 60).all(), f"implausible cents/kWh: {price.tolist()}"


def test_eia_pagination_reports_total(cfg, eia) -> None:
    spec = cfg.get("data.eia.tables.retail_sales")
    params = build_params(
        frequency="monthly", data_cols=["price"],
        facets={"sectorid": ["RES"], "stateid": ["VA", "MD"]},
        start="2023-01", end="2023-06",
    )
    df = eia.fetch_data(spec["route"], params, 5000)
    assert len(df) == 12, f"expected 2 states x 6 months, got {len(df)}"


def test_pjm_feed_fields_match_config(cfg) -> None:
    """Reconcile the DM2 feed's live field names against the configured field list."""
    fetcher = DayAheadLmpFetcher(cfg)
    if not fetcher.key_available:
        pytest.skip("PJM_API_KEY not set")
    meta = fetcher.describe()
    live = set(meta["fields"])
    assert live, "DM2 returned no rows to introspect"
    configured = set(fetcher.spec.get("fields", []))
    missing = configured - live
    assert not missing, f"configured DM2 fields absent from the live feed: {sorted(missing)}"


def test_noaa_token_works(cfg) -> None:
    from src.data.noaa import NoaaDegreeDayFetcher

    fetcher = NoaaDegreeDayFetcher(cfg)
    if not fetcher.key_available:
        pytest.skip("NOAA_TOKEN not set")
    session = fetcher._session()
    payload = session.get_json(
        f"{str(fetcher.spec['base_url']).rstrip('/')}/data",
        params={
            "datasetid": "GSOM", "datatypeid": ["HTDD", "CLDD"], "locationid": "FIPS:51",
            "startdate": "2023-01-01", "enddate": "2023-01-31", "limit": 10, "units": "standard",
        },
    )
    assert payload.get("results"), "NOAA returned no results for a known-good window"
