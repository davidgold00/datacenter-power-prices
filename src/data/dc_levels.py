"""Census-quality zone-level data-center load observations.

Primary source: PJM's own load-forecast accuracy report
-------------------------------------------------------
PJM publishes, per zone, a "Historical July Peak" of **data-center load** —
its own accounting of realized data-center demand, supplied by the EDC/LSE. That
is the best realized measure available to this study, on every axis that matters:

* it is drawn on **PJM zone** boundaries, which is the unit of analysis;
* it is a **coincident July peak**, the quantity that drives scarcity and capacity;
* it is defined identically across zones, so levels are comparable; and
* it is PJM official (tier A), not a utility slide deck.

It covers four zones: AEP and PSEG from 2019, COMED and DOM from 2014.

Why the Dominion deck is demoted to a cross-check
-------------------------------------------------
`docs/treatment_coverage.md` previously treated Dominion Energy's published
billing-demand series as *the DOM zone* series. This workbook shows it is not.
PJM reports DOM's components separately, and for 2024:

    DOM zone (VEPCO)          4,534 MW
      Dominion Energy EDC     3,349 MW   <- what the Dominion deck measures
      NOVEC                   1,059 MW
      ODEC                      137 MW

The deck's 3,584 MW sits just above the Dominion Energy EDC component (3,349 MW),
consistent with billing demand exceeding coincident peak, and roughly **26% below
the DOM zone total**. The missing quarter is two cooperatives inside the zone's
footprint. So the deck was measuring a *sub-zonal utility service territory* while
being used as a zone series — exactly the A9 failure mode, caught here in practice.

The deck is therefore retained with ``use_in_panel = False``: useful for
corroborating the shape of DOM's growth, not for supplying its level.

Peaks are not carried across months
-----------------------------------
Both sources report an **annual peak**, attained in one month rather than
sustained. Spreading a July peak across twelve months would assert that January's
data-center demand equals July's. So a July observation populates July, and the
other eleven months of that year stay ``missing``. This costs coverage and is the
honest construction; it is the same principle as A7's refusal to spread annual
increments.
"""

from __future__ import annotations

import pandas as pd

from src.utils.config import REPO_ROOT, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("data.dc_levels")

WORKBOOK = REPO_ROOT / "data/raw/treatment/pjm_forecast/2026-accuracy-report.xlsx"
OUT_CSV = REPO_ROOT / "data/reference/dc_zone_level_observations.csv"

ACCURACY_URL = (
    "https://www.pjm.com/-/media/DotCom/planning/res-adeq/load-forecast/"
    "2026-accuracy-report.xlsx"
)
DOMINION_URL = "https://www.in.gov/iurc/files/1.-Data-Center-Forecasting.pdf"

# Sheet -> PJM zone. Deliberately excludes:
#   RTO                    -- system total, not a zone
#   DOM - Dominion Energy  -- sub-zonal EDC components of DOM. Including them
#   DOM - NOVEC               alongside the DOM sheet would double-count the
#   DOM - ODEC                zone; they sum to the DOM total.
#   PEPCO/APS sub-sheets   -- likewise components, and carry no historical rows
# Workbook rows labelled "Historical" that the report's own text says are estimates,
# not metered history. Recorded with use_in_panel=False and the reason, never dropped.
# Source: data/reference/evidence_log.md, PSEG section (accuracy report printed p. 30).
EXCLUDED_AS_ESTIMATE = {
    ("PSEG", 2024): (
        "EXCLUDED (use_in_panel=False): the workbook labels this July 2024 value "
        "'Historical', but the accuracy report states PJM lacked 2024 hourly history for "
        "PS and included an estimate of existing data-center load (printed p. 30). The "
        "report narrative controls; an estimate is not a realized observation."
    ),
}

SHEET_TO_ZONE = {
    "AEP": "AEP",
    "COMED": "COMED",
    "DOM": "DOM",
    "PS": "PSEG",
}

# Dominion Energy Virginia's published billing-demand series, read from slide 6
# of its own deck (verified in-session). Retained as a cross-check only.
DOMINION_BILLING_DEMAND = {
    2013: 462.0, 2014: 532.0, 2015: 636.0, 2016: 753.0, 2017: 931.0, 2018: 1113.0,
    2019: 1421.0, 2020: 1808.0, 2021: 2302.0, 2022: 2767.0, 2023: 3183.0, 2024: 3584.0,
}


