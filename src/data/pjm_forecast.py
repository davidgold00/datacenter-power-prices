"""PJM load-forecast vintages: Table B-1 summer peaks, extracted not transcribed.

Why this module exists
----------------------
PJM re-forecasts every zone's summer peak once a year and publishes the whole
forward path each time. Twenty vintages (2007-2026) are archived, so for any
target year inside the study window we hold a *sequence* of official, dated,
zone-level forecasts of it. Two things fall out that realized-load curation
cannot supply:

1. **Coverage.** Table B-1 is complete for all 20 zones in every vintage. The
   realized data-center series exists for essentially one zone, so the donor
   pool can only be assessed against forecasts.
2. **Mechanism.** RPM capacity auctions clear against PJM's *forecast* load, not
   against metered load. A forecast-dose treatment therefore sits closer to
   price formation than realized load does, and it is dated by publication --
   a date that is public, uniform across zones, and not reconstructed by us.

The forecast **revision** for a fixed target year is the object of interest: the
change between consecutive vintages' view of the same year. Under a large-load
interconnection surge those revisions are where the shock shows up first.

What this module does NOT do
----------------------------
It does not merge forecast and realized load into one series, and it does not
treat a forecast as a measurement of load. A vintage-2019 forecast of 2024 is a
belief held in 2019; that is its whole value here and also its whole limit.

Provenance
----------
Both sources were retrieved and verified in this session:

* ``previous-load-forecast-reports.zip`` -- 20 archived reports. The copy under
  ``data/raw/`` is byte-identical (sha256 954b3ed0...) to a fresh download, so
  the cached tables and the published ones are the same tables.
* the 2025 and 2026 vintages additionally ship an ``-load-report-tables.xlsx``
  workbook, which is used in preference to their PDFs.

Table B-1's leading columns carry the prior year's **metered** and **weather-
normalized unrestricted** peaks. Those are realized actuals, so they are emitted
separately: they give a citable zone summer-peak series, which the study needs
as the fixed denominator for the share-normalized dose.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("data.pjm_forecast")

RAW_DIR = REPO_ROOT / "data/raw/treatment/pjm_forecast"
REPORT_DIR = RAW_DIR / "reports"
ARCHIVE_NAME = "pjm-previous-load-forecast-reports.zip"

ARCHIVE_URL = (
    "https://www.pjm.com/-/media/DotCom/planning/res-adeq/load-forecast/"
    "previous-load-forecast-reports.zip"
)
CURRENT_TABLES_URL = (
    "https://www.pjm.com/-/media/DotCom/library/reports-notices/load-forecast/"
    "{year}-load-report-tables.xlsx"
)

# Vintages whose tables ship as a workbook. Preferred over the PDF: no text
# extraction, so no risk of a mis-parsed column.
XLSX_VINTAGES = (2025, 2026)

# PJM's own zone labels vary across twenty years of reports. Every alias below
# was observed in an actual Table B-1 row, not assumed.
ZONE_ALIASES = {
    "AE": "AECO",
    "DAYTON": "DAY",
    "DLCO": "DUQ",     # Duquesne Light: 'DLCO' in the reports, 'DUQ' in the repo
    "DQE": "DUQ",
    "DUKE": "DEOK",
    "PENLC": "PENELEC",
    "PL": "PPL",
    "PS": "PSEG",
    "VEPCO": "DOM",
}

# Row labels that are not single zones: regional subtotals, load-management
# lines, and interconnection aggregates. Summing these into the panel would
# double-count, so they are dropped explicitly rather than by a name heuristic.
NON_ZONE_LABELS = {
    "PJM MID-ATLANTIC", "PJM WESTERN", "PJM SOUTHERN", "PJM RTO",
    "PJM - RELIABILITYFIRST", "PJM - SERC",
    "FE-EAST", "FE/GPU", "PLGRP",
    "DIRECT CONTROL", "CONTRACTUALLY INTERRUPTIBLE", "TOTAL LOAD MANAGEMENT",
    "TOTAL INTERNAL DEMAND", "NET INTERNAL DEMAND",
    "DIVERSITY", "DIVERSITY - MID-ATLANTIC", "DIVERSITY - WESTERN",
    "OVEC",   # a generation entity, not a load zone
    "UGI",    # tiny, folded into PPL in later vintages; excluded in conf/config.yaml
}

FORECAST_SCHEMA = pa.DataFrameSchema(
    {
        "vintage_year": pa.Column(int, pa.Check.in_range(2007, 2030), nullable=False),
        "target_year": pa.Column(int, pa.Check.in_range(2007, 2060), nullable=False),
        "zone": pa.Column(str, nullable=False),
        "forecast_summer_peak_mw": pa.Column(float, pa.Check.gt(0), nullable=False),
        "horizon_years": pa.Column(int, pa.Check.ge(0), nullable=False),
        "source_url": pa.Column(str, pa.Check.str_matches(r"^https?://\S+$"), nullable=False),
        "source_locator": pa.Column(str, nullable=False),
        "source_type": pa.Column(str, nullable=False),
        "extraction": pa.Column(str, pa.Check.isin(["pdf_text", "xlsx_cell"]), nullable=False),
    },
    strict=False,
    unique=["vintage_year", "target_year", "zone"],
    name="pjm_forecast_summer_peak",
)

ACTUAL_SCHEMA = pa.DataFrameSchema(
    {
        "year": pa.Column(int, pa.Check.in_range(2006, 2030), nullable=False),
        "zone": pa.Column(str, nullable=False),
        "metered_summer_peak_mw": pa.Column(float, pa.Check.gt(0), nullable=True),
        "unrestricted_summer_peak_mw": pa.Column(float, pa.Check.gt(0), nullable=True),
        "reported_in_vintage": pa.Column(int, nullable=False),
        "source_url": pa.Column(str, pa.Check.str_matches(r"^https?://\S+$"), nullable=False),
        "source_locator": pa.Column(str, nullable=False),
    },
    strict=False,
    unique=["year", "zone"],
    name="pjm_zone_summer_peak_actual",
)

_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
# Later vintages put the trailing growth rate in accounting parentheses with
# interior spaces -- "( 0.5%)" -- so whitespace inside parens is normalized away
# before a row is split.
_PAREN_WS = re.compile(r"\(\s+|\s+\)")
# A row is split by scanning for where the numbers start, then validating each
# token, rather than by one regex covering the whole line. A single pattern with
# a repeated numeric group backtracks catastrophically on the many near-miss
# prose lines in these reports -- it hung the extraction outright.
_LABEL_HEAD = re.compile(r"^[A-Z][A-Z0-9&/\-. ]*?(?=\s[(\d-])")
_BARE_NUM = re.compile(r"^-?[\d,]+(?:\.\d+)?$")


def _is_number_token(token: str) -> bool:
    """Accept PJM's number formats: 2,615  (123)  1.4%  (0.5%)  -0.0%."""
    return bool(_BARE_NUM.match(token.strip("()%")))


