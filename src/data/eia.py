"""EIA Open Data API v2 ingestion.

Four tables plus degree days, smallest first:

* ``retail_sales``  -- residential retail price, the HEADLINE OUTCOME.
* ``henry_hub``     -- natural gas spot price, the dominant confounder.
* ``rto_region``    -- EIA-930 hourly demand by balancing authority.
* ``rto_fuel``      -- EIA-930 hourly generation by fuel type.
* ``steo_degree_days`` -- population-weighted HDD/CDD by census division.

Every route on the v2 API is self-describing. Before any bulk pull we GET the
route root, print the live facets, data columns, frequencies, and period range,
and reconcile them against ``conf/config.yaml``. Drift is reported, not
silently absorbed -- see ``reconcile_route`` and ``python -m src.data.eia
--describe``.

The hourly EIA-930 tables are large, so they are fetched one respondent-year at
a time and cached per chunk. An interrupted pull resumes where it stopped.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import pandas as pd
import pandera.pandas as pa

from src.data.base import (
    ApiSession,
    SchemaDrift,
    BaseFetcher,
    MissingCredential,
    dedupe_key_check,
    is_cached,
    month_bounds,
    paginate_offset,
    read_raw,
    require_key,
    write_raw,
    year_chunks,
)
from src.data.crosswalk import load_crosswalk
from src.utils.config import Config, base_parser, load_config
from src.utils.logging import banner

CENTS_PER_KWH_TO_USD_PER_MWH = 10.0


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


@dataclass
class EiaClient:
    """Thin wrapper over the v2 API: metadata, facet values, paginated data."""

    cfg: Config
    session: ApiSession = field(init=False)
    base_url: str = field(init=False)
    api_key: str = field(init=False)

    def __post_init__(self) -> None:
        spec = self.cfg.get("data.eia", {})
        self.base_url = str(spec["base_url"]).rstrip("/")
        self.api_key = require_key(spec["api_key_env"], spec.get("signup_url", ""))
        self.session = ApiSession.from_config(
            self.cfg, "eia", min_interval_s=float(spec.get("min_interval_s", 0.2))
        )

    def _url(self, route: str, suffix: str = "") -> str:
        return f"{self.base_url}/{route.strip('/')}/{suffix.strip('/')}".rstrip("/")

    def describe(self, route: str) -> dict[str, Any]:
        """GET the route root -- the self-describing metadata document."""
        payload = self.session.get_json(self._url(route), params={"api_key": self.api_key})
        return {**payload.get("response", {}), "apiVersion": payload.get("apiVersion")}

    def facet_values(self, route: str, facet: str) -> list[dict[str, Any]]:
        payload = self.session.get_json(
            self._url(route, f"facet/{facet}"), params={"api_key": self.api_key}
        )
        return payload.get("response", {}).get("facets", [])

    def fetch_data(self, route: str, params: dict[str, Any], page_size: int) -> pd.DataFrame:
        """Paginate `route/data` until the API's reported total is reached."""

        def page_fn(offset: int, length: int) -> tuple[list[dict[str, Any]], int | None]:
            payload = self.session.get_json(
                self._url(route, "data"),
                params={**params, "api_key": self.api_key, "offset": offset, "length": length},
            )
            resp = payload.get("response", {})
            total = resp.get("total")
            return resp.get("data", []), int(total) if total is not None else None

        frames = [pd.DataFrame(rows) for rows in paginate_offset(page_fn, page_size)]
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def build_params(
    *,
    frequency: str | None = None,
    data_cols: Iterable[str] = (),
    facets: dict[str, Iterable[str]] | None = None,
    start: str | None = None,
    end: str | None = None,
    sort_column: str = "period",
    sort_direction: str = "asc",
) -> dict[str, Any]:
    """Assemble v2 query parameters in the bracketed form the API expects."""
    params: dict[str, Any] = {}
    if frequency:
        params["frequency"] = frequency
    for i, col in enumerate(data_cols):
        params[f"data[{i}]"] = col
    for facet, values in (facets or {}).items():
        vals = [v for v in values]
        if vals:
            params[f"facets[{facet}][]"] = vals
    if start:
        params["start"] = start
    if end:
        params["end"] = end
    params["sort[0][column]"] = sort_column
    params["sort[0][direction]"] = sort_direction
    return params


# ---------------------------------------------------------------------------
# Live metadata reconciliation
# ---------------------------------------------------------------------------


