"""Provenance manifests for raw files that were fetched by hand.

`BaseFetcher.fetch` writes a `*.manifest.json` beside every file it downloads. Several
inputs were retrieved outside that path -- PJM's auction workbooks and reports, the
load-forecast archive, the accuracy report, Dominion's presentation, the Census and
EIA-861 extracts -- and until this module existed they had no manifest, while the
coverage report claimed one beside every raw pull (AUDIT.md S2-6).

This module writes the missing manifests. Each records the file's sha256 and size, the
source URL where the code or a reference table names one, and the local modification
time as the best available retrieval date, flagged as such. It never downloads
anything and never rewrites a manifest a fetcher produced.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("data.manifests")

SUFFIX = ".manifest.json"
PJM_FORECAST_ZIP = (
    "https://www.pjm.com/-/media/DotCom/planning/res-adeq/load-forecast/"
    "previous-load-forecast-reports.zip"
)
RPM_SCHEDULE = (
    "https://www.pjm.com/-/media/DotCom/markets-ops/rpm/rpm-auction-info/rpm-auction-schedule.xlsx"
)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _bra_report_urls() -> dict[str, tuple[str, str]]:
    """delivery year -> (url, sha256 recorded when the report was read)."""
    path = REPO_ROOT / "data/reference/auction_calendar.csv"
    if not path.exists():
        return {}
    cal = pd.read_csv(path, dtype=str)
    return {
        str(r["delivery_year"]): (str(r["bra_report_url"]), str(r.get("bra_report_sha256", "")))
        for _, r in cal.iterrows()
    }


def known_source(cfg: Config, path: Path) -> tuple[str, str]:
    """(source URL or description, note) for a hand-fetched raw file."""
    rel = path.relative_to(REPO_ROOT).as_posix()
    name = path.name
    from src.data.dc_levels import ACCURACY_URL, DOMINION_URL

    if rel.startswith("data/raw/pjm/bra/"):
        dy = path.stem
        templates = cfg.get("pjm_bra.url_templates", [])
        return (
            "; ".join(t.format(dy=dy) for t in templates),
            "PJM BRA results workbook; one of the listed URL templates resolved when fetched "
            "(src/data/pjm.py CapacityFetcher)",
        )
    if rel.startswith("data/raw/pjm/rpm/bra_reports/"):
        dy = name.replace("-bra-report.pdf", "")
        url, sha = _bra_report_urls().get(dy, ("", ""))
        note = "BRA report PDF read for the auction calendar (src/data/auction_calendar.py)"
        if sha:
            note += f"; sha256 recorded at read time: {sha}"
        return url, note
    if name == "rpm-auction-schedule.xlsx":
        return RPM_SCHEDULE, "PJM RPM auction schedule workbook"
    if name in ("pjm-previous-load-forecast-reports.zip",):
        return PJM_FORECAST_ZIP, "archive of 20 PJM load-forecast reports; sha256 954b3ed0... verified against a fresh download on 2026-07-29"
    if rel.startswith("data/raw/treatment/pjm_forecast/reports/"):
        return PJM_FORECAST_ZIP, f"member {name} extracted from the PJM load-forecast archive"
    if name == "2026-accuracy-report.xlsx":
        return ACCURACY_URL, "PJM load-forecast accuracy report workbook (realized data-center July peaks)"
    if name.endswith("-load-report-data.xlsx"):
        year = name.split("-")[0]
        template = cfg.get("data.treatment_data.pjm_large_load.prior_vintage_url", "")
        return template.format(year=year), "PJM load report data workbook"
    if name == "2026-load-report-tables.xlsx":
        return ("https://www.pjm.com/-/media/DotCom/library/reports-notices/load-forecast/"
                "2026-load-report-tables.xlsx"), "PJM 2026 load report tables"
    if name == "total-monthly-load-adjustments.xlsx":
        return cfg.get("data.treatment_data.pjm_large_load.monthly_url", ""), "PJM Table B-9b monthly large-load adjustments"
    if name == "total-load-adjustments-breakdown.xlsx":
        return cfg.get("data.treatment_data.pjm_large_load.breakdown_url", ""), "PJM large-load adjustments breakdown"
    if name == "data-center-forecasting.pdf":
        return DOMINION_URL, "Dominion Energy 'Data Center Forecasting' deck, hosted by the Indiana URC (cross-check only)"
    if name == "queued_up_2026.pdf":
        return cfg.get("data.treatment_data.lbnl.page_url", ""), "LBNL Queued Up report; a lead, not used in any table"
    if rel.startswith("data/raw/census/"):
        if "2024" in name:
            return cfg.get("data.crosswalk.census.url", ""), "Census county population estimates"
        return cfg.get("data.crosswalk.census.fallback_url", ""), "Census county population estimates (fallback vintage)"
    if rel.startswith("data/raw/crosswalk/f861") or rel.startswith("data/raw/eia861/f861"):
        year = "".join(ch for ch in name if ch.isdigit())[:4]
        return cfg.get("data.crosswalk.eia861.archive_url", "").format(year=year), "EIA-861 annual archive"
    if "eia861" in rel:
        return "extracted from the EIA-861 archive zip in the same directory", "EIA-861 workbook"
    return "", "hand-fetched; source URL not recorded in code or reference tables"


def write_manifests(cfg: Config, *, overwrite: bool = False) -> pd.DataFrame:
    raw = REPO_ROOT / str(cfg.get("paths.raw", "data/raw"))
    rows = []
    for path in sorted(raw.rglob("*")):
        if not path.is_file() or path.name.endswith(SUFFIX) or path.name.startswith("."):
            continue
        if path.name in ("CACHEDIR.TAG",):
            continue
        manifest = path.with_suffix(path.suffix + SUFFIX)
        if manifest.exists() and not overwrite:
            rows.append({"file": path.relative_to(REPO_ROOT).as_posix(), "manifest": "existing"})
            continue
        url, note = known_source(cfg, path)
        record = {
            "source": "manual",
            "table": path.parent.relative_to(raw).as_posix() or path.stem,
            "endpoint": url,
            "params": {},
            "fetched_at_utc": "",
            "retrieved_at_local_mtime": datetime.fromtimestamp(
                path.stat().st_mtime, tz=UTC
            ).isoformat(timespec="seconds"),
            "n_rows": None,
            "columns": [],
            "sha256": sha256_of(path),
            "size_bytes": path.stat().st_size,
            "notes": (
                f"{note}. Written by src/data/manifests.py after the fact: the file was "
                "fetched by hand, so the retrieval date is the local file time, not a "
                "download log."
            ),
            "manifest_written_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        manifest.write_text(json.dumps(record, indent=2))
        rows.append({"file": path.relative_to(REPO_ROOT).as_posix(),
                     "manifest": "written", "endpoint": url})
    return pd.DataFrame(rows)


def missing_manifests(cfg: Config) -> list[str]:
    raw = REPO_ROOT / str(cfg.get("paths.raw", "data/raw"))
    out = []
    for path in sorted(raw.rglob("*")):
        if not path.is_file() or path.name.endswith(SUFFIX) or path.name.startswith("."):
            continue
        if not path.with_suffix(path.suffix + SUFFIX).exists():
            out.append(path.relative_to(REPO_ROOT).as_posix())
    return out


def main() -> None:
    """CLI entry point: provenance manifests for raw files that were fetched by hand."""
    ap = base_parser(__doc__)
    ap.add_argument("--overwrite", action="store_true", help="rewrite manual manifests")
    args = ap.parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 2.8 -- PROVENANCE MANIFESTS FOR HAND-FETCHED RAW FILES")
    table = write_manifests(cfg, overwrite=args.overwrite)
    written = table[table["manifest"] == "written"]
    LOG.info("%d raw files; %d manifests written, %d already present",
             len(table), len(written), int((table["manifest"] == "existing").sum()))
    unknown = written[written["endpoint"].fillna("") == ""] if len(written) else written
    if len(unknown):
        LOG.warning("%d file(s) have no recorded source URL: %s", len(unknown),
                    unknown["file"].tolist()[:10])
    still = missing_manifests(cfg)
    LOG.info("files still without a manifest: %d", len(still))


if __name__ == "__main__":
    main()