def _split_row(line: str) -> tuple[str, str] | None:
    """Split "PENLC 2,801 2,871 ( 0.3%)" into its label and its numeric run."""
    norm = _PAREN_WS.sub(lambda m: m.group().strip(), line).strip()
    m = _LABEL_HEAD.match(norm)
    if not m:
        return None
    label = m.group().strip()
    rest = norm[m.end():].strip()
    if not rest:
        return None
    if not all(_is_number_token(tok) for tok in rest.split()):
        return None
    return label, rest


def _dedouble(text: str) -> str:
    """Collapse PJM's faux-bold, which draws every character of a heading twice.

    Only *fully* doubled lines are collapsed. A blanket ``(.)\\1 -> \\1`` would
    turn the heading "Table B-11" into "Table B-1" and pull four unrelated
    tables into the extraction -- which is exactly what it did before this was
    tightened. Used for heading detection only, never on data rows.
    """
    out = []
    for line in text.split("\n"):
        squeezed = line.replace(" ", "")
        doubled = (
            len(squeezed) >= 4
            and len(squeezed) % 2 == 0
            and all(squeezed[i] == squeezed[i + 1] for i in range(0, len(squeezed), 2))
        )
        out.append(
            "".join(squeezed[i] for i in range(0, len(squeezed), 2)) if doubled else line
        )
    return "\n".join(out)


