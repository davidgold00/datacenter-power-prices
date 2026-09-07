"""RPM auction calendar: what is documented about each Base Residual Auction.

Why the columns are mostly empty, and why that is the correct output
-------------------------------------------------------------------
The analytic reason to want this table is that RPM capacity auctions clear
against PJM's *forecast* load, so a forecast-dose treatment ought to be datable
to the auction that priced it. That requires two facts per delivery year: when
the auction was conducted, and which load-forecast vintage it used.

Neither is reliably published in the artifacts PJM makes available:

* **Conduct date.** The eleven BRA reports were downloaded and read. Four of the
  recent ones carry an unambiguous cover date; the older "RPM Base Residual
  Auction Results" documents carry none. A first-date-in-document heuristic
  looks like it works and does not: it returns "March 21, 2017" for the
  2020/2021, 2021/2022 *and* 2022/2023 reports, because that is the date of a
  FERC order discussed in the text. Three delivery years cannot share one
  auction date, which is how the heuristic was caught.
* **Forecast vintage used.** Searched for in all eleven reports; stated in none.

The convention that a BRA clears against the load forecast published the
preceding January is well known and probably right, but "probably right" is not
a citation, and encoding it here would launder an assumption into a data file
that later looks sourced. So those cells are ``missing`` and the gap is recorded
as a lead in ``evidence_log.md``.

What is verifiable is recorded: the delivery window, the report URL, and a
sha256 of the bytes actually read.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from src.utils.config import REPO_ROOT, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("data.auction_calendar")

REPORT_DIR = REPO_ROOT / "data/raw/pjm/rpm/bra_reports"
SCHEDULE_FILE = REPO_ROOT / "data/raw/pjm/rpm/rpm-auction-schedule.xlsx"

MEDIA_BASE = "https://www.pjm.com/-/media/DotCom/markets-ops/rpm/rpm-auction-info"
SCHEDULE_URL = f"{MEDIA_BASE}/rpm-auction-schedule.xlsx"

# Every URL below was requested in-session and the response confirmed to be a
# PDF. PJM serves a 200-status HTML error page for missing media, so eight of
# these initially "downloaded" as identical 25,463-byte HTML files under a
# guessed path -- the paths differ by era and had to be read off the RPM page.
REPORT_URLS = {
    "2018-2019": f"{MEDIA_BASE}/2018-2019-base-residual-auction-report.pdf",
    "2019-2020": f"{MEDIA_BASE}/2019-2020-base-residual-auction-report.pdf",
    "2020-2021": f"{MEDIA_BASE}/2020-2021-base-residual-auction-report.pdf",
    "2021-2022": f"{MEDIA_BASE}/2021-2022/2021-2022-base-residual-auction-report.pdf",
    "2022-2023": f"{MEDIA_BASE}/2022-2023/2022-2023-base-residual-auction-report.pdf",
    "2023-2024": f"{MEDIA_BASE}/2023-2024/2023-2024-base-residual-auction-report.pdf",
    "2024-2025": f"{MEDIA_BASE}/2024-2025/2024-2025-base-residual-auction-report.pdf",
    "2025-2026": f"{MEDIA_BASE}/2025-2026/2025-2026-base-residual-auction-report.pdf",
    "2026-2027": f"{MEDIA_BASE}/2026-2027/2026-2027-bra-report.pdf",
    "2027-2028": f"{MEDIA_BASE}/2027-2028/2027-2028-bra-report.pdf",
    "2028-2029": f"{MEDIA_BASE}/2028-2029/2028-2029-bra-report.pdf",
}

# A cover date is trusted only where page 1 is a title page -- title, date, "For
# Public Use" -- rather than a results narrative whose first page discusses
# other dated events.
_COVER_MARKER = re.compile(r"For Public Use", re.I)
_DATE = re.compile(
    r"((?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December)\s+\d{1,2},\s+\d{4})"
)

CALENDAR_SCHEMA = pa.DataFrameSchema(
    {
        "delivery_year": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{4}$"), nullable=False),
        "delivery_start": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "delivery_end": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "auction_conduct_date": pa.Column(str, nullable=True),
        "auction_conduct_date_status": pa.Column(
            str, pa.Check.isin(["evidenced_value", "conflicted", "missing"]), nullable=False
        ),
        "bra_report_date": pa.Column(str, nullable=True),
        "forecast_vintage_used": pa.Column("Int64", nullable=True),
        "forecast_vintage_status": pa.Column(str, pa.Check.isin(["evidenced_value", "missing"]), nullable=False),
        "bra_report_url": pa.Column(str, pa.Check.str_matches(r"^https?://\S+$"), nullable=False),
        "bra_report_sha256": pa.Column(str, nullable=False),
        "notes": pa.Column(str, nullable=False),
    },
    strict=False,
    unique=["delivery_year"],
    name="auction_calendar",
)


def _cover_date(pdf_path: Path) -> str | None:
    import pdfplumber

    with pdfplumber.open(pdf_path) as pdf:
        page1 = pdf.pages[0].extract_text() or ""
    if not _COVER_MARKER.search(page1):
        return None
    m = _DATE.search(page1)
    if not m:
        return None
    return pd.to_datetime(m.group(1)).strftime("%Y-%m-%d")


def _scheduled_dates() -> dict[str, str]:
    """BRA dates from PJM's own forward schedule workbook, where it covers them."""
    if not SCHEDULE_FILE.exists():
        LOG.warning("%s absent; scheduled dates unavailable", SCHEDULE_FILE.name)
        return {}
    raw = pd.read_excel(SCHEDULE_FILE, sheet_name="Future Schedule Post", header=None)
    out: dict[str, str] = {}
    for _, row in raw.iterrows():
        dy, auction, when = row.iloc[0], row.iloc[1], row.iloc[2]
        if not isinstance(dy, str) or not isinstance(auction, str):
            continue
        if str(auction).strip().upper() != "BRA":
            continue
        m = re.fullmatch(r"(\d{4})/(\d{2})", dy.strip())
        if not m:
            continue
        # openpyxl hands back datetime.datetime, which is NOT an instance of
        # pd.Timestamp -- checking for the latter silently dropped every row.
        # Cancelled auctions carry the literal string "cancelled".
        stamp = pd.to_datetime(when, errors="coerce")
        if pd.isna(stamp):
            continue
        key = f"{m.group(1)}-{int(m.group(1)[:2]) * 100 + int(m.group(2))}"
        out[key] = stamp.strftime("%Y-%m-%d")
    return out