@dataclass
class RouteReport:
    """What the live route actually offers, versus what config assumes."""

    table: str
    route: str
    api_version: str | None
    frequencies: list[str]
    facets: list[str]
    data_columns: list[str]
    start_period: str | None
    end_period: str | None
    missing_facets: list[str]
    missing_data_columns: list[str]
    frequency_ok: bool
    window_ok: bool

    @property
    def has_drift(self) -> bool:
        return bool(
            self.missing_facets
            or self.missing_data_columns
            or not self.frequency_ok
            or not self.window_ok
        )

    def render(self) -> str:
        lines = [
            f"### {self.table}  ({self.route})",
            f"  apiVersion    : {self.api_version}",
            f"  frequencies   : {', '.join(self.frequencies) or '-'}",
            f"  facets        : {', '.join(self.facets) or '-'}",
            f"  data columns  : {', '.join(self.data_columns) or '-'}",
            f"  period range  : {self.start_period} .. {self.end_period}",
        ]
        if self.has_drift:
            lines.append("  DRIFT:")
            if self.missing_facets:
                lines.append(f"    - config facets absent upstream: {self.missing_facets}")
            if self.missing_data_columns:
                lines.append(f"    - config data columns absent upstream: {self.missing_data_columns}")
            if not self.frequency_ok:
                lines.append("    - configured frequency not offered by the route")
            if not self.window_ok:
                lines.append("    - route period range does not cover the configured study window")
        else:
            lines.append("  reconciled: OK")
        return "\n".join(lines)


def reconcile_route(client: EiaClient, cfg: Config, table: str) -> RouteReport:
    """Compare a route's live metadata against what config assumes."""
    spec = cfg.get(f"data.eia.tables.{table}")
    if spec is None:
        raise KeyError(f"data.eia.tables.{table} is not configured")
    meta = client.describe(spec["route"])

    frequencies = [f.get("id", "") for f in meta.get("frequency", []) if isinstance(f, dict)]
    if not frequencies:
        frequencies = [str(f) for f in meta.get("frequency", [])]
    facets = [f.get("id", "") for f in meta.get("facets", [])]
    data_cols = list((meta.get("data") or {}).keys())

    want_freq = spec.get("frequency")
    want_data = list(spec.get("data", []))
    want_facets = list((spec.get("facets") or {}).keys())
    for extra_key in ("facet_from_states", "facet_from_bas"):
        if spec.get(extra_key):
            want_facets.append(spec[extra_key])

    start, end = month_bounds(cfg)
    route_start = meta.get("startPeriod")
    route_end = meta.get("endPeriod")
    window_ok = True
    if route_start:
        window_ok &= str(route_start)[:7] <= start
    if route_end:
        window_ok &= str(route_end)[:7] >= start  # data must at least reach the window

    return RouteReport(
        table=table,
        route=spec["route"],
        api_version=meta.get("apiVersion"),
        frequencies=frequencies,
        facets=facets,
        data_columns=data_cols,
        start_period=route_start,
        end_period=route_end,
        missing_facets=[f for f in want_facets if facets and f not in facets],
        missing_data_columns=[c for c in want_data if data_cols and c not in data_cols],
        frequency_ok=(not frequencies or not want_freq or want_freq in frequencies),
        window_ok=window_ok,
    )


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

RETAIL_SCHEMA = pa.DataFrameSchema(
    {
        "period": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "stateid": pa.Column(str, pa.Check.str_length(2, 2), nullable=False),
        "sectorid": pa.Column(str, nullable=False),
        "price_cents_kwh": pa.Column(float, pa.Check.in_range(0, 200), nullable=True),
        "retail_price_usd_mwh": pa.Column(float, pa.Check.in_range(0, 2000), nullable=True),
        "sales_mwh": pa.Column(float, pa.Check.ge(0), nullable=True),
        "revenue_musd": pa.Column(float, pa.Check.ge(0), nullable=True),
        "customers": pa.Column(float, pa.Check.ge(0), nullable=True),
    },
    strict=False,
    unique=["period", "stateid", "sectorid"],
    name="eia_retail_sales",
)

HENRY_HUB_SCHEMA = pa.DataFrameSchema(
    {
        "period": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "henry_hub_usd_mmbtu": pa.Column(float, pa.Check.in_range(0, 100), nullable=False),
        "n_daily_obs": pa.Column(int, pa.Check.gt(0), nullable=False),
    },
    strict=False,
    unique=["period"],
    name="eia_henry_hub",
)

REGION_SCHEMA = pa.DataFrameSchema(
    {
        "period": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "respondent": pa.Column(str, nullable=False),
        "type": pa.Column(str, nullable=False),
        "value_mwh": pa.Column(float, nullable=True),
        "n_hours": pa.Column(int, pa.Check.gt(0), nullable=False),
    },
    strict=False,
    unique=["period", "respondent", "type"],
    name="eia_rto_region",
)