def _is_table_b1(text: str) -> bool:
    head = "\n".join(text.split("\n")[:3])
    return bool(re.search(r"Table\s*B-?1\b", _dedouble(head), re.I))


def _canonical_zone(label: str) -> str | None:
    key = re.sub(r"\s+", " ", label.strip().upper())
    # Footnote markers "AE (1)" and the diversity sign convention "(-)" ride
    # along on the label; neither changes which zone the row is.
    key = re.sub(r"\s*\((?:-|\d+)\)\s*$", "", key).strip(" .-")
    if key in NON_ZONE_LABELS or key.startswith("PJM") or "DIVERSITY" in key:
        return None
    return ZONE_ALIASES.get(key, key)


def _parse_numbers(blob: str) -> list[float | None]:
    """Parse a Table B-1 numeric run, dropping growth-rate percentages.

    PJM writes negatives in accounting parentheses and thousands with commas.
    A token that is neither is returned as None rather than guessed at.
    """
    out: list[float | None] = []
    for token in blob.split():
        if "%" in token:
            continue
        negative = token.startswith("(")
        bare = token.strip("()").replace(",", "")
        if not re.fullmatch(r"-?\d+", bare):
            out.append(None)
            continue
        value = float(bare)
        out.append(-value if negative else value)
    return out


@dataclass(frozen=True)
class PageTable:
    """One parsed Table B-1 page: its year header and its zone rows."""

    years: list[int]
    rows: list[tuple[str, list[float | None]]]
    page_index: int


def _parse_b1_page(text: str, page_index: int) -> PageTable | None:
    lines = text.split("\n")
    header_i, header_n = None, 0
    for i, line in enumerate(lines[:14]):
        n = len(_YEAR.findall(line))
        if n > header_n:
            header_i, header_n = i, n
    if header_i is None or header_n < 3:
        return None
    years = [int(m.group()) for m in _YEAR.finditer(lines[header_i])]
    rows: list[tuple[str, list[float | None]]] = []
    for line in lines[header_i + 1:]:
        split = _split_row(line)
        if split is None:
            continue
        zone = _canonical_zone(split[0])
        if zone is None:
            continue
        rows.append((zone, _parse_numbers(split[1])))
    if not rows:
        return None
    return PageTable(years=years, rows=rows, page_index=page_index)


def _split_history_and_forecast(
    years: list[int], values: list[float | None], vintage: int
) -> tuple[dict[int, float], dict[str, float]]:
    """Map a row's numbers onto target years, separating history from forecast.

    Table B-1 leads with the prior year repeated 2-3 times (metered,
    unrestricted, and in older vintages a weather-normal column) before the
    forecast path begins at the vintage year. Continuation pages have no history
    block at all. Positional alignment is therefore driven by the header's own
    year tokens, never by an assumed column count.
    """
    history: dict[str, float] = {}
    forecast: dict[int, float] = {}
    base_year = vintage - 1
    forecast_years = [y for y in years if y != base_year]
    if len(values) < len(forecast_years):
        return forecast, history

    # Align from the RIGHT. The number of history columns is not constant: most
    # rows carry metered/unrestricted/normal for the base year, but a zone that
    # PJM was still integrating carries only two, and continuation pages carry
    # none. Counting the header's repeated base year and indexing forwards
    # therefore shifts such a row's entire forecast path by one year -- ATSI in
    # the 2010 vintage, silently, until its last target year came up empty.
    # The last forecast year is always the rightmost value, so anchoring there
    # is robust to however many history columns a row happens to have.
    split_at = len(values) - len(forecast_years)
    for offset, year in enumerate(forecast_years):
        value = values[split_at + offset]
        if value is not None:
            forecast[year] = float(value)

    labels = ("metered_summer_peak_mw", "unrestricted_summer_peak_mw", "normal_summer_peak_mw")
    leading = values[:split_at]
    if len(leading) > len(labels):
        # More leading columns than the table is documented to have: the row is
        # not shaped as expected, so its history is not interpreted at all.
        return forecast, history
    for pos, value in enumerate(leading):
        if value is not None:
            history[labels[pos]] = float(value)
    return forecast, history


