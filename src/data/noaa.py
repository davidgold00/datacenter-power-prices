"""NOAA Climate Data Online -- FALLBACK weather only.

EIA's STEO publishes population-weighted heating and cooling degree days by
census division, which is the preferred weather source (§3.1) because it is
already population weighted and joins to the crosswalk without extra assumptions.
This module exists for the case where EIA degree days turn out to be too coarse:
NOAA GSOM gives state-level HTDD/CLDD, which we then population-weight to zones
using the crosswalk.

NOAA enforces a hard rate limit (5 requests/second, 10,000 per day), so the
session is throttled well inside it and the daily request budget is tracked.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from src.data.base import (
    ApiSession,
    BaseFetcher,
    CoverageRow,
    dedupe_key_check,
    has_key,
    is_cached,
    month_bounds,
    paginate_offset,
    read_raw,
    require_key,
    write_raw,
)
from src.data.crosswalk import load_crosswalk
from src.utils.config import Config, base_parser, load_config
from src.utils.logging import banner

NOAA_SCHEMA = pa.DataFrameSchema(
    {
        "period": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "state_fips": pa.Column(str, pa.Check.str_length(2, 2), nullable=False),
        "datatype": pa.Column(str, pa.Check.isin(["HTDD", "CLDD"]), nullable=False),
        "degree_days": pa.Column(float, pa.Check.in_range(0, 3000), nullable=True),
    },
    strict=False,
    unique=["period", "state_fips", "datatype"],
    name="noaa_gsom_degree_days",
)


class NoaaDegreeDayFetcher(BaseFetcher):
    """State-level monthly heating/cooling degree days from GSOM."""

    SOURCE_NAME = "noaa"
    TABLE_NAME = "degree_days"
    SCHEMA = NOAA_SCHEMA
    KEY_COLUMNS = ("period", "state_fips", "datatype")
    VALUE_COLUMN = "degree_days"
    UNIT_COLUMN = "state_fips"
    UNIT_KIND = "state"

    def __init__(self, cfg: Config) -> None:
        super().__init__(cfg)
        self.spec = cfg.get("data.noaa", {})
        self.requests_made = 0

    @property
    def key_available(self) -> bool:
        return has_key(self.spec.get("token_env", "NOAA_TOKEN"))

    def _session(self) -> ApiSession:
        token = require_key(self.spec["token_env"], self.spec.get("signup_url", ""))
        return ApiSession.from_config(
            self.cfg, "noaa",
            min_interval_s=float(self.spec.get("min_interval_s", 0.25)),
            headers={self.spec.get("token_header", "token"): token},
        )

    def _locations(self) -> list[str]:
        """FIPS location ids for every state the crosswalk touches."""
        xw = load_crosswalk(self.cfg)
        return sorted(set(xw["noaa_location_id"]))

    def _chunk(self, name: str) -> Path:
        return self.raw_dir / f"gsom__{name}.parquet"

    def fetch(self, refresh: bool = False) -> list[Path]:
        session = self._session()
        url = f"{str(self.spec['base_url']).rstrip('/')}/data"
        start, end = month_bounds(self.cfg)
        page_size = int(self.spec.get("max_rows_per_call", 1000))
        cap = int(self.spec.get("daily_request_cap", 9000))
        paths: list[Path] = []

        # NOAA caps a single request's date span, so pull one location-year.
        for location in self._locations():
            for year in range(int(start[:4]), int(end[:4]) + 1):
                path = self._chunk(f"{location.replace(':', '_')}__{year}")
                paths.append(path)
                if is_cached(path, self.manifest_suffix) and not refresh:
                    self.log_fetch(params={"loc": location, "year": year}, rows=0,
                                   duration_s=0.0, cache_hit=True, chunk=path.stem)
                    continue
                if self.requests_made >= cap:
                    self.log.warning("NOAA daily request cap (%d) reached; resume tomorrow", cap)
                    return paths

                params = {
                    "datasetid": self.spec.get("dataset_id", "GSOM"),
                    "datatypeid": self.spec.get("datatype_ids", ["CLDD", "HTDD"]),
                    "locationid": location,
                    "startdate": f"{year}-01-01",
                    "enddate": f"{year}-12-31",
                    "units": "standard",
                }

                def page_fn(offset: int, length: int):
                    self.requests_made += 1
                    payload = session.get_json(
                        url, params={**params, "limit": length, "offset": offset + 1}
                    )
                    meta = payload.get("metadata", {}).get("resultset", {})
                    return payload.get("results", []), meta.get("count")

                t0 = time.monotonic()
                frames = [pd.DataFrame(rows) for rows in paginate_offset(page_fn, page_size)]
                df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
                write_raw(df, path, source=self.SOURCE_NAME, table=self.TABLE_NAME, endpoint=url,
                          params=params, manifest_suffix=self.manifest_suffix,
                          notes="GSOM monthly degree days, standard units")
                self.log_fetch(params={"loc": location, "year": year}, rows=len(df),
                               duration_s=time.monotonic() - t0, cache_hit=False, chunk=path.stem)
        return paths

    def _read_cached(self) -> pd.DataFrame:
        paths = sorted(
            p for p in self.raw_dir.glob("gsom__*.parquet") if is_cached(p, self.manifest_suffix)
        )
        if not paths:
            raise FileNotFoundError("no cached NOAA chunks. Run: python -m src.data.noaa")
        frames: list[pd.DataFrame] = []
        for path in paths:
            frame = read_raw(path)
            match = re.search(r"gsom__FIPS_(\d{2})__", path.name)
            if match is None:
                raise ValueError(f"cannot recover NOAA location from cache filename: {path.name}")
            frame["state_fips"] = match.group(1)
            frames.append(frame)
        raw = pd.concat(frames, ignore_index=True)
        out = pd.DataFrame({
            "period": pd.to_datetime(raw["date"], errors="coerce").dt.to_period("M").astype(str),
            # NOAA result rows identify stations, not the requested location.
            # The state is therefore recovered from our location-year chunk key.
            "state_fips": raw["state_fips"].astype(str),
            "datatype": raw["datatype"].astype(str),
            "degree_days": pd.to_numeric(raw.get("value"), errors="coerce"),
        })
        out = out.groupby(["period", "state_fips", "datatype"], as_index=False)["degree_days"].mean()
        dedupe_key_check(out, self.KEY_COLUMNS, "noaa/degree_days")
        return out

    def coverage(self) -> CoverageRow:
        if not self.key_available:
            return CoverageRow(
                source=self.SOURCE_NAME, table=self.TABLE_NAME, rows=0, date_min="", date_max="",
                n_units=0, unit_kind=self.UNIT_KIND, pct_missing_key=100.0,
                key_column=self.VALUE_COLUMN, fetch_timestamp="", flags="PENDING KEY (fallback only)",
                notes=f"{self.spec.get('token_env')} not set. Only needed if EIA STEO "
                      f"degree days prove too coarse.",
            )
        try:
            return super().coverage()
        except FileNotFoundError:
            return CoverageRow(
                source=self.SOURCE_NAME, table=self.TABLE_NAME, rows=0, date_min="", date_max="",
                n_units=0, unit_kind=self.UNIT_KIND, pct_missing_key=100.0,
                key_column=self.VALUE_COLUMN, fetch_timestamp="",
                flags="NOT FETCHED (fallback only)",
                notes="EIA STEO degree days are preferred; run only if those are insufficient",
            )


def main() -> None:
    """CLI entry point: nOAA Climate Data Online -- FALLBACK weather only."""
    ap = base_parser("Ingest NOAA GSOM degree days (fallback weather source).")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    cfg = load_config(args.config)
    fetcher = NoaaDegreeDayFetcher(cfg)
    banner(fetcher.log, "PHASE 2.5 -- NOAA degree days (fallback)")
    if not fetcher.key_available:
        fetcher.log.error("PENDING KEY: %s is not set; skipping", fetcher.spec.get("token_env"))
        raise SystemExit(2)
    fetcher.fetch(refresh=args.refresh)
    fetcher.log.info("coverage | %s", fetcher.coverage().as_dict())


if __name__ == "__main__":
    main()