def build() -> pd.DataFrame:
    bra = pd.read_csv(REPO_ROOT / "data/reference/pjm_bra_results.csv")
    windows = (
        bra.groupby("delivery_year")[["delivery_start", "delivery_end"]].first().reset_index()
    )
    scheduled = _scheduled_dates()

    rows = []
    for _, w in windows.iterrows():
        dy = str(w["delivery_year"])
        url = REPORT_URLS.get(dy)
        path = REPORT_DIR / f"{dy}-bra-report.pdf"
        if url is None or not path.exists():
            LOG.warning("%s: no verified report on disk -- row omitted rather than guessed", dy)
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        cover = _cover_date(path)
        sched = scheduled.get(dy)

        notes: list[str] = []
        if cover and sched and cover != sched:
            conduct, status = None, "conflicted"
            notes.append(
                f"CONFLICT: report cover states {cover}; PJM forward schedule states "
                f"{sched}. Both recorded, neither adopted, cell left missing."
            )
        elif cover:
            conduct, status = cover, "evidenced_value"
            notes.append("Date read from the report's own cover page.")
        elif sched:
            conduct, status = sched, "evidenced_value"
            notes.append("Date from PJM's forward auction-schedule workbook.")
        else:
            conduct, status = None, "missing"
            notes.append(
                "No conduct date stated on the report cover and delivery year not "
                "covered by the forward schedule. A first-date-in-document scan is "
                "unusable here: it returns a FERC order date shared across years."
            )
        notes.append(
            "Forecast vintage used by this auction is not stated in the report; "
            "the January-preceding convention is not cited and so is not encoded."
        )

        rows.append({
            "delivery_year": dy,
            "delivery_start": str(w["delivery_start"]),
            "delivery_end": str(w["delivery_end"]),
            "auction_conduct_date": conduct,
            "auction_conduct_date_status": status,
            "bra_report_date": cover,
            "forecast_vintage_used": pd.NA,
            "forecast_vintage_status": "missing",
            "bra_report_url": url,
            "bra_report_sha256": digest,
            "notes": " ".join(notes),
        })

    out = pd.DataFrame(rows)
    out["forecast_vintage_used"] = out["forecast_vintage_used"].astype("Int64")
    return out.sort_values("delivery_year").reset_index(drop=True)


def main() -> None:
    """CLI entry point: rPM auction calendar: what is documented about each Base Residual Auction."""
    ap = base_parser("Assemble the RPM Base Residual Auction calendar.")
    args = ap.parse_args()
    load_config(args.config)
    banner(LOG, "PHASE 4.D -- RPM auction calendar")

    cal = build()
    CALENDAR_SCHEMA.validate(cal, lazy=True)
    out = REPO_ROOT / "data/reference/auction_calendar.csv"
    cal.to_csv(out, index=False)

    LOG.info(
        "wrote %s | %d delivery years | conduct date evidenced=%d conflicted=%d missing=%d "
        "| forecast vintage evidenced=0/%d",
        out.name, len(cal),
        int((cal["auction_conduct_date_status"] == "evidenced_value").sum()),
        int((cal["auction_conduct_date_status"] == "conflicted").sum()),
        int((cal["auction_conduct_date_status"] == "missing").sum()),
        len(cal),
    )


if __name__ == "__main__":
    main()
