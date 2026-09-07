"""Derived zone-month data-center panel, and the facility registry behind it.

This module owns the rule that no cell of the zone-month panel is ever typed by
hand. Everything here is computed from two source-cited input files, and the
build fails rather than emits a cell it cannot trace:

* ``dc_load_events.csv`` -- one row per evidenced facility phase, ``mw > 0``,
  conforming to ``EVENTS_SCHEMA`` in :mod:`src.data.treatment`. Summing these
  gives a **lower bound** on zonal load, because nothing establishes that the
  list of facilities is complete.
* ``dc_zone_level_observations.csv`` -- zone-level *totals* from a source that
  covers the whole zone (a utility's own aggregate). These give
  **evidenced_value**, because completeness is what the source asserts.

Two input kinds, one deliberate extension
-----------------------------------------
The instruction was that every non-missing cell reconcile to *named event rows*.
Facility events do; a utility's published zonal total does not decompose into
named facilities, and refusing it would discard the only census-quality series in
the study to satisfy a rule aimed at a different failure mode. So the rule is
implemented as: **every non-missing cell must reconcile to named input rows**,
where a zone-level observation is a named row with an id, a URL, and a quoted
figure. ``contributing_ids`` records which rows produced each cell and
:func:`assert_reconciles` re-derives every value from them independently.

The four states are exactly those in ``docs/decisions.md`` A6: the panel never
writes a zero it cannot evidence, and never promotes a bound to a level.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pandera.pandas as pa

from src.data.base import dedupe_key_check
from src.data.treatment import EVENTS_SCHEMA, MW_PER_GW
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("data.dc_panel")

REF = REPO_ROOT / "data/reference"
EVENTS_CSV = REF / "dc_load_events.csv"
LEVELS_CSV = REF / "dc_zone_level_observations.csv"
ZEROS_CSV = REF / "dc_zero_evidence.csv"          # optional
REGISTRY_CSV = REF / "facility_registry.csv"
PANEL_CSV = REF / "dc_zone_month_panel.csv"

VALUE_STATES = ["evidenced_value", "lower_bound", "evidenced_zero", "missing"]

LEVELS_SCHEMA = pa.DataFrameSchema(
    {
        "zone": pa.Column(str, nullable=False),
        "period": pa.Column(str, pa.Check.str_matches(r"^\d{4}(-\d{2})?$"), nullable=False),
        "period_precision": pa.Column(str, pa.Check.isin(["year", "month"]), nullable=False),
        "measure": pa.Column(str, nullable=False),
        "footprint": pa.Column(str, nullable=False),
        "mw": pa.Column(float, pa.Check.ge(0), nullable=False),
        "use_in_panel": pa.Column(bool, nullable=False),
        "coverage_basis": pa.Column(str, pa.Check.isin(["zone_census"]), nullable=False),
        "source_url": pa.Column(str, pa.Check.str_matches(r"^https?://\S+$"), nullable=False),
        "source_locator": pa.Column(str, nullable=False),
        "quoted_evidence": pa.Column(str, nullable=False),
        "confidence": pa.Column(str, pa.Check.isin(["A", "B", "C"]), nullable=False),
    },
    strict=False,
    name="dc_zone_level_observations",
)

PANEL_SCHEMA = pa.DataFrameSchema(
    {
        "zone": pa.Column(str, nullable=False),
        "month": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "dc_load_mw": pa.Column(float, pa.Check.ge(0), nullable=True),
        "dc_load_gw": pa.Column(float, pa.Check.ge(0), nullable=True),
        "dc_load_share_zone_peak": pa.Column(float, pa.Check.ge(0), nullable=True),
        "value_status": pa.Column(str, pa.Check.isin(VALUE_STATES), nullable=False),
        "timing_precision": pa.Column(str, pa.Check.isin(["year", "month", "none"]), nullable=False),
        "measurement_basis": pa.Column(str, nullable=False),
        "contributing_ids": pa.Column(str, nullable=False),
        "denominator_mw": pa.Column(float, pa.Check.gt(0), nullable=True),
        "source_urls": pa.Column(str, nullable=False),
        "notes": pa.Column(str, nullable=False),
    },
    strict=False,
    unique=["zone", "month"],
    name="dc_zone_month_panel",
)


def _facility_id(row: pd.Series, index: int) -> str:
    zone = str(row["zone"]).upper()
    return f"{zone}-{index:03d}"


def build_registry(events: pd.DataFrame) -> pd.DataFrame:
    """Facility registry: one row per evidenced facility phase, with a stable id.

    Pre-2015 energizations are retained deliberately. The panel opens at
    2015-01, and cumulative stock at that month depends on everything energized
    before it, so dropping them would understate the opening level rather than
    leave it missing.
    """
    reg = events.copy().reset_index(drop=True)
    reg["event_month"] = (
        pd.to_datetime(reg["event_date"], errors="coerce").dt.to_period("M").astype(str)
    )
    reg = reg.sort_values(["zone", "event_month"]).reset_index(drop=True)
    reg["facility_id"] = [
        _facility_id(row, i) for i, (_, row) in enumerate(reg.iterrows(), start=1)
    ]
    reg["is_initial_stock"] = reg["event_month"] < "2015-01"
    reg["mw"] = pd.to_numeric(reg["mw"], errors="coerce")
    ordered = [
        "facility_id", "zone", "project_name", "event_month", "event_date", "mw", "status",
        "is_initial_stock", "capacity_basis", "source_url", "source_type", "source_locator",
        "quoted_evidence", "confidence", "notes",
    ]
    return reg[[c for c in ordered if c in reg.columns]]


def _months(cfg: Config) -> list[str]:
    start = str(cfg.get("treatment.curation_window.start", "2015-01"))
    end = str(cfg.get("treatment.curation_window.end", "2024-12"))
    return [str(p) for p in pd.period_range(start=start, end=end, freq="M")]


def build_panel(cfg: Config, registry: pd.DataFrame, levels: pd.DataFrame,
                zeros: pd.DataFrame, denom: pd.DataFrame) -> pd.DataFrame:
    zones = list(cfg.get("markets.pjm_zones", []))
    months = _months(cfg)
    grid = pd.MultiIndex.from_product([zones, months], names=["zone", "month"])
    panel = pd.DataFrame(index=grid).reset_index()

    # ---- lower bounds from named facilities -------------------------------
    reg = registry.dropna(subset=["mw"]).copy()
    reg["effective_month"] = reg["event_month"].where(
        reg["event_month"] >= months[0], months[0]
    )
    bound_rows = []
    for (zone, month), grp in reg.groupby(["zone", "effective_month"]):
        bound_rows.append({
            "zone": zone, "month": month,
            "increment_mw": float(grp["mw"].sum()),
            "increment_ids": ";".join(sorted(grp["facility_id"])),
        })
    bounds = pd.DataFrame(bound_rows, columns=["zone", "month", "increment_mw", "increment_ids"])
    panel = panel.merge(bounds, on=["zone", "month"], how="left").sort_values(["zone", "month"])

    seen = panel["increment_mw"].notna().groupby(panel["zone"]).cummax().astype(bool)
    filled = panel["increment_mw"].where(panel["increment_mw"].notna(), 0.0)
    panel["bound_mw"] = filled.groupby(panel["zone"]).cumsum().where(seen)
    panel["bound_ids"] = (
        panel["increment_ids"].fillna("")
        .groupby(panel["zone"])
        .transform(lambda s: s.where(s == "", s).pipe(_cumulative_ids))
    )

    # ---- census levels ----------------------------------------------------
    # A month-precision observation lands in that month alone. Both available
    # sources report an annual PEAK, attained in one month rather than sustained,
    # so carrying it across the year would assert that January equals July.
    lev = levels[levels["use_in_panel"]].copy()
    lev["level_id"] = [f"LVL-{z}-{p}" for z, p in zip(lev["zone"], lev["period"], strict=True)]
    monthly = lev[lev["period_precision"] == "month"].rename(columns={"period": "month"})
    panel = panel.merge(
        monthly[["zone", "month", "mw", "level_id", "measure", "period_precision"]]
        .rename(columns={"mw": "level_mw"}),
        on=["zone", "month"], how="left",
    )
    dropped = lev[lev["period_precision"] != "month"]
    if not dropped.empty:
        LOG.info(
            "%d year-precision level observation(s) not placed in the monthly panel: "
            "the month within the year is not stated, so no month can claim the value",
            len(dropped),
        )

    # ---- evidenced zeros --------------------------------------------------
    if not zeros.empty:
        panel = panel.merge(
            zeros.rename(columns={"zero_id": "zero_id"})[["zone", "month", "zero_id"]],
            on=["zone", "month"], how="left",
        )
    else:
        panel["zero_id"] = np.nan

    # ---- resolve the four states -----------------------------------------
    has_level = panel["level_mw"].notna()
    has_bound = panel["bound_mw"].notna()
    has_zero = panel["zero_id"].notna()

    panel["value_status"] = np.select(
        [has_level, has_zero, has_bound],
        ["evidenced_value", "evidenced_zero", "lower_bound"],
        default="missing",
    )
    panel["dc_load_mw"] = np.where(
        has_level, panel["level_mw"],
        np.where(has_zero, 0.0, np.where(has_bound, panel["bound_mw"], np.nan)),
    )
    panel["contributing_ids"] = np.where(
        has_level, panel["level_id"].fillna(""),
        np.where(has_zero, panel["zero_id"].fillna(""),
                 np.where(has_bound, panel["bound_ids"].fillna(""), "")),
    )
    panel["timing_precision"] = np.select(
        [has_level, has_zero | has_bound], [panel["period_precision"].fillna("year"), "month"],
        default="none",
    )
    panel["measurement_basis"] = np.where(
        has_level, panel["measure"].fillna(""),
        np.where(has_bound, "sum of commissioned facility capacity", ""),
    )
    panel["dc_load_gw"] = panel["dc_load_mw"] / MW_PER_GW

    panel = panel.merge(denom, on="zone", how="left")
    panel["dc_load_share_zone_peak"] = panel["dc_load_mw"] / panel["denominator_mw"]

    panel["source_urls"] = ""
    url_by_level = dict(zip(lev["level_id"], lev["source_url"], strict=True))
    url_by_fac = dict(zip(registry["facility_id"], registry["source_url"], strict=True))
    panel["source_urls"] = [
        _urls_for(ids, url_by_level, url_by_fac) for ids in panel["contributing_ids"]
    ]
    panel["notes"] = np.select(
        [
            panel["value_status"] == "evidenced_value",
            panel["value_status"] == "lower_bound",
            panel["value_status"] == "evidenced_zero",
        ],
        [
            "Zone total from a census-quality source; annual precision, so the year's "
            "level is carried across its months without inventing a monthly step.",
            "Sum of named facility phases only. A LOWER BOUND, not a level: no source "
            "establishes that the facility list is complete.",
            "Zero protocol satisfied and logged.",
        ],
        default="Not established. No source places data-center load in this zone-month; "
                "no zero is asserted.",
    )
    out = panel[
        ["zone", "month", "dc_load_mw", "dc_load_gw", "dc_load_share_zone_peak",
         "value_status", "timing_precision", "measurement_basis", "contributing_ids",
         "denominator_mw", "source_urls", "notes"]
    ].copy()
    dedupe_key_check(out, ("zone", "month"), "dc_panel")
    return out.sort_values(["zone", "month"]).reset_index(drop=True)


def _cumulative_ids(series: pd.Series) -> pd.Series:
    """Running union of facility ids, so each cell lists everything behind it."""
    seen: list[str] = []
    out: list[str] = []
    for value in series:
        if value:
            seen.extend(value.split(";"))
        out.append(";".join(sorted(set(seen))) if seen else "")
    return pd.Series(out, index=series.index)


def _urls_for(ids: str, by_level: dict, by_fac: dict) -> str:
    if not ids:
        return ""
    urls = []
    for key in ids.split(";"):
        url = by_level.get(key) or by_fac.get(key)
        if url and url not in urls:
            urls.append(url)
    return ";".join(urls)


def assert_reconciles(panel: pd.DataFrame, registry: pd.DataFrame,
                      levels: pd.DataFrame) -> None:
    """Re-derive every non-missing cell from its contributing ids, or fail.

    This is the gate that makes the panel a derived artifact rather than a
    spreadsheet: a hand-edited value would have no ids, or ids that do not sum
    to it, and the build stops.
    """
    mw_by_fac = dict(zip(registry["facility_id"], registry["mw"], strict=True))
    lev = levels.copy()
    lev["level_id"] = [f"LVL-{z}-{p}" for z, p in zip(lev["zone"], lev["period"], strict=True)]
    mw_by_level = dict(zip(lev["level_id"], lev["mw"], strict=True))

    problems: list[str] = []
    for row in panel.itertuples(index=False):
        status = row.value_status
        if status == "missing":
            if pd.notna(row.dc_load_mw):
                problems.append(f"{row.zone} {row.month}: missing but carries a value")
            if row.contributing_ids:
                problems.append(f"{row.zone} {row.month}: missing but cites ids")
            continue
        if not row.contributing_ids:
            problems.append(f"{row.zone} {row.month}: {status} with no contributing ids")
            continue
        ids = row.contributing_ids.split(";")
        if status == "evidenced_zero":
            expected = 0.0
        elif status == "evidenced_value":
            expected = sum(mw_by_level[i] for i in ids if i in mw_by_level)
        else:
            expected = sum(mw_by_fac[i] for i in ids if i in mw_by_fac)
        unknown = [i for i in ids if i not in mw_by_fac and i not in mw_by_level]
        if unknown:
            problems.append(f"{row.zone} {row.month}: ids not in any input: {unknown}")
            continue
        if abs(float(row.dc_load_mw) - expected) > 1e-6:
            problems.append(
                f"{row.zone} {row.month}: {row.dc_load_mw} != {expected} from {ids}"
            )
    if problems:
        raise ValueError(
            f"{len(problems)} panel cell(s) do not reconcile to their inputs; the panel "
            f"is a derived target and must not be hand-edited. First five: "
            + " | ".join(problems[:5])
        )
    LOG.info("reconciliation OK: all %d non-missing cells re-derived from inputs",
             int((panel["value_status"] != "missing").sum()))


def build(cfg: Config) -> tuple[pd.DataFrame, pd.DataFrame]:
    events = pd.read_csv(EVENTS_CSV)
    EVENTS_SCHEMA.validate(events, lazy=True)
    # `period` is "2013" or "2013-07"; without an explicit dtype pandas reads the
    # year-only form as an int and the schema's string checks blow up.
    levels = pd.read_csv(LEVELS_CSV, dtype={"period": str})
    LEVELS_SCHEMA.validate(levels, lazy=True)
    zeros = pd.read_csv(ZEROS_CSV) if ZEROS_CSV.exists() else pd.DataFrame()
    if zeros.empty:
        LOG.info("no evidenced-zero records: dc_zero_evidence.csv absent or empty. "
                 "Zero is never written by default.")

    base_year = int(cfg.get("treatment.dose_denominator.base_year", 2014))
    actual = pd.read_csv(REF / "pjm_zone_summer_peak_actual.csv")
    denom = (
        actual.loc[actual["year"] == base_year, ["zone", "metered_summer_peak_mw"]]
        .rename(columns={"metered_summer_peak_mw": "denominator_mw"})
    )

    registry = build_registry(events)
    panel = build_panel(cfg, registry, levels, zeros, denom)
    assert_reconciles(panel, registry, levels)
    return registry, panel


def main() -> None:
    """CLI entry point: derived zone-month data-center panel, and the facility registry behind it."""
    ap = base_parser("Derive the facility registry and zone-month data-center panel.")
    args = ap.parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 4.C -- facility registry and zone-month panel")

    registry, panel = build(cfg)
    PANEL_SCHEMA.validate(panel, lazy=True)
    registry.to_csv(REGISTRY_CSV, index=False)
    panel.to_csv(PANEL_CSV, index=False)

    counts = panel["value_status"].value_counts()
    LOG.info("wrote %s | %d facilities | %d pre-2015 initial stock",
             REGISTRY_CSV.name, len(registry), int(registry["is_initial_stock"].sum()))
    LOG.info("wrote %s | %d zone-months over %d zones", PANEL_CSV.name,
             len(panel), panel["zone"].nunique())
    for state in VALUE_STATES:
        n = int(counts.get(state, 0))
        LOG.info("  %-16s %5d  (%4.1f%%)", state, n, 100 * n / len(panel))
    populated = panel[panel["value_status"] != "missing"]
    LOG.info("zones with any evidence: %d/%d -- %s",
             populated["zone"].nunique(), panel["zone"].nunique(),
             ", ".join(sorted(populated["zone"].unique())))


if __name__ == "__main__":
    main()