def _pjm_rows() -> list[dict]:
    rows: list[dict] = []
    for sheet, zone in SHEET_TO_ZONE.items():
        frame = pd.read_excel(WORKBOOK, sheet_name=sheet)
        hist = frame[frame["Metric"].astype(str).str.contains("Historical", na=False)]
        if hist.empty:
            LOG.warning("sheet %s has no Historical rows -- skipped, not guessed", sheet)
            continue
        label = str(hist["Zone"].iloc[0])
        for _, row in hist.iterrows():
            year = int(row["Year"])
            mw = float(row["Load MW"])
            excluded = EXCLUDED_AS_ESTIMATE.get((zone, year))
            rows.append({
                "zone": zone,
                # The metric is a July peak, so it is placed in July and nowhere else.
                "period": f"{year}-07",
                "period_precision": "month",
                "measure": "dc_july_coincident_peak_mw",
                "footprint": "pjm_zone",
                "mw": round(mw, 3),
                "coverage_basis": "zone_census",
                "use_in_panel": excluded is None,
                "source_url": ACCURACY_URL,
                "source_type": "PJM official load forecast accuracy report",
                "source_locator": f"sheet '{sheet}', Zone={label}, "
                                  f"Metric='Historical July Peak', Year={year}",
                "quoted_evidence": f"{label} | {year} | Historical July Peak | {mw:.6g}",
                "access_date": "2026-07-29",
                "confidence": "A",
                "notes": (
                    "PJM's own accounting of realized zonal data-center load, supplied by "
                    "the EDC/LSE. Coincident July peak, so it is not carried into other months."
                    if excluded is None else excluded
                ),
            })
    return rows


def _dominion_rows() -> list[dict]:
    rows: list[dict] = []
    for year, mw in DOMINION_BILLING_DEMAND.items():
        note = (
            "CROSS-CHECK ONLY (use_in_panel=False). Measures the Dominion Energy EDC "
            "service territory, NOT the DOM PJM zone: PJM reports DOM 2024 at 4,534 MW "
            "against this series' 3,584 MW, the difference being NOVEC (1,059 MW) and "
            "ODEC (137 MW) inside the zone. Basis is billing demand, which also sits "
            "above coincident peak."
        )
        if year == 2024:
            note += (" Slide 9 of the same deck gives 3,514 MW for 2024; conflict "
                     "recorded, not averaged.")
        rows.append({
            "zone": "DOM",
            "period": str(year),
            "period_precision": "year",
            "measure": "billing_demand_mw",
            "footprint": "dominion_energy_edc",
            "mw": mw,
            "coverage_basis": "zone_census",
            "use_in_panel": False,
            "source_url": DOMINION_URL,
            "source_type": "utility presentation (own aggregate)",
            "source_locator": f"Slide 6, printed data label above the {year}A column",
            "quoted_evidence": f"{year}A ... {mw:,.0f} (Billing Demand MW)",
            "access_date": "2026-07-29",
            "confidence": "B",
            "notes": note,
        })
    return rows


def build() -> pd.DataFrame:
    if not WORKBOOK.exists():
        raise FileNotFoundError(
            f"{WORKBOOK} missing. Download {ACCURACY_URL} to that path."
        )
    frame = pd.DataFrame(_pjm_rows() + _dominion_rows())
    return frame.sort_values(["use_in_panel", "zone", "period"],
                             ascending=[False, True, True]).reset_index(drop=True)


def main() -> None:
    """CLI entry point: census-quality zone-level data-center load observations."""
    ap = base_parser("Extract census-quality zone-level data-center load observations.")
    args = ap.parse_args()
    load_config(args.config)
    banner(LOG, "PHASE 4.C -- zone-level data-center load observations")

    levels = build()
    levels.to_csv(OUT_CSV, index=False)
    used = levels[levels["use_in_panel"]]
    LOG.info("wrote %s | %d observations (%d usable in panel, %d cross-check only)",
             OUT_CSV.name, len(levels), len(used), len(levels) - len(used))
    for zone, grp in used.groupby("zone"):
        LOG.info("  %-7s %2d July peaks | %s..%s | %.0f -> %.0f MW", zone, len(grp),
                 grp["period"].min(), grp["period"].max(),
                 grp["mw"].iloc[0], grp["mw"].iloc[-1])


if __name__ == "__main__":
    main()