FUEL_SCHEMA = pa.DataFrameSchema(
    {
        "period": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "respondent": pa.Column(str, nullable=False),
        "fueltype": pa.Column(str, nullable=False),
        "generation_mwh": pa.Column(float, nullable=True),
        "n_hours": pa.Column(int, pa.Check.gt(0), nullable=False),
    },
    strict=False,
    unique=["period", "respondent", "fueltype"],
    name="eia_rto_fuel",
)

INSTALLED_CAPACITY_SCHEMA = pa.DataFrameSchema(
    {
        "period": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "stateid": pa.Column(str, pa.Check.str_length(2, 2), nullable=False),
        "plantid": pa.Column(str, nullable=False),
        "generatorid": pa.Column(str, nullable=False),
        "county": pa.Column(str, nullable=True),
        "energy_source_code": pa.Column(str, nullable=False),
        "fuel_group": pa.Column(
            str,
            pa.Check.isin(["gas", "coal", "nuclear", "renewable", "other"]),
            nullable=False,
        ),
        "status": pa.Column(str, nullable=False),
        "nameplate_capacity_mw": pa.Column(float, pa.Check.ge(0), nullable=True),
    },
    strict=False,
    unique=["period", "stateid", "plantid", "generatorid"],
    name="eia_installed_capacity",
)

DEGREE_DAY_SCHEMA = pa.DataFrameSchema(
    {
        "period": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "series_id": pa.Column(str, nullable=False),
        "region": pa.Column(str, nullable=False),
        "census_division": pa.Column("Int64", pa.Check.in_range(1, 9), nullable=False),
        "measure": pa.Column(str, pa.Check.isin(["heating", "cooling"]), nullable=False),
        "degree_days": pa.Column(float, pa.Check.in_range(0, 3000), nullable=True),
    },
    strict=False,
    unique=["period", "series_id"],
    name="eia_steo_degree_days",
)


# ---------------------------------------------------------------------------
# Fetchers
# ---------------------------------------------------------------------------


class EiaFetcher(BaseFetcher):
    """Common plumbing: config lookup, client construction, chunk caching."""

    SOURCE_NAME = "eia"
    TABLE_KEY = ""

    def __init__(self, cfg: Config) -> None:
        super().__init__(cfg)
        self.spec = cfg.get(f"data.eia.tables.{self.TABLE_KEY}", {})
        self.page_size = int(cfg.get("data.eia.max_rows_per_call", 5000))
        self._client: EiaClient | None = None

    @property
    def client(self) -> EiaClient:
        if self._client is None:
            self._client = EiaClient(self.cfg)
        return self._client

    def _chunk(self, name: str) -> Path:
        return self.raw_dir / f"{self.TABLE_KEY}__{name}.parquet"

    def _concat_chunks(self) -> pd.DataFrame:
        paths = sorted(
            p for p in self.raw_dir.glob(f"{self.TABLE_KEY}__*.parquet")
            if is_cached(p, self.manifest_suffix)
        )
        if not paths:
            raise FileNotFoundError(
                f"no cached chunks for eia/{self.TABLE_KEY}. "
                f"Run: python -m src.data.eia --table {self.TABLE_KEY}"
            )
        return pd.concat([read_raw(p) for p in paths], ignore_index=True)

    @property
    def key_available(self) -> bool:
        from src.data.base import has_key

        return has_key(self.cfg.get("data.eia.api_key_env", "EIA_API_KEY"))

    def coverage(self):
        """Distinguish "no key" from "key present but not yet pulled"."""
        from src.data.base import CoverageRow

        def blank(flags: str, notes: str) -> CoverageRow:
            return CoverageRow(
                source=self.SOURCE_NAME, table=self.TABLE_NAME, rows=0, date_min="", date_max="",
                n_units=0, unit_kind=self.UNIT_KIND, pct_missing_key=100.0,
                key_column=self.VALUE_COLUMN, fetch_timestamp="", flags=flags, notes=notes,
            )

        if not self.key_available:
            env = self.cfg.get("data.eia.api_key_env", "EIA_API_KEY")
            return blank(
                "PENDING KEY",
                f"{env} not set; register at {self.cfg.get('data.eia.signup_url')}. "
                f"No values fetched or synthesized.",
            )
        try:
            return super().coverage()
        except FileNotFoundError:
            return blank(
                "NOT FETCHED",
                f"key present but no cached chunks; run "
                f"python -m src.data.eia --table {self.TABLE_KEY}",
            )

    def _states(self) -> list[str]:
        return list(self.cfg.get("data.states", []))

    def _respondents(self) -> list[str]:
        """PJM plus the donor balancing authorities, from the crosswalk."""
        xw = load_crosswalk(self.cfg)
        return sorted(set(xw["eia_ba_code"]))


