"""Coverage report: one honest row per source table.

Writes ``results/tables/data_coverage.md`` and ``.csv``. Sources that are
pending a key, blocked, or empty appear as rows with flags -- they are never
omitted, because an absent row reads as "fine" and a flagged row reads as
"missing", which is the truth we need to carry into the memo.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Callable

import pandas as pd

from src.data.base import CoverageRow
from src.data.crosswalk import CrosswalkBuilder
from src.data.eia import (
    DegreeDayFetcher,
    InstalledCapacityFetcher,
    FuelTypeFetcher,
    HenryHubFetcher,
    RegionDataFetcher,
    RetailSalesFetcher,
)
from src.data.imm import ImmAttributionLoader
from src.data.noaa import NoaaDegreeDayFetcher
from src.data.pjm import CapacityFetcher, DayAheadLmpFetcher
from src.data.treatment import DcLoadEventsLoader, LbnlQueueFetcher, PjmLargeLoadForecast
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner, get_logger
from src.utils.io import write_csv

LOG = get_logger(__name__)

class CuratedReferenceTable:
    """Coverage row for a curated, reconciliation-gated reference CSV.

    The treatment inputs the estimators actually read are derived tables under
    data/reference, not fetcher outputs; without these rows the coverage report would
    describe the raw events file and stay silent about the series that matter.
    """

    UNIT_KIND = "PJM zone"

    def __init__(self, cfg: Config, *, source: str, table: str, path: str,
                 value_column: str, status_column: str | None = None, note: str = "") -> None:
        self.cfg = cfg
        self.SOURCE_NAME = source
        self.TABLE_NAME = table
        self.VALUE_COLUMN = value_column
        self.path = REPO_ROOT / path
        self.status_column = status_column
        self.note = note

    def coverage(self) -> CoverageRow:
        if not self.path.exists():
            raise FileNotFoundError(f"{self.path} not built; run `make treatment`")
        df = pd.read_csv(self.path, dtype={"month": str})
        values = df[self.VALUE_COLUMN]
        flags = ""
        notes = self.note
        if self.status_column and self.status_column in df.columns:
            counts = df[self.status_column].value_counts()
            evidenced = int(counts.get("evidenced_value", 0))
            bound = int(counts.get("lower_bound", 0))
            missing = int(counts.get("missing", 0))
            zones = int(df.loc[df[self.status_column] == "evidenced_value", "zone"].nunique())
            notes = (
                f"{evidenced} evidenced cells ({zones} zones), {bound} lower bounds, "
                f"{missing} missing; no evidenced zero. {self.note}"
            ).strip()
            if zones < len(self.cfg.get("markets.pjm_zones", [])):
                flags = f"THIN COVERAGE: {zones}/{len(self.cfg.get('markets.pjm_zones', []))} zones evidenced"
        return CoverageRow(
            source=self.SOURCE_NAME, table=self.TABLE_NAME, rows=int(len(df)),
            date_min=str(df["month"].min()), date_max=str(df["month"].max()),
            n_units=int(df["zone"].nunique()), unit_kind=self.UNIT_KIND,
            pct_missing_key=round(float(values.isna().mean() * 100), 3),
            key_column=self.VALUE_COLUMN, fetch_timestamp="", flags=flags, notes=notes,
        )


def _curated_realized(cfg: Config) -> CuratedReferenceTable:
    return CuratedReferenceTable(
        cfg, source="treatment_curated", table="dc_zone_month_panel",
        path="data/reference/dc_zone_month_panel.csv", value_column="dc_load_gw",
        status_column="value_status",
        note="Realized data-center load: PJM-published July peaks (evidenced) plus named "
             "facility sums (lower bounds). Missing is missing, not zero.",
    )


def _curated_forecast(cfg: Config) -> CuratedReferenceTable:
    return CuratedReferenceTable(
        cfg, source="treatment_curated", table="pjm_forecast_dose_panel",
        path="data/reference/pjm_forecast_dose_panel.csv", value_column="forecast_dose_mw",
        status_column="value_status",
        note="Anticipatory dose from PJM forecast revisions; complete for all zones.",
    )


# Every source in the study, in pipeline order.
SOURCES: list[tuple[str, Callable[[Config], object]]] = [
    ("crosswalk", CrosswalkBuilder),
    ("eia_retail_sales", RetailSalesFetcher),
    ("eia_henry_hub", HenryHubFetcher),
    ("eia_degree_days", DegreeDayFetcher),
    ("eia_installed_capacity", InstalledCapacityFetcher),
    ("eia_rto_region", RegionDataFetcher),
    ("eia_rto_fuel", FuelTypeFetcher),
    ("pjm_capacity", CapacityFetcher),
    ("pjm_da_lmp", DayAheadLmpFetcher),
    ("pjm_large_load", PjmLargeLoadForecast),
    ("treatment_events", DcLoadEventsLoader),
    ("treatment_curated_realized", _curated_realized),
    ("treatment_curated_forecast", _curated_forecast),
    ("lbnl_queue", LbnlQueueFetcher),
    ("noaa_degree_days", NoaaDegreeDayFetcher),
    ("imm_attribution", ImmAttributionLoader),
]


def _empty_row(name: str, fetcher: object, flags: str, notes: str) -> CoverageRow:
    return CoverageRow(
        source=getattr(fetcher, "SOURCE_NAME", name),
        table=getattr(fetcher, "TABLE_NAME", name),
        rows=0, date_min="", date_max="", n_units=0,
        unit_kind=getattr(fetcher, "UNIT_KIND", ""),
        pct_missing_key=100.0,
        key_column=getattr(fetcher, "VALUE_COLUMN", ""),
        fetch_timestamp="", flags=flags, notes=notes,
    )


def collect(cfg: Config) -> pd.DataFrame:
    """Ask every source what it actually has. Failures become flagged rows."""
    rows: list[CoverageRow] = []
    for name, factory in SOURCES:
        try:
            fetcher = factory(cfg)  # type: ignore[operator]
        except Exception as exc:  # noqa: BLE001
            LOG.error("%s could not be constructed: %s", name, exc)
            rows.append(CoverageRow(source=name, table=name, rows=0, date_min="", date_max="",
                                    n_units=0, unit_kind="", pct_missing_key=100.0, key_column="",
                                    fetch_timestamp="", flags="ERROR", notes=str(exc)[:200]))
            continue
        try:
            rows.append(fetcher.coverage())  # type: ignore[attr-defined]
        except FileNotFoundError as exc:
            rows.append(_empty_row(name, fetcher, "NOT FETCHED", str(exc)[:200]))
        except Exception as exc:  # noqa: BLE001
            LOG.error("%s coverage failed: %s", name, exc)
            rows.append(_empty_row(name, fetcher, "ERROR", str(exc)[:200]))
    return pd.DataFrame([asdict(r) for r in rows])


def apply_thresholds(cfg: Config, df: pd.DataFrame) -> pd.DataFrame:
    """Flag any source below the configured coverage floor."""
    min_months = int(cfg.get("data.coverage.min_months", 120))
    max_missing = float(cfg.get("data.coverage.max_pct_missing", 5.0))

    def months_spanned(row: pd.Series) -> int:
        if not row["date_min"] or not row["date_max"]:
            return 0
        try:
            lo = pd.Period(str(row["date_min"])[:7], freq="M")
            hi = pd.Period(str(row["date_max"])[:7], freq="M")
        except Exception:  # noqa: BLE001 -- non-monthly sources (e.g. delivery years)
            return 0
        return int((hi - lo).n) + 1

    df = df.copy()
    df["months_spanned"] = df.apply(months_spanned, axis=1)
    extra: list[str] = []
    for _, row in df.iterrows():
        marks = []
        if row["rows"] > 0:
            if row["months_spanned"] and row["months_spanned"] < min_months:
                marks.append(f"SHORT SPAN (<{min_months}m)")
            if row["pct_missing_key"] > max_missing:
                marks.append(f"MISSINGNESS >{max_missing}%")
        extra.append("; ".join(marks))
    df["threshold_flags"] = extra
    df["flags"] = [
        "; ".join(x for x in (a, b) if x) or "ok"
        for a, b in zip(df["flags"], df["threshold_flags"])
    ]
    return df.drop(columns=["threshold_flags"])


def render_markdown(cfg: Config, df: pd.DataFrame) -> str:
    start, end = cfg.get("data.window.start"), cfg.get("data.window.end")
    ok = df[df["flags"] == "ok"]
    blocked = df[df["flags"] != "ok"]

    cols = ["source", "table", "rows", "date_min", "date_max", "months_spanned",
            "n_units", "unit_kind", "pct_missing_key", "key_column", "flags"]
    lines = [
        "# Data coverage",
        "",
        f"Study window: **{start} .. {end}**. "
        f"Generated by `python -m src.report.coverage`.",
        "",
        f"**{len(ok)} of {len(df)} source tables are clear; {len(blocked)} are flagged.** "
        "Flagged sources are reported, never filled in with synthesized values.",
        "",
        "## Per-source coverage",
        "",
        df[cols].to_markdown(index=False),
        "",
        "## Flagged sources",
        "",
    ]
    if blocked.empty:
        lines.append("None.")
    else:
        for _, r in blocked.iterrows():
            note = str(r["notes"]).strip()
            suffix = f" {note}" if note else ""
            lines.append(f"- **{r['source']} / {r['table']}** — `{r['flags']}`.{suffix}")
    lines += [
        "",
        "## Provenance",
        "",
        "Every raw file under `data/raw/<source>/` sits beside a `*.manifest.json`. "
        "Files the fetchers downloaded carry endpoint, parameters, UTC fetch time and "
        "row count; files fetched by hand (PJM auction workbooks and reports, the "
        "load-forecast archive, Census and EIA-861 extracts) carry a sha256, the source "
        "URL where one is recorded, and the local file time as the retrieval date, "
        "written after the fact by `src/data/manifests.py` and labelled as such. "
        "Re-running is idempotent; `--refresh` forces a re-pull.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    """CLI entry point: coverage report: one honest row per source table."""
    ap = base_parser("Build the Phase 2 data coverage report.")
    args = ap.parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 2.7 -- data coverage report")

    df = apply_thresholds(cfg, collect(cfg))
    csv_path = cfg.table("data_coverage.csv")
    md_path = cfg.table("data_coverage.md")
    write_csv(df, csv_path)
    md_path.write_text(render_markdown(cfg, df))

    LOG.info("wrote %s and %s", md_path, csv_path)
    print(df[["source", "table", "rows", "date_min", "date_max", "n_units", "flags"]]
          .to_string(index=False))


if __name__ == "__main__":
    main()