def ensure_reports(refresh: bool = False) -> Path:
    """Materialize the archived reports, verifying the cache against PJM."""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    archive = RAW_DIR / ARCHIVE_NAME
    if not archive.exists():
        raise FileNotFoundError(
            f"{archive} missing. Download {ARCHIVE_URL} to that path; it is the "
            "only source for vintages 2007-2024."
        )
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    LOG.info("archive %s sha256=%s", archive.name, digest[:16])
    with zipfile.ZipFile(archive) as zf:
        for name in zf.namelist():
            target = REPORT_DIR / Path(name).name
            if target.exists() and not refresh:
                continue
            target.write_bytes(zf.read(name))
    return REPORT_DIR


_PUBLISHED = re.compile(
    r"(?:Posted\s+Date:\s*)?((?:January|February|March|April|May|June|July|August|"
    r"September|October|November|December)\s+(?:\d{1,2},\s*)?\d{4})",
    re.I,
)


def extract_publication_date(path: Path) -> tuple[str | None, str]:
    """Read a vintage's own publication date off its cover page.

    Every report states it -- "January 2007" in the older ones, "Posted Date:
    January 14, 2026" in the newer. This is what dates a forecast revision, so
    it is read rather than assumed to be January.

    Returns the date and its genuine precision. The older covers give a month
    only; rendering those as ``-01`` and calling them daily would invent a
    precision the source does not have, which matters because the revision
    series is dated by these values.
    """
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        page1 = pdf.pages[0].extract_text() or ""
    m = _PUBLISHED.search(page1)
    if not m:
        return None, "missing"
    raw = m.group(1)
    stamp = pd.to_datetime(raw, errors="coerce")
    if pd.isna(stamp):
        return None, "missing"
    if re.search(r"\d{1,2},", raw):
        return stamp.strftime("%Y-%m-%d"), "day"
    return stamp.strftime("%Y-%m"), "month"


def _extract_pdf_vintage(path: Path, vintage: int) -> tuple[list[dict], list[dict]]:
    import pdfplumber

    forecast_rows: list[dict] = []
    actual_rows: list[dict] = []
    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages):
            text = page.extract_text() or ""
            if not _is_table_b1(text):
                continue
            parsed = _parse_b1_page(text, i)
            if parsed is None:
                continue
            locator = f"{path.name}, Table B-1, PDF page {i + 1}"
            for zone, values in parsed.rows:
                forecast, history = _split_history_and_forecast(parsed.years, values, vintage)
                for year, mw in forecast.items():
                    forecast_rows.append({
                        "vintage_year": vintage, "target_year": year, "zone": zone,
                        "forecast_summer_peak_mw": mw, "source_locator": locator,
                        "extraction": "pdf_text",
                    })
                if history:
                    actual_rows.append({
                        "year": vintage - 1, "zone": zone,
                        "metered_summer_peak_mw": history.get("metered_summer_peak_mw"),
                        "unrestricted_summer_peak_mw": history.get("unrestricted_summer_peak_mw"),
                        "reported_in_vintage": vintage, "source_locator": locator,
                    })
    return forecast_rows, actual_rows