class RetailSalesFetcher(EiaFetcher):
    """EIA-861M retail sales -- the headline outcome, price in cents/kWh."""

    TABLE_KEY = "retail_sales"
    TABLE_NAME = "retail_sales"
    SCHEMA = RETAIL_SCHEMA
    KEY_COLUMNS = ("period", "stateid", "sectorid")
    VALUE_COLUMN = "retail_price_usd_mwh"
    UNIT_COLUMN = "stateid"
    UNIT_KIND = "state"

    def fetch(self, refresh: bool = False) -> list[Path]:
        start, end = month_bounds(self.cfg)
        path = self._chunk(f"{start}_{end}")
        if is_cached(path, self.manifest_suffix) and not refresh:
            self.log_fetch(params={"window": f"{start}..{end}"}, rows=0, duration_s=0.0,
                           cache_hit=True, chunk=path.stem)
            return [path]

        params = build_params(
            frequency=self.spec.get("frequency", "monthly"),
            data_cols=self.spec.get("data", ["price"]),
            facets={
                "sectorid": self.spec.get("facets", {}).get("sectorid", ["RES"]),
                self.spec.get("facet_from_states", "stateid"): self._states(),
            },
            start=start,
            end=end,
        )
        t0 = time.monotonic()
        df = self.client.fetch_data(self.spec["route"], params, self.page_size)
        write_raw(df, path, source=self.SOURCE_NAME, table=self.TABLE_KEY,
                  endpoint=self.client._url(self.spec["route"], "data"), params=params,
                  manifest_suffix=self.manifest_suffix,
                  notes="price is cents/kWh; converted to $/MWh on load")
        self.log_fetch(params={"window": f"{start}..{end}", "n_states": len(self._states())},
                       rows=len(df), duration_s=time.monotonic() - t0, cache_hit=False,
                       chunk=path.stem)
        return [path]

    def _read_cached(self) -> pd.DataFrame:
        raw = self._concat_chunks()
        df = pd.DataFrame({
            "period": raw["period"].astype(str),
            "stateid": raw["stateid"].astype(str),
            "sectorid": raw["sectorid"].astype(str),
            # astype(float) is deliberate: a fully-populated integer column would
            # otherwise land as int64 and trip the declared float schema.
            "price_cents_kwh": pd.to_numeric(raw.get("price"), errors="coerce").astype(float),
            "sales_mwh": pd.to_numeric(raw.get("sales"), errors="coerce").astype(float),
            "revenue_musd": pd.to_numeric(raw.get("revenue"), errors="coerce").astype(float),
            "customers": pd.to_numeric(raw.get("customers"), errors="coerce").astype(float),
        })
        df["retail_price_usd_mwh"] = df["price_cents_kwh"] * CENTS_PER_KWH_TO_USD_PER_MWH
        df = df.drop_duplicates(["period", "stateid", "sectorid"]).sort_values(
            ["stateid", "sectorid", "period"]
        ).reset_index(drop=True)
        dedupe_key_check(df, self.KEY_COLUMNS, "eia/retail_sales")
        return df


class HenryHubFetcher(EiaFetcher):
    """Henry Hub spot price: daily series aggregated to a monthly mean."""

    TABLE_KEY = "henry_hub"
    TABLE_NAME = "henry_hub"
    SCHEMA = HENRY_HUB_SCHEMA
    KEY_COLUMNS = ("period",)
    VALUE_COLUMN = "henry_hub_usd_mmbtu"
    UNIT_COLUMN = ""
    UNIT_KIND = "national"

    def fetch(self, refresh: bool = False) -> list[Path]:
        start, end = month_bounds(self.cfg)
        path = self._chunk(f"{start}_{end}")
        if is_cached(path, self.manifest_suffix) and not refresh:
            self.log_fetch(params={"window": f"{start}..{end}"}, rows=0, duration_s=0.0,
                           cache_hit=True, chunk=path.stem)
            return [path]

        series = self.spec.get("facets", {}).get("series", [])
        params = build_params(
            frequency=self.spec.get("frequency", "daily"),
            data_cols=self.spec.get("data", ["value"]),
            facets={"series": series} if series else {},
            start=f"{start}-01",
            end=f"{end}-28",
        )
        t0 = time.monotonic()
        df = self.client.fetch_data(self.spec["route"], params, self.page_size)
        write_raw(df, path, source=self.SOURCE_NAME, table=self.TABLE_KEY,
                  endpoint=self.client._url(self.spec["route"], "data"), params=params,
                  manifest_suffix=self.manifest_suffix,
                  notes="daily $/MMBtu; aggregated to monthly mean on load")
        self.log_fetch(params={"series": series}, rows=len(df),
                       duration_s=time.monotonic() - t0, cache_hit=False, chunk=path.stem)
        return [path]

    def _read_cached(self) -> pd.DataFrame:
        raw = self._concat_chunks()
        d = pd.DataFrame({
            "day": pd.to_datetime(raw["period"], errors="coerce"),
            "value": pd.to_numeric(raw.get("value"), errors="coerce"),
        }).dropna(subset=["day"])
        d["period"] = d["day"].dt.to_period("M").astype(str)
        out = d.groupby("period", as_index=False).agg(
            henry_hub_usd_mmbtu=("value", "mean"), n_daily_obs=("value", "size")
        )
        out["n_daily_obs"] = out["n_daily_obs"].astype(int)
        dedupe_key_check(out, self.KEY_COLUMNS, "eia/henry_hub")
        return out


