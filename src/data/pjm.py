"""PJM ingestion: day-ahead zonal LMP (mechanism) and RPM capacity prices.

Two very different sources live here.

``CapacityFetcher`` reads PJM's **published** Base Residual Auction workbooks.
No API key is needed. Zone-level clearing prices come from the workbook itself
in one of two authoritative ways, never from an assumption of ours:

* newer vintages carry a ``Pricing Points`` sheet listing ``<ZONE>_LDA_CP``
  directly;
* older vintages carry a ``Preliminary Zonal Results`` table giving each zone's
  LDA1/LDA2/LDA3 nesting, which we resolve against the Summary sheet's LDA
  clearing prices by taking the most specific priced LDA.

``DayAheadLmpFetcher`` uses the Data Miner 2 API and does need a subscription
key. Without one it reports PENDING in the coverage table and fetches nothing --
LMPs are never synthesized.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import pandas as pd
import pandera.pandas as pa

from src.data.base import (
    ApiSession,
    BaseFetcher,
    CoverageRow,
    MissingCredential,
    dedupe_key_check,
    has_key,
    is_cached,
    month_bounds,
    paginate_offset,
    read_raw,
    require_key,
    write_raw,
    year_chunks,
)
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner

# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

CAPACITY_SCHEMA = pa.DataFrameSchema(
    {
        "zone": pa.Column(str, nullable=False),
        "delivery_year": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{4}$"), nullable=False),
        "delivery_start": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "delivery_end": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "capacity_price_usd_mwday": pa.Column(float, pa.Check.in_range(0, 2000), nullable=False),
        "priced_lda": pa.Column(str, nullable=False),
        "price_basis": pa.Column(
            str, pa.Check.isin(["pricing_points_sheet", "lda_nesting"]), nullable=False
        ),
        "source_file": pa.Column(str, nullable=False),
    },
    strict=False,
    unique=["zone", "delivery_year"],
    name="pjm_capacity",
)

LMP_SCHEMA = pa.DataFrameSchema(
    {
        "period": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "zone": pa.Column(str, nullable=False),
        "lmp_usd_mwh": pa.Column(float, pa.Check.in_range(-1000, 5000), nullable=True),
        "congestion_usd_mwh": pa.Column(float, nullable=True),
        "loss_usd_mwh": pa.Column(float, nullable=True),
        "n_hours": pa.Column(int, pa.Check.gt(0), nullable=False),
    },
    strict=False,
    unique=["period", "zone"],
    name="pjm_da_lmp",
)


def delivery_year_months(delivery_year: str) -> tuple[str, str]:
    """PJM delivery years run 1 June to 31 May: '2025-2026' -> 2025-06 .. 2026-05."""
    start_year, end_year = delivery_year.split("-")
    return f"{start_year}-06", f"{end_year}-05"


# ---------------------------------------------------------------------------
# Capacity (Base Residual Auction)
# ---------------------------------------------------------------------------


class CapacityFetcher(BaseFetcher):
    """RPM Base Residual Auction clearing prices, $/MW-day, by zone."""

    SOURCE_NAME = "pjm_bra"
    TABLE_NAME = "capacity"
    SCHEMA = CAPACITY_SCHEMA
    KEY_COLUMNS = ("zone", "delivery_year")
    VALUE_COLUMN = "capacity_price_usd_mwday"
    TIME_COLUMN = "delivery_start"
    UNIT_COLUMN = "zone"
    UNIT_KIND = "PJM zone"

    def __init__(self, cfg: Config) -> None:
        super().__init__(cfg)
        self.spec = cfg.get("pjm_bra", {})
        self.aliases = {str(k).strip(): v for k, v in (self.spec.get("zone_aliases") or {}).items()}
        self.missing_years: list[str] = []

    @property
    def raw_dir(self) -> Path:
        p = REPO_ROOT / self.spec.get("raw_dir", "data/raw/pjm/bra")
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def output_path(self) -> Path:
        p = REPO_ROOT / self.spec.get("output", "data/reference/pjm_bra_results.csv")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    # -- fetch ------------------------------------------------------------
    def fetch(self, refresh: bool = False) -> list[Path]:
        session = ApiSession.from_config(self.cfg, "pjm_bra", min_interval_s=0.5)
        paths: list[Path] = []
        known_unavailable = {
            str(year) for year in self.spec.get("unavailable_delivery_years", [])
        }
        for dy in self.spec.get("delivery_years", []):
            if dy in known_unavailable and not refresh:
                self.missing_years.append(dy)
                self.log.info(
                    "BRA delivery year %s is configured as unavailable; skipping live probes",
                    dy,
                )
                continue
            existing = list(self.raw_dir.glob(f"{dy}.xls*"))
            if existing and not refresh:
                self.log_fetch(params={"delivery_year": dy}, rows=0, duration_s=0.0,
                               cache_hit=True, chunk=dy)
                paths.append(existing[0])
                continue
            got = False
            for template in self.spec.get("url_templates", []):
                url = template.format(dy=dy)
                t0 = time.monotonic()
                try:
                    resp = session.get(url)
                except Exception as exc:  # noqa: BLE001 -- try the next template
                    self.log.debug("%s: %s", url, exc)
                    continue
                body = resp.content
                # Both modern (PK zip) and legacy (OLE2) workbooks are accepted;
                # PJM answers 200 with an HTML "not found" page for bad paths.
                if not (body.startswith(b"PK") or body.startswith(b"\xd0\xcf\x11\xe0")):
                    continue
                ext = ".xlsx" if body.startswith(b"PK") else ".xls"
                dest = self.raw_dir / f"{dy}{ext}"
                dest.write_bytes(body)
                self.log_fetch(params={"url": url}, rows=0,
                               duration_s=time.monotonic() - t0, cache_hit=False, chunk=dy)
                paths.append(dest)
                got = True
                break
            if not got:
                self.missing_years.append(dy)
                self.log.warning("BRA delivery year %s not retrievable from any configured URL", dy)
        return paths

    # -- parsing ----------------------------------------------------------
    def _canonical_zone(self, label: Any) -> str | None:
        raw = re.sub(r"\s+", " ", str(label)).strip()
        if not raw or raw.lower() == "nan":
            return None
        if raw in self.aliases:
            return self.aliases[raw]
        cleaned = re.sub(r"\**\s*$", "", raw).strip()
        if cleaned in self.aliases:
            return self.aliases[cleaned]
        cleaned = cleaned.upper()
        zones = set(self.cfg.get("markets.pjm_zones", []))
        return cleaned if cleaned in zones else None

    def _parse_pricing_points(self, path: Path) -> dict[str, float]:
        """Newer workbooks price every zone directly as <ZONE>_LDA_CP."""
        sheet = self.spec["sheets"]["pricing_points"]
        try:
            d = pd.read_excel(path, sheet_name=sheet, header=None)
        except Exception:
            return {}
        out: dict[str, float] = {}
        for _, row in d.iterrows():
            label = str(row.iloc[0]).strip()
            m = re.match(r"^([A-Z_]+)_LDA_CP$", label)
            if not m:
                continue
            price = pd.to_numeric(row.iloc[1], errors="coerce")
            zone = self._canonical_zone(m.group(1))
            if zone and pd.notna(price):
                out[zone] = float(price)
        return out

    def _parse_summary_ldas(self, path: Path) -> dict[str, float]:
        """LDA -> clearing price from the Summary sheet, across both layouts."""
        d = pd.read_excel(path, sheet_name=self.spec["sheets"]["summary"], header=None)
        col0 = d[0].astype(str).str.strip()
        header_idx = None
        for i, v in col0.items():
            if v.upper() == "LDA" or v.upper().startswith("LDA/EXTERNAL"):
                header_idx = i
                break
        if header_idx is None:
            return {}

        header = d.iloc[header_idx].astype(str)
        price_col = None
        for j, name in header.items():
            if j == 0:
                continue
            if re.search(r"clearing price|capacity performance|base residual auction",
                         name, re.I):
                price_col = j
                break
        if price_col is None:
            numeric = [
                j for j in d.columns
                if j != 0 and pd.to_numeric(d.iloc[header_idx + 1:, j], errors="coerce").notna().any()
            ]
            if not numeric:
                return {}
            price_col = numeric[0]

        out: dict[str, float] = {}
        for i in range(header_idx + 1, len(d)):
            label = str(d.iloc[i, 0]).strip()
            if not label or label.lower() == "nan" or label.startswith("*"):
                break
            price = pd.to_numeric(d.iloc[i, price_col], errors="coerce")
            if pd.notna(price):
                out[re.sub(r"\**\s*$", "", label).strip().upper()] = float(price)
        return out

    def _parse_zone_lda_map(self, path: Path) -> dict[str, list[str]]:
        """Zone -> [LDA3, LDA2, LDA1], most specific first, as PJM publishes it."""
        try:
            d = pd.read_excel(path, sheet_name=self.spec["sheets"]["load_pricing"], header=None)
        except Exception:
            return {}
        header_idx = None
        for i in range(len(d)):
            row = [str(x).strip().upper() for x in d.iloc[i, :4].tolist()]
            if row[0] == "ZONE" and any(c.startswith("LDA") for c in row[1:]):
                header_idx = i
                break
        if header_idx is None:
            return {}

        out: dict[str, list[str]] = {}
        for i in range(header_idx + 1, len(d)):
            label = str(d.iloc[i, 0]).strip()
            if not label or label.lower() == "nan" or label.lower().startswith("note"):
                break
            zone = self._canonical_zone(label)
            if zone is None:
                continue
            ladder = [
                re.sub(r"\**\s*$", "", str(d.iloc[i, j])).strip().upper()
                for j in (3, 2, 1)
                if str(d.iloc[i, j]).strip().lower() not in ("nan", "")
            ]
            out[zone] = ladder
        return out

    def parse_workbook(self, path: Path, delivery_year: str) -> pd.DataFrame:
        zones = list(self.cfg.get("markets.pjm_zones", []))
        start, end = delivery_year_months(delivery_year)
        rows: list[dict[str, Any]] = []

        direct = self._parse_pricing_points(path)
        lda_prices = self._parse_summary_ldas(path)
        ladders = self._parse_zone_lda_map(path)
        rto = lda_prices.get("RTO")

        for zone in zones:
            if zone in direct:
                price, lda, basis = direct[zone], "zone_pricing_point", "pricing_points_sheet"
            else:
                ladder = [*ladders.get(zone, []), "RTO"]
                hit = next(((a, lda_prices[a]) for a in ladder if a in lda_prices), None)
                if hit is None:
                    if rto is None:
                        continue
                    lda, price = "RTO", rto
                else:
                    lda, price = hit
                basis = "lda_nesting"
            rows.append({
                "zone": zone,
                "delivery_year": delivery_year,
                "delivery_start": start,
                "delivery_end": end,
                "capacity_price_usd_mwday": float(price),
                "priced_lda": lda,
                "price_basis": basis,
                "source_file": path.name,
            })
        return pd.DataFrame(rows)

    def build(self) -> pd.DataFrame:
        frames = []
        for dy in self.spec.get("delivery_years", []):
            files = sorted(self.raw_dir.glob(f"{dy}.xls*"))
            if not files:
                if dy not in self.missing_years:
                    self.missing_years.append(dy)
                continue
            df = self.parse_workbook(files[0], dy)
            if df.empty:
                self.log.error("BRA %s parsed to zero rows from %s", dy, files[0].name)
                continue
            self.log.info("BRA %s: %d zones, basis=%s, price range %.2f-%.2f $/MW-day",
                          dy, len(df), df["price_basis"].iloc[0],
                          df["capacity_price_usd_mwday"].min(),
                          df["capacity_price_usd_mwday"].max())
            frames.append(df)
        if not frames:
            return pd.DataFrame()
        out = pd.concat(frames, ignore_index=True).sort_values(["delivery_year", "zone"])
        dedupe_key_check(out, self.KEY_COLUMNS, "pjm_bra/capacity")
        return out.reset_index(drop=True)

    def write(self, df: pd.DataFrame) -> Path:
        df.to_csv(self.output_path, index=False)
        self.log.info("wrote %s (%d rows)", self.output_path, len(df))
        return self.output_path

    def _read_cached(self) -> pd.DataFrame:
        if not self.output_path.exists():
            raise FileNotFoundError(
                f"{self.output_path} not built. Run: python -m src.data.pjm --capacity"
            )
        return pd.read_csv(self.output_path)


# ---------------------------------------------------------------------------
# Day-ahead zonal LMP (Data Miner 2)
# ---------------------------------------------------------------------------


class DayAheadLmpFetcher(BaseFetcher):
    """Day-ahead hourly zonal LMP. Raw hourly cached; monthly mean on load."""

    SOURCE_NAME = "pjm"
    TABLE_NAME = "da_lmp"
    SCHEMA = LMP_SCHEMA
    KEY_COLUMNS = ("period", "zone")
    VALUE_COLUMN = "lmp_usd_mwh"
    UNIT_COLUMN = "zone"
    UNIT_KIND = "PJM zone"

    def __init__(self, cfg: Config) -> None:
        super().__init__(cfg)
        self.pjm = cfg.get("data.pjm", {})
        self.spec = self.pjm.get("feeds", {}).get("da_lmp", {})
        self.page_size = int(self.pjm.get("max_rows_per_call", 50000))

    @property
    def key_available(self) -> bool:
        return has_key(self.pjm.get("api_key_env", "PJM_API_KEY"))

    def _session(self) -> ApiSession:
        key = require_key(self.pjm["api_key_env"], self.pjm.get("signup_url", ""))
        return ApiSession.from_config(
            self.cfg, "pjm",
            min_interval_s=float(self.pjm.get("min_interval_s", 1.0)),
            headers={self.pjm.get("api_key_header", "Ocp-Apim-Subscription-Key"): key},
        )

    def describe(self) -> dict[str, Any]:
        """One-row probe so the live field names can be reconciled against config."""
        session = self._session()
        url = f"{str(self.pjm['base_url']).rstrip('/')}/{self.spec['feed']}"
        payload = session.get_json(url, params={"rowCount": 1, "startRow": 1, "format": "json"})
        items = payload.get("items", payload if isinstance(payload, list) else [])
        return {
            "total_rows": payload.get("totalRows") if isinstance(payload, dict) else None,
            "fields": sorted(items[0].keys()) if items else [],
            "sample": items[0] if items else {},
        }

    def _chunk(self, name: str) -> Path:
        return self.raw_dir / f"da_lmp__{name}.parquet"

    def fetch(self, refresh: bool = False) -> list[Path]:
        if not self.key_available:
            raise MissingCredential(
                f"{self.pjm.get('api_key_env')} is not set -- PJM day-ahead LMP is PENDING KEY. "
                f"Register at {self.pjm.get('signup_url')} and subscribe to the "
                f"{self.spec.get('feed')} feed."
            )
        session = self._session()
        url = f"{str(self.pjm['base_url']).rstrip('/')}/{self.spec['feed']}"
        date_field = self.spec.get("date_field", "datetime_beginning_ept")
        start, end = month_bounds(self.cfg)
        paths: list[Path] = []

        for year, lo, hi in year_chunks(start, end):
            path = self._chunk(str(year))
            paths.append(path)
            if is_cached(path, self.manifest_suffix) and not refresh:
                self.log_fetch(params={"year": year}, rows=0, duration_s=0.0,
                               cache_hit=True, chunk=path.stem)
                continue

            lo_ts = pd.Period(lo, freq="M").start_time
            hi_ts = pd.Period(hi, freq="M").end_time
            params = {
                "format": "json",
                "fields": ",".join(self.spec.get("fields", [])),
                date_field: f"{lo_ts:%m/%d/%Y %H:%M}to{hi_ts:%m/%d/%Y %H:%M}",
                **(self.spec.get("row_filter") or {}),
            }

            def page_fn(offset: int, length: int) -> tuple[list[dict[str, Any]], int | None]:
                payload = session.get_json(
                    url, params={**params, "startRow": offset + 1, "rowCount": length}
                )
                if isinstance(payload, list):
                    return payload, None
                return payload.get("items", []), payload.get("totalRows")

            t0 = time.monotonic()
            frames = [pd.DataFrame(rows) for rows in paginate_offset(page_fn, self.page_size)]
            df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
            write_raw(df, path, source=self.SOURCE_NAME, table=self.TABLE_NAME, endpoint=url,
                      params=params, manifest_suffix=self.manifest_suffix,
                      notes="hourly zonal day-ahead LMP; monthly mean produced on load")
            self.log_fetch(params={"year": year}, rows=len(df),
                           duration_s=time.monotonic() - t0, cache_hit=False, chunk=path.stem)
        return paths

    def _read_cached(self) -> pd.DataFrame:
        paths = sorted(
            p for p in self.raw_dir.glob("da_lmp__*.parquet")
            if is_cached(p, self.manifest_suffix)
        )
        if not paths:
            raise FileNotFoundError(
                "no cached PJM day-ahead LMP chunks. Run: python -m src.data.pjm --lmp"
            )
        raw = pd.concat([read_raw(p) for p in paths], ignore_index=True)
        date_field = self.spec.get("date_field", "datetime_beginning_ept")
        d = pd.DataFrame({
            "hour": pd.to_datetime(raw[date_field], format="mixed", errors="coerce"),
            "zone": raw.get("zone", raw.get("pnode_name")).astype(str),
            "lmp": pd.to_numeric(raw.get("total_lmp_da"), errors="coerce"),
            "cong": pd.to_numeric(raw.get("congestion_price_da"), errors="coerce"),
            "loss": pd.to_numeric(raw.get("marginal_loss_price_da"), errors="coerce"),
        }).dropna(subset=["hour"])
        d["period"] = d["hour"].dt.to_period("M").astype(str)
        out = d.groupby(["period", "zone"], as_index=False).agg(
            lmp_usd_mwh=("lmp", "mean"),
            congestion_usd_mwh=("cong", "mean"),
            loss_usd_mwh=("loss", "mean"),
            n_hours=("lmp", "size"),
        )
        out["n_hours"] = out["n_hours"].astype(int)
        dedupe_key_check(out, self.KEY_COLUMNS, "pjm/da_lmp")
        return out

    def load_hourly(self) -> pd.DataFrame:
        """The cached hourly rows, unaggregated, for the Phase 3 hourly panel.

        `load()` returns the monthly mean because that is what the monthly panel
        needs; the time-of-day mechanism analysis in Phase 5 needs the hours
        themselves, and they are already on disk.
        """
        paths = sorted(
            p for p in self.raw_dir.glob("da_lmp__*.parquet")
            if is_cached(p, self.manifest_suffix)
        )
        if not paths:
            raise FileNotFoundError(
                "no cached PJM day-ahead LMP chunks. Run: python -m src.data.pjm --lmp"
            )
        raw = pd.concat([read_raw(p) for p in paths], ignore_index=True)
        date_field = self.spec.get("date_field", "datetime_beginning_ept")
        out = pd.DataFrame({
            "datetime_beginning_ept": pd.to_datetime(
                raw[date_field], format="mixed", errors="coerce"
            ),
            "zone": raw.get("zone", raw.get("pnode_name")).astype(str),
            "total_lmp_da": pd.to_numeric(raw.get("total_lmp_da"), errors="coerce"),
            "congestion_price_da": pd.to_numeric(raw.get("congestion_price_da"), errors="coerce"),
            "marginal_loss_price_da": pd.to_numeric(
                raw.get("marginal_loss_price_da"), errors="coerce"
            ),
        }).dropna(subset=["datetime_beginning_ept"])
        return out.sort_values(["zone", "datetime_beginning_ept"]).reset_index(drop=True)

    def coverage(self) -> CoverageRow:
        """Report PENDING rather than failing when the subscription key is absent."""
        if not self.key_available:
            return CoverageRow(
                source=self.SOURCE_NAME, table=self.TABLE_NAME, rows=0, date_min="", date_max="",
                n_units=0, unit_kind=self.UNIT_KIND, pct_missing_key=100.0,
                key_column=self.VALUE_COLUMN, fetch_timestamp="",
                flags="PENDING KEY",
                notes=f"{self.pjm.get('api_key_env')} not set; no LMP data fetched or synthesized",
            )
        try:
            return super().coverage()
        except FileNotFoundError:
            return CoverageRow(
                source=self.SOURCE_NAME, table=self.TABLE_NAME, rows=0, date_min="", date_max="",
                n_units=0, unit_kind=self.UNIT_KIND, pct_missing_key=100.0,
                key_column=self.VALUE_COLUMN, fetch_timestamp="", flags="NOT FETCHED",
                notes="key present but no cached chunks; run python -m src.data.pjm --lmp",
            )


def main() -> None:
    """CLI entry point: pJM ingestion: day-ahead zonal LMP (mechanism) and RPM capacity prices."""
    ap = base_parser("Ingest PJM capacity (BRA) and day-ahead zonal LMP.")
    ap.add_argument("--capacity", action="store_true", help="build the BRA capacity table")
    ap.add_argument("--lmp", action="store_true", help="pull day-ahead zonal LMP (needs a key)")
    ap.add_argument("--describe", action="store_true", help="probe the DM2 feed's live fields")
    ap.add_argument("--refresh", action="store_true", help="ignore the cache and re-pull")
    args = ap.parse_args()
    cfg = load_config(args.config)
    do_all = not (args.capacity or args.lmp or args.describe)

    if args.capacity or do_all:
        fetcher = CapacityFetcher(cfg)
        banner(fetcher.log, "PHASE 2.3 -- PJM RPM Base Residual Auction capacity prices")
        fetcher.fetch(refresh=args.refresh)
        df = fetcher.build()
        if df.empty:
            fetcher.log.error("no BRA workbooks parsed -- capacity outcome unavailable")
        else:
            fetcher.write(df)
            CAPACITY_SCHEMA.validate(df, lazy=True)
            pivot = df.pivot(index="zone", columns="delivery_year",
                             values="capacity_price_usd_mwday")
            print(pivot.to_string(float_format=lambda x: f"{x:8.2f}"))
        if fetcher.missing_years:
            fetcher.log.warning("BRA delivery years not retrieved: %s", fetcher.missing_years)

    lmp = DayAheadLmpFetcher(cfg)
    if args.describe:
        banner(lmp.log, "PHASE 2.3 -- PJM Data Miner 2 feed metadata")
        try:
            print(lmp.describe())
        except MissingCredential as exc:
            lmp.log.error("PENDING KEY: %s", exc)

    if args.lmp or do_all:
        banner(lmp.log, "PHASE 2.3 -- PJM day-ahead zonal LMP")
        try:
            lmp.fetch(refresh=args.refresh)
            lmp.load()
        except MissingCredential as exc:
            lmp.log.error("PENDING KEY: %s", exc)
            lmp.log.error("continuing without PJM LMP; the gap is recorded in the coverage report")


if __name__ == "__main__":
    main()
