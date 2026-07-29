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
from src.utils.config import Config, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger(__name__)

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
        "Every raw pull is cached under `data/raw/<source>/` beside a "
        "`*.manifest.json` recording endpoint, parameters, UTC fetch time, row "
        "count, and any dtype coercion. Re-running is idempotent; `--refresh` "
        "forces a re-pull.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    ap = base_parser("Build the Phase 2 data coverage report.")
    args = ap.parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 2.7 -- data coverage report")

    df = apply_thresholds(cfg, collect(cfg))
    csv_path = cfg.table("data_coverage.csv")
    md_path = cfg.table("data_coverage.md")
    df.to_csv(csv_path, index=False)
    md_path.write_text(render_markdown(cfg, df))

    LOG.info("wrote %s and %s", md_path, csv_path)
    print(df[["source", "table", "rows", "date_min", "date_max", "n_units", "flags"]]
          .to_string(index=False))


if __name__ == "__main__":
    main()