class HourlyChunkedFetcher(EiaFetcher):
    """EIA-930 hourly tables: one cached chunk per respondent-year, resumable.

    Raw hourly stays on disk for the later hourly-panel analysis; `load()`
    returns the monthly aggregate.
    """

    FACET_NAME = ""
    AGG_COLUMN = ""

    def _facet_values(self) -> list[str]:
        return list(self.spec.get("facets", {}).get(self.FACET_NAME, []))

    def fetch(self, refresh: bool = False) -> list[Path]:
        start, end = month_bounds(self.cfg)
        # EIA-930 does not reach back to the panel start. Clamp rather than
        # firing ~100 requests that can only return nothing; the shortfall is
        # reported as a coverage gap, not silently absorbed.
        floor = self.spec.get("available_from")
        if floor and str(floor) > start:
            self.log.warning(
                "%s starts %s, after the panel start %s -- skipping %s..%s (no upstream data)",
                self.TABLE_KEY, floor, start, start, floor,
            )
            start = str(floor)
        respondents = self._respondents()
        chunks = year_chunks(start, end)
        paths: list[Path] = []
        route = self.spec["route"]

        for respondent in respondents:
            for year, lo, hi in chunks:
                path = self._chunk(f"{respondent}__{year}")
                paths.append(path)
                if is_cached(path, self.manifest_suffix) and not refresh:
                    self.log_fetch(params={"respondent": respondent, "year": year}, rows=0,
                                   duration_s=0.0, cache_hit=True, chunk=path.stem)
                    continue
                params = build_params(
                    frequency=self.spec.get("frequency", "hourly"),
                    data_cols=self.spec.get("data", ["value"]),
                    facets={
                        self.spec.get("facet_from_bas", "respondent"): [respondent],
                        self.FACET_NAME: self._facet_values(),
                    },
                    start=f"{lo}-01T00",
                    end=f"{hi}-28T23",
                )
                t0 = time.monotonic()
                df = self.client.fetch_data(route, params, self.page_size)
                write_raw(df, path, source=self.SOURCE_NAME, table=self.TABLE_KEY,
                          endpoint=self.client._url(route, "data"), params=params,
                          manifest_suffix=self.manifest_suffix,
                          notes="raw hourly retained; monthly aggregate produced on load")
                self.log_fetch(params={"respondent": respondent, "year": year}, rows=len(df),
                               duration_s=time.monotonic() - t0, cache_hit=False, chunk=path.stem)
        return paths


class RegionDataFetcher(HourlyChunkedFetcher):
    """EIA-930 demand / net generation / interchange by balancing authority."""

    TABLE_KEY = "rto_region"
    TABLE_NAME = "rto_region"
    SCHEMA = REGION_SCHEMA
    KEY_COLUMNS = ("period", "respondent", "type")
    VALUE_COLUMN = "value_mwh"
    UNIT_COLUMN = "respondent"
    UNIT_KIND = "balancing authority"
    FACET_NAME = "type"

    def _read_cached(self) -> pd.DataFrame:
        raw = self._concat_chunks()
        d = pd.DataFrame({
            "hour": pd.to_datetime(raw["period"], format="mixed", errors="coerce"),
            "respondent": raw["respondent"].astype(str),
            "type": raw.get("type", raw.get("type-name")).astype(str),
            "value": pd.to_numeric(raw.get("value"), errors="coerce"),
        }).dropna(subset=["hour"])
        d["period"] = d["hour"].dt.to_period("M").astype(str)
        out = d.groupby(["period", "respondent", "type"], as_index=False).agg(
            value_mwh=("value", "sum"),
            # Monthly peak of the hourly series. Phase 3 needs it for the
            # installed reserve margin; summing alone would lose it.
            peak_mw=("value", "max"),
            n_hours=("value", "size"),
        )
        out["n_hours"] = out["n_hours"].astype(int)
        dedupe_key_check(out, self.KEY_COLUMNS, "eia/rto_region")
        return out