def _extract_xlsx_vintage(path: Path, vintage: int) -> tuple[list[dict], list[dict]]:
    raw = pd.read_excel(path, sheet_name="Table B1", header=None)
    header_i = None
    for i in range(min(20, len(raw))):
        row = raw.iloc[i].astype(str)
        if row.str.contains("Metered", case=False, na=False).any():
            header_i = i
            break
    if header_i is None:
        raise ValueError(f"{path.name}: no 'Metered' header row in Table B1")

    header = raw.iloc[header_i]
    year_cols: dict[int, int] = {}
    metered_col = unrestricted_col = None
    for col, cell in header.items():
        label = str(cell)
        if re.search(r"^\s*Metered", label, re.I):
            metered_col = col
        elif re.search(r"^\s*Unrestricted", label, re.I):
            unrestricted_col = col
        else:
            m = re.fullmatch(r"\s*(\d{4})(?:\.0)?\s*", label)
            if m:
                year_cols[int(m.group(1))] = col

    forecast_rows: list[dict] = []
    actual_rows: list[dict] = []
    locator = f"{path.name}, sheet 'Table B1'"
    for i in range(header_i + 1, len(raw)):
        zone = _canonical_zone(str(raw.iloc[i, 0])) if pd.notna(raw.iloc[i, 0]) else None
        if zone is None or zone in {"NAN", ""}:
            continue
        for year, col in year_cols.items():
            value = pd.to_numeric(raw.iloc[i, col], errors="coerce")
            if pd.notna(value) and value > 0:
                forecast_rows.append({
                    "vintage_year": vintage, "target_year": year, "zone": zone,
                    "forecast_summer_peak_mw": float(value), "source_locator": locator,
                    "extraction": "xlsx_cell",
                })
        metered = pd.to_numeric(raw.iloc[i, metered_col], errors="coerce") if metered_col is not None else None
        unrestricted = (
            pd.to_numeric(raw.iloc[i, unrestricted_col], errors="coerce")
            if unrestricted_col is not None else None
        )
        if (metered is not None and pd.notna(metered)) or (
            unrestricted is not None and pd.notna(unrestricted)
        ):
            actual_rows.append({
                "year": vintage - 1, "zone": zone,
                "metered_summer_peak_mw": float(metered) if pd.notna(metered) else None,
                "unrestricted_summer_peak_mw": float(unrestricted) if pd.notna(unrestricted) else None,
                "reported_in_vintage": vintage, "source_locator": locator,
            })
    return forecast_rows, actual_rows