class FuelTypeFetcher(HourlyChunkedFetcher):
    """EIA-930 hourly generation by fuel type -> monthly fuel shares."""

    TABLE_KEY = "rto_fuel"
    TABLE_NAME = "rto_fuel"
    SCHEMA = FUEL_SCHEMA
    KEY_COLUMNS = ("period", "respondent", "fueltype")
    VALUE_COLUMN = "generation_mwh"
    UNIT_COLUMN = "respondent"
    UNIT_KIND = "balancing authority"
    FACET_NAME = "fueltype"

    def _read_cached(self) -> pd.DataFrame:
        raw = self._concat_chunks()
        d = pd.DataFrame({
            "hour": pd.to_datetime(raw["period"], format="mixed", errors="coerce"),
            "respondent": raw["respondent"].astype(str),
            "fueltype": raw["fueltype"].astype(str),
            "value": pd.to_numeric(raw.get("value"), errors="coerce"),
        }).dropna(subset=["hour"])
        d["period"] = d["hour"].dt.to_period("M").astype(str)
        out = d.groupby(["period", "respondent", "fueltype"], as_index=False).agg(
            generation_mwh=("value", "sum"), n_hours=("value", "size")
        )
        out["n_hours"] = out["n_hours"].astype(int)
        dedupe_key_check(out, self.KEY_COLUMNS, "eia/rto_fuel")
        return out


def fuel_shares(fuel: pd.DataFrame) -> pd.DataFrame:
    """Monthly generation shares per respondent, as used by the confounder block."""
    renewable = ("SUN", "WAT", "WND")  # fixed order: set iteration reorders floating-point sums
    tot = fuel.groupby(["period", "respondent"])["generation_mwh"].transform("sum")
    d = fuel.assign(share=fuel["generation_mwh"] / tot.replace(0, pd.NA))
    wide = d.pivot_table(index=["period", "respondent"], columns="fueltype",
                         values="share", aggfunc="sum").reset_index()
    out = pd.DataFrame({"period": wide["period"], "respondent": wide["respondent"]})
    out["gas_share"] = wide.get("NG", 0.0)
    out["coal_share"] = wide.get("COL", 0.0)
    out["nuclear_share"] = wide.get("NUC", 0.0)
    out["renewable_share"] = sum(
        wide[c] for c in renewable if c in wide.columns
    ) if any(c in wide.columns for c in renewable) else 0.0
    return out