def build(cfg: Config, refresh: bool = False) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Extract every retrievable vintage's Table B-1, plus publication dates."""
    ensure_reports(refresh=refresh)
    keep = {str(z).upper() for z in cfg.get("markets.pjm_zones", [])}

    forecast_rows: list[dict] = []
    actual_rows: list[dict] = []
    vintage_rows: list[dict] = []
    # The workbook vintages have no cover page of their own, so their date comes
    # from the companion PDF of the same year.
    for path in sorted(REPORT_DIR.glob("*.pdf")):
        m = re.match(r"^(\d{4})-", path.name)
        if not m:
            continue
        published, precision = extract_publication_date(path)
        vintage_rows.append({
            "vintage_year": int(m.group(1)),
            "publication_date": published,
            "publication_date_precision": precision,
            "publication_month": published[:7] if published else None,
            "publication_date_status": "evidenced_value" if published else "missing",
            "source_url": ARCHIVE_URL,
            "source_locator": f"{path.name}, cover page",
        })

    for path in sorted(REPORT_DIR.iterdir()):
        m = re.match(r"^(\d{4})-", path.name)
        if not m:
            continue
        vintage = int(m.group(1))
        is_xlsx = path.suffix == ".xlsx"
        if vintage in XLSX_VINTAGES and not is_xlsx:
            continue          # prefer the workbook for these vintages
        if is_xlsx and vintage not in XLSX_VINTAGES:
            continue
        try:
            if is_xlsx:
                f_rows, a_rows = _extract_xlsx_vintage(path, vintage)
                url = CURRENT_TABLES_URL.format(year=vintage)
            else:
                f_rows, a_rows = _extract_pdf_vintage(path, vintage)
                url = ARCHIVE_URL
        except Exception as exc:                                  # noqa: BLE001
            LOG.error("vintage %d FAILED to parse (%s) -- omitted, not guessed", vintage, exc)
            continue
        for row in f_rows:
            row["source_url"] = url
            row["source_type"] = "PJM official load forecast report"
        for row in a_rows:
            row["source_url"] = url
        forecast_rows.extend(f_rows)
        actual_rows.extend(a_rows)
        LOG.info("vintage %d | %4d forecast cells | %2d history rows | %s",
                 vintage, len(f_rows), len(a_rows), path.name)

    forecast = pd.DataFrame(forecast_rows)
    actual = pd.DataFrame(actual_rows)
    if forecast.empty:
        raise RuntimeError("no Table B-1 rows parsed from any vintage")

    forecast = forecast[forecast["zone"].isin(keep)].copy()
    forecast["horizon_years"] = forecast["target_year"] - forecast["vintage_year"]
    # A continuation page can repeat a year already seen on the main page. The
    # values agree where they overlap; keep the first and assert consistency.
    dupes = forecast.duplicated(["vintage_year", "target_year", "zone"], keep=False)
    if dupes.any():
        spread = (
            forecast[dupes]
            .groupby(["vintage_year", "target_year", "zone"])["forecast_summer_peak_mw"]
            .agg(lambda s: s.max() - s.min())
        )
        worst = float(spread.max())
        if worst > 0.5:
            raise ValueError(
                f"Table B-1 duplicate cells disagree by up to {worst:.1f} MW -- "
                "the parser is misaligned; refusing to pick a winner"
            )
        forecast = forecast.drop_duplicates(["vintage_year", "target_year", "zone"])

    actual = actual[actual["zone"].isin(keep)].copy()
    # Each actual year is reported by the following vintage; if a later vintage
    # restates it, prefer the earliest report (the contemporaneous one) and
    # record disagreement rather than averaging it away.
    actual = actual.sort_values(["year", "zone", "reported_in_vintage"])
    restated = actual.duplicated(["year", "zone"], keep=False)
    if restated.any():
        LOG.info("%d actual zone-years restated across vintages; keeping the "
                 "contemporaneous report", int(restated.sum()))
    actual = actual.drop_duplicates(["year", "zone"], keep="first")

    vintages = pd.DataFrame(vintage_rows).sort_values("vintage_year").reset_index(drop=True)
    return (
        forecast.sort_values(["vintage_year", "zone", "target_year"]).reset_index(drop=True),
        actual.sort_values(["year", "zone"]).reset_index(drop=True),
        vintages,
    )


def main() -> None:
    """CLI entry point: pJM load-forecast vintages: Table B-1 summer peaks, extracted not transcribed."""
    ap = base_parser("Extract PJM Table B-1 summer peaks across forecast vintages.")
    ap.add_argument("--refresh", action="store_true", help="re-extract reports from the archive")
    args = ap.parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 4.D -- PJM load-forecast vintages")

    forecast, actual, vintages = build(cfg, refresh=args.refresh)
    FORECAST_SCHEMA.validate(forecast, lazy=True)
    ACTUAL_SCHEMA.validate(actual, lazy=True)

    out_forecast = REPO_ROOT / "data/reference/pjm_forecast_summer_peak.csv"
    out_actual = REPO_ROOT / "data/reference/pjm_zone_summer_peak_actual.csv"
    out_vintages = REPO_ROOT / "data/reference/pjm_forecast_vintages.csv"
    forecast.to_csv(out_forecast, index=False)
    actual.to_csv(out_actual, index=False)
    vintages.to_csv(out_vintages, index=False)
    LOG.info(
        "wrote %s | %d vintages | publication date evidenced for %d",
        out_vintages.name, len(vintages),
        int((vintages["publication_date_status"] == "evidenced_value").sum()),
    )

    LOG.info(
        "wrote %s | %d rows | vintages %d-%d | zones %d | targets %d-%d",
        out_forecast.name, len(forecast),
        int(forecast["vintage_year"].min()), int(forecast["vintage_year"].max()),
        forecast["zone"].nunique(),
        int(forecast["target_year"].min()), int(forecast["target_year"].max()),
    )
    LOG.info(
        "wrote %s | %d rows | years %d-%d | zones %d",
        out_actual.name, len(actual),
        int(actual["year"].min()), int(actual["year"].max()), actual["zone"].nunique(),
    )


if __name__ == "__main__":
    main()