class DegreeDayFetcher(EiaFetcher):
    """STEO monthly population-weighted heating/cooling degree days by region.

    Series ids are discovered from live metadata rather than assumed; the
    configured prefixes only narrow the search.
    """

    TABLE_KEY = "steo_degree_days"
    TABLE_NAME = "steo_degree_days"
    SCHEMA = DEGREE_DAY_SCHEMA
    KEY_COLUMNS = ("period", "series_id")
    VALUE_COLUMN = "degree_days"
    UNIT_COLUMN = "region"
    UNIT_KIND = "census division"

    def discover_series(self) -> list[str]:
        """Build the expected degree-day series ids and verify each one exists live.

        Constructing `ZW{HD,CD}_<division>` and intersecting with the live facet
        list is safer than prefix matching: prefix matching would also sweep in
        the `_10YR` prior-average and `_PCT` series, which are reference
        averages rather than observed degree days.
        """
        prefixes = list(self.spec.get("series_prefixes", []))
        divisions = dict(self.spec.get("division_codes", {}))
        expected = [f"{p}_{code}" for p in prefixes for code in divisions]

        live = {str(v.get("id")) for v in self.client.facet_values(self.spec["route"], "seriesId")}
        found = sorted(s for s in expected if s in live)
        missing = sorted(set(expected) - live)
        if missing:
            self.log.warning("STEO degree-day series absent from live metadata: %s", missing)
        self.log.info("using %d of %d expected STEO degree-day series", len(found), len(expected))
        return found

    def fetch(self, refresh: bool = False) -> list[Path]:
        start, end = month_bounds(self.cfg)
        path = self._chunk(f"{start}_{end}")
        if is_cached(path, self.manifest_suffix) and not refresh:
            self.log_fetch(params={"window": f"{start}..{end}"}, rows=0, duration_s=0.0,
                           cache_hit=True, chunk=path.stem)
            return [path]

        series = self.discover_series()
        if not series:
            raise RuntimeError(
                "No STEO degree-day series matched the configured prefixes. "
                "Inspect `python -m src.data.eia --describe` and update "
                "data.eia.tables.steo_degree_days.series_prefixes, or fall back to NOAA."
            )
        params = build_params(
            frequency=self.spec.get("frequency", "monthly"),
            data_cols=self.spec.get("data", ["value"]),
            facets={"seriesId": series},
            start=start,
            end=end,
        )
        t0 = time.monotonic()
        df = self.client.fetch_data(self.spec["route"], params, self.page_size)
        write_raw(df, path, source=self.SOURCE_NAME, table=self.TABLE_KEY,
                  endpoint=self.client._url(self.spec["route"], "data"), params=params,
                  manifest_suffix=self.manifest_suffix,
                  notes=f"{len(series)} STEO degree-day series discovered from live metadata")
        self.log_fetch(params={"n_series": len(series)}, rows=len(df),
                       duration_s=time.monotonic() - t0, cache_hit=False, chunk=path.stem)
        return [path]

    def _read_cached(self) -> pd.DataFrame:
        raw = self._concat_chunks()
        sid = raw["seriesId"].astype(str)
        divisions = dict(self.spec.get("division_codes", {}))
        region = sid.str.replace(r"^(ZWHD|ZWCD)_", "", regex=True)
        out = pd.DataFrame({
            "period": raw["period"].astype(str),
            "series_id": sid,
            "region": region,
            # census_division is the join key back to the crosswalk.
            "census_division": region.map(divisions).astype("Int64"),
            "measure": sid.str.upper().str.startswith("ZWHD").map(
                {True: "heating", False: "cooling"}
            ),
            "degree_days": pd.to_numeric(raw.get("value"), errors="coerce").astype(float),
        })
        unmapped = out.loc[out["census_division"].isna(), "region"].unique()
        if len(unmapped):
            raise SchemaDrift(f"STEO degree-day regions with no census division: {list(unmapped)}")
        dedupe_key_check(out, self.KEY_COLUMNS, "eia/steo_degree_days")
        return out


class InstalledCapacityFetcher(EiaFetcher):
    """EIA-860M operable generator inventory -- INSTALLED nameplate capacity.

    Not to be confused with `rto_fuel`, which is realized generation. Realized
    dispatch responds to load and load contains the treatment, so realized
    shares are mediators; installed capacity is slow-moving and largely
    pre-determined, so it is admissible in `X` at a lag (docs/dag.md §3.3).

    One cached chunk per quarterly snapshot. Quarterly rather than monthly
    because the fleet moves slowly and the confounder is lagged 12 months
    anyway; snapshots are forward-filled to months downstream. Historical
    snapshots are required rather than reconstructing the fleet from the latest
    vintage's operating dates, because generators that retired mid-sample --
    exactly the coal retirements that drive zonal price levels -- have already
    dropped out of the current inventory.
    """

    TABLE_KEY = "installed_capacity"
    TABLE_NAME = "installed_capacity"
    SCHEMA = INSTALLED_CAPACITY_SCHEMA
    KEY_COLUMNS = ("period", "stateid", "plantid", "generatorid")
    VALUE_COLUMN = "nameplate_capacity_mw"
    UNIT_COLUMN = "stateid"
    UNIT_KIND = "state"

    def snapshots(self) -> list[str]:
        """The YYYY-MM snapshot months to pull.

        `snapshot_start` deliberately precedes the panel window so the lagged
        share is defined in the panel's first year rather than silently costing
        it from the estimation sample.
        """
        start, end = month_bounds(self.cfg)
        start = str(self.spec.get("snapshot_start", start))
        months = {int(m) for m in self.spec.get("snapshot_months", [1, 4, 7, 10])}
        periods = pd.period_range(start, end, freq="M")
        out = [str(p) for p in periods if p.month in months]
        # Always include the final month so the panel's last quarter is not
        # extrapolated further than necessary.
        if str(periods[-1]) not in out:
            out.append(str(periods[-1]))
        return out

    def fetch(self, refresh: bool = False) -> list[Path]:
        route = self.spec["route"]
        paths: list[Path] = []
        for month in self.snapshots():
            path = self._chunk(month)
            paths.append(path)
            if is_cached(path, self.manifest_suffix) and not refresh:
                self.log_fetch(params={"snapshot": month}, rows=0, duration_s=0.0,
                               cache_hit=True, chunk=path.stem)
                continue
            params = build_params(
                frequency=self.spec.get("frequency", "monthly"),
                data_cols=self.spec.get("data", ["nameplate-capacity-mw"]),
                facets={self.spec.get("facet_from_states", "stateid"): self._states()},
                start=month,
                end=month,
            )
            t0 = time.monotonic()
            df = self.client.fetch_data(route, params, self.page_size)
            write_raw(df, path, source=self.SOURCE_NAME, table=self.TABLE_KEY,
                      endpoint=self.client._url(route, "data"), params=params,
                      manifest_suffix=self.manifest_suffix,
                      notes="generator-level operable inventory snapshot; "
                            "status filtering and fuel grouping happen on load")
            self.log_fetch(params={"snapshot": month, "n_states": len(self._states())},
                           rows=len(df), duration_s=time.monotonic() - t0, cache_hit=False,
                           chunk=path.stem)
        return paths

    def _read_cached(self) -> pd.DataFrame:
        raw = self._concat_chunks()
        groups = {
            code: group
            for group, codes in (self.spec.get("fuel_groups", {}) or {}).items()
            for code in codes
        }
        out = pd.DataFrame({
            "period": raw["period"].astype(str),
            "stateid": raw["stateid"].astype(str),
            "plantid": raw["plantid"].astype(str),
            "generatorid": raw["generatorid"].astype(str),
            "county": raw.get("county", pd.Series(dtype=str)).astype(str),
            "balancing_authority_code": raw.get(
                "balancing_authority_code", pd.Series(dtype=str)
            ).astype(str),
            "energy_source_code": raw["energy_source_code"].astype(str),
            "status": raw["status"].astype(str),
            "nameplate_capacity_mw": pd.to_numeric(
                raw.get("nameplate-capacity-mw"), errors="coerce"
            ).astype(float),
        })
        # Anything outside the configured groups (oil, storage, waste heat,
        # purchased power) is the `other` reference category, not dropped:
        # dropping it would inflate every modelled share.
        out["fuel_group"] = out["energy_source_code"].map(groups).fillna("other")

        operable = {s.upper() for s in self.spec.get("operable_statuses", ["OP"])}
        before = len(out)
        out = out[out["status"].str.upper().isin(operable)].copy()
        self.log.info(
            "installed_capacity: kept %d of %d generator-rows with status in %s",
            len(out), before, sorted(operable),
        )
        dedupe_key_check(out, self.KEY_COLUMNS, "eia/installed_capacity")
        return out.reset_index(drop=True)


FETCHERS: dict[str, type[EiaFetcher]] = {
    "retail_sales": RetailSalesFetcher,
    "henry_hub": HenryHubFetcher,
    "rto_region": RegionDataFetcher,
    "rto_fuel": FuelTypeFetcher,
    "steo_degree_days": DegreeDayFetcher,
    "installed_capacity": InstalledCapacityFetcher,
}

# Smallest first; the hourly EIA-930 tables are the expensive ones.
DEFAULT_ORDER = ["retail_sales", "henry_hub", "steo_degree_days", "installed_capacity",
                 "rto_region", "rto_fuel"]


def main() -> None:
    """CLI entry point: eIA Open Data API v2 ingestion."""
    ap = base_parser("Ingest EIA Open Data API v2 tables.")
    ap.add_argument("--table", action="append", choices=list(FETCHERS),
                    help="table(s) to fetch; repeatable. Default: all, smallest first.")
    ap.add_argument("--describe", action="store_true",
                    help="print live route metadata and reconcile against config; fetch nothing")
    ap.add_argument("--refresh", action="store_true", help="ignore the cache and re-pull")
    args = ap.parse_args()
    cfg = load_config(args.config)

    tables = args.table or DEFAULT_ORDER
    log = RetailSalesFetcher(cfg).log

    try:
        client = EiaClient(cfg)
    except MissingCredential as exc:
        log.error("EIA source PENDING: %s", exc)
        raise SystemExit(2) from exc

    if args.describe:
        banner(log, "PHASE 2.2 -- EIA live metadata reconciliation")
        drifted: list[str] = []
        for table in tables:
            report = reconcile_route(client, cfg, table)
            print(report.render())
            if report.has_drift:
                drifted.append(table)
        if drifted:
            log.warning("routes with drift vs config: %s", drifted)
        return

    for table in tables:
        banner(log, f"PHASE 2.2 -- EIA {table}")
        fetcher = FETCHERS[table](cfg)
        fetcher.fetch(refresh=args.refresh)
        df = fetcher.load()
        cov = fetcher.coverage_from(df)
        log.info("coverage | %s", cov.as_dict())


if __name__ == "__main__":
    main()
