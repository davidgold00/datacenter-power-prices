"""Treatment intensity: data-center load by zone and month.

This is the causal variable and the weakest link in the whole study, so the
module is deliberately strict about provenance.

Three pieces:

* ``LbnlQueueFetcher`` -- LBNL "Queued Up" interconnection-queue data. This is
  *generation* queue context, not the treatment itself; the generation queue
  systematically under-captures load. emp.lbl.gov serves static files but blocks
  automated requests to its HTML pages, so an automated fetch may fail; the
  documented fallback is a manual download to the configured path.

* ``DcLoadEventsLoader`` -- the curated ``data/reference/dc_load_events.csv``
  of data-center energization and interconnection-request events. **Every row
  must carry a resolvable source_url.** Rows without one are rejected, not
  imputed. An empty file is a reported gap, never a reason to invent events.

* ``build_treatment_panel`` -- turns events into the zone x month treatment
  series in both constructions required by the brief:
    (a) ``dc_load_gw_request``   cumulative MW at interconnection-request date
                                 (conservative; leads actual energization),
    (b) ``dc_load_gw_energized`` cumulative MW at in-service date (primary),
  plus the ``treatment_cohort`` / ``treated_post`` binarization used by the
  staggered difference-in-differences cross-check.

Known limits, carried into docs/data_dictionary.md and the memo's caveats:
curated event coverage is uneven across zones, announced megawattage often
differs from energized megawattage, and "energized" dates are frequently
reported at project rather than phase granularity.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd
import pandera.pandas as pa

from src.data.base import (
    ApiSession,
    BaseFetcher,
    CoverageRow,
    dedupe_key_check,
    expected_months,
)
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner

MW_PER_GW = 1000.0

EVENTS_SCHEMA = pa.DataFrameSchema(
    {
        "zone": pa.Column(str, nullable=False),
        "project_name": pa.Column(str, nullable=False),
        "event_date": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}(-\d{2})?$"), nullable=False),
        "mw": pa.Column(float, pa.Check.gt(0), nullable=False),
        "status": pa.Column(str, nullable=False),
        # Provenance is mandatory: an event we cannot point at is not evidence.
        "source_url": pa.Column(str, pa.Check.str_matches(r"^https?://\S+$"), nullable=False),
        "source_note": pa.Column(str, nullable=False),
    },
    strict=False,
    name="dc_load_events",
)

TREATMENT_SCHEMA = pa.DataFrameSchema(
    {
        "zone": pa.Column(str, nullable=False),
        "month": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        # Nullable by design: an unevidenced zone-month is missing, not zero.
        "dc_load_gw_request": pa.Column(float, pa.Check.ge(0), nullable=True),
        "dc_load_gw_energized": pa.Column(float, pa.Check.ge(0), nullable=True),
        "dc_load_gw": pa.Column(float, pa.Check.ge(0), nullable=True),
        # Null where a lower bound sits below the threshold: monotonicity
        # establishes treatment above it but cannot rule it out below.
        "treated_post": pa.Column(float, pa.Check.isin([0.0, 1.0]), nullable=True),
        "treatment_cohort": pa.Column(str, nullable=True),
        "value_status": pa.Column(
            str,
            pa.Check.isin(["evidenced_value", "lower_bound", "evidenced_zero", "missing"]),
            nullable=False,
        ),
        "n_events_cumulative": pa.Column(int, pa.Check.ge(0), nullable=False),
    },
    strict=False,
    unique=["zone", "month"],
    name="treatment_panel",
)

# Columns the curated builder adds on top of TREATMENT_SCHEMA. All nullable: the
# realized lower bound and share exist only where evidence does, and the
# forecast dose exists only for PJM zones inside the vintage archive.
CURATED_TREATMENT_SCHEMA = pa.DataFrameSchema(
    {
        **TREATMENT_SCHEMA.columns,
        "dc_load_gw_lower_bound": pa.Column(float, pa.Check.ge(0), nullable=True),
        "dc_load_share_zone_peak": pa.Column(float, pa.Check.ge(0), nullable=True),
        "forecast_dose_gw": pa.Column(float, nullable=True),
        "forecast_dose_gw_from2021": pa.Column(float, nullable=True),
        "forecast_dose_share_from2015": pa.Column(float, nullable=True),
        "forecast_dose_share_from2021": pa.Column(float, nullable=True),
        "forecast_revision_mw": pa.Column(float, nullable=True),
        "forecast_vintage_year": pa.Column("Int64", nullable=True),
    },
    strict=False,
    unique=["zone", "month"],
    name="treatment_panel_curated",
)

CURATED_PANEL_CSV = REPO_ROOT / "data/reference/dc_zone_month_panel.csv"
FORECAST_DOSE_CSV = REPO_ROOT / "data/reference/pjm_forecast_dose_panel.csv"


class ManualDownloadRequired(RuntimeError):
    """A source blocks automated retrieval and must be fetched by hand."""


# ---------------------------------------------------------------------------
# LBNL interconnection queue (generation context)
# ---------------------------------------------------------------------------


class LbnlQueueFetcher(BaseFetcher):
    """LBNL 'Queued Up' interconnection-queue workbook."""

    SOURCE_NAME = "treatment_data"
    TABLE_NAME = "lbnl_queue"
    SCHEMA = None
    VALUE_COLUMN = "mw"
    UNIT_COLUMN = "region"
    UNIT_KIND = "ISO/region"
    TIME_COLUMN = ""

    def __init__(self, cfg: Config) -> None:
        super().__init__(cfg)
        self.spec = cfg.get("data.treatment_data.lbnl", {})

    @property
    def local_file(self) -> Path:
        p = REPO_ROOT / self.spec.get("local_file", "data/raw/treatment/lbnl_queues_latest.xlsx")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def fetch(self, refresh: bool = False) -> list[Path]:
        if self.local_file.exists() and not refresh:
            self.log_fetch(params={"file": self.local_file.name}, rows=0, duration_s=0.0,
                           cache_hit=True, chunk="lbnl_queue")
            return [self.local_file]

        session = ApiSession.from_config(self.cfg, "lbnl", min_interval_s=1.0)
        for url in self.spec.get("file_urls", []) or []:
            t0 = time.monotonic()
            try:
                resp = session.get(url)
            except Exception as exc:  # noqa: BLE001 -- try the next candidate URL
                self.log.debug("LBNL %s: %s", url, exc)
                continue
            if resp.content.startswith(b"PK"):
                self.local_file.write_bytes(resp.content)
                self.log_fetch(params={"url": url}, rows=0, duration_s=time.monotonic() - t0,
                               cache_hit=False, chunk="lbnl_queue")
                return [self.local_file]

        raise ManualDownloadRequired(
            "LBNL 'Queued Up' data file could not be fetched automatically "
            f"(emp.lbl.gov blocks automated page requests). Download it from "
            f"{self.spec.get('page_url')} and save it to {self.local_file}. "
            "Static file URLs under emp.lbl.gov/sites/default/files/ do work once known -- "
            "add the exact URL to data.treatment_data.lbnl.file_urls to automate it."
        )

    def _read_cached(self) -> pd.DataFrame:
        if not self.local_file.exists():
            raise FileNotFoundError(f"{self.local_file} not present; see fetch() instructions")
        xl = pd.ExcelFile(self.local_file)
        sheet = next((s for s in xl.sheet_names if "data" in s.lower()), xl.sheet_names[0])
        return pd.read_excel(self.local_file, sheet_name=sheet)

    def coverage(self) -> CoverageRow:
        if not self.local_file.exists():
            return CoverageRow(
                source=self.SOURCE_NAME, table=self.TABLE_NAME, rows=0, date_min="", date_max="",
                n_units=0, unit_kind=self.UNIT_KIND, pct_missing_key=100.0,
                key_column=self.VALUE_COLUMN, fetch_timestamp="",
                flags="PENDING MANUAL DOWNLOAD",
                notes=f"emp.lbl.gov blocks automated fetch; save the workbook to {self.local_file}",
            )
        df = self._read_cached()
        return self.coverage_from(df, notes=f"local file {self.local_file.name}")


# ---------------------------------------------------------------------------
# PJM large-load (data-center) forecast -- Table B-9b
# ---------------------------------------------------------------------------


LARGE_LOAD_SCHEMA = pa.DataFrameSchema(
    {
        "zone": pa.Column(str, nullable=False),
        "month": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "large_load_mw": pa.Column(float, pa.Check.ge(0), nullable=False),
        "large_load_gw": pa.Column(float, pa.Check.ge(0), nullable=False),
        "vintage": pa.Column(int, pa.Check.in_range(2015, 2100), nullable=False),
        "series_kind": pa.Column(str, pa.Check.isin(["forecast"]), nullable=False),
        "source_url": pa.Column(str, pa.Check.str_matches(r"^https?://\S+$"), nullable=False),
    },
    strict=False,
    unique=["zone", "month", "vintage"],
    name="pjm_large_load_forecast",
)


class PjmLargeLoadForecast(BaseFetcher):
    """PJM Table B-9b large-load adjustments by zone x month, in MW.

    This is PJM's own quantification of data-center-driven load, published at
    exactly the zone granularity the panel needs. The essential caveat, repeated
    everywhere it is used: **it is a forward forecast, not realized history.**
    The current vintage begins in its own forecast year, so it does not cover the
    historical panel window and cannot serve as the realized-load treatment.

    It is nonetheless the causally relevant load measure for the capacity
    outcome, because RPM auctions procure against PJM's forecast rather than
    against realized load.
    """

    SOURCE_NAME = "treatment_data"
    TABLE_NAME = "pjm_large_load_forecast"
    SCHEMA = LARGE_LOAD_SCHEMA
    KEY_COLUMNS = ("zone", "month", "vintage")
    VALUE_COLUMN = "large_load_mw"
    TIME_COLUMN = "month"
    UNIT_COLUMN = "zone"
    UNIT_KIND = "PJM zone"

    def __init__(self, cfg: Config) -> None:
        super().__init__(cfg)
        self.spec = cfg.get("data.treatment_data.pjm_large_load", {})
        self.aliases = {str(k): str(v) for k, v in (self.spec.get("zone_aliases") or {}).items()}
        self.excluded = {str(z) for z in (self.spec.get("exclude_zones") or [])}

    @property
    def raw_dir(self) -> Path:
        p = REPO_ROOT / self.spec.get("raw_dir", "data/raw/treatment/pjm_forecast")
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def output_path(self) -> Path:
        p = REPO_ROOT / self.spec.get("output", "data/reference/pjm_large_load_forecast.csv")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def fetch(self, refresh: bool = False) -> list[Path]:
        session = ApiSession.from_config(self.cfg, "pjm_forecast", min_interval_s=0.5)
        paths: list[Path] = []
        targets = [
            (self.spec.get("monthly_url"), "total-monthly-load-adjustments.xlsx"),
            (self.spec.get("breakdown_url"), "total-load-adjustments-breakdown.xlsx"),
        ]
        template = self.spec.get("prior_vintage_url")
        for year in self.spec.get("prior_vintages", []) or []:
            if template:
                targets.append((template.format(year=year), f"{year}-load-report-data.xlsx"))

        for url, name in targets:
            if not url:
                continue
            dest = self.raw_dir / name
            if dest.exists() and not refresh:
                self.log_fetch(params={"file": name}, rows=0, duration_s=0.0,
                               cache_hit=True, chunk=name)
                paths.append(dest)
                continue
            t0 = time.monotonic()
            try:
                resp = session.get(url)
            except Exception as exc:  # noqa: BLE001 -- record the gap, keep going
                self.log.warning("PJM forecast %s unavailable: %s", name, exc)
                continue
            if not resp.content.startswith(b"PK"):
                self.log.warning("PJM forecast %s did not return a workbook", name)
                continue
            dest.write_bytes(resp.content)
            self.log_fetch(params={"url": url}, rows=0, duration_s=time.monotonic() - t0,
                           cache_hit=False, chunk=name)
            paths.append(dest)
        return paths

    def build(self) -> pd.DataFrame:
        path = self.raw_dir / "total-monthly-load-adjustments.xlsx"
        if not path.exists():
            raise FileNotFoundError(
                f"{path} not present. Run: python -m src.data.treatment --refresh"
            )
        raw = pd.read_excel(path, sheet_name=self.spec["monthly_sheet"], header=None)

        header_idx = next(
            (i for i in range(len(raw)) if str(raw.iloc[i, 0]).strip().lower() == "zone"), None
        )
        if header_idx is None:
            raise ValueError(f"no 'zone' header row found in {path.name}")
        header = raw.iloc[header_idx]
        body = raw.iloc[header_idx + 1:].copy()
        body.columns = header

        year_cols = {
            c: int(float(c)) for c in body.columns
            if str(c) not in ("zone", "month") and str(float(c)).replace(".0", "").isdigit()
        }
        long = body.melt(
            id_vars=[header.iloc[0], header.iloc[1]],
            value_vars=list(year_cols),
            var_name="year", value_name="large_load_mw",
        ).rename(columns={header.iloc[0]: "zone_raw", header.iloc[1]: "month_num"})

        long["zone"] = long["zone_raw"].astype(str).str.strip()
        long["zone"] = long["zone"].map(lambda z: self.aliases.get(z, z))
        known = set(self.cfg.get("markets.pjm_zones", []))
        dropped = sorted(set(long["zone"]) - known)
        if dropped:
            unexpected = [z for z in dropped if z not in self.excluded]
            self.log.info("large-load zones not in the analysis panel: %s", dropped)
            if unexpected:
                self.log.warning("unmapped large-load zone labels: %s", unexpected)
        long = long[long["zone"].isin(known)]

        long["year"] = long["year"].map(year_cols)
        long["month_num"] = pd.to_numeric(long["month_num"], errors="coerce")
        long = long.dropna(subset=["year", "month_num"])
        long["month"] = (
            long["year"].astype(int).astype(str)
            + "-" + long["month_num"].astype(int).astype(str).str.zfill(2)
        )
        long["large_load_mw"] = pd.to_numeric(long["large_load_mw"], errors="coerce").fillna(0.0)
        long["large_load_gw"] = long["large_load_mw"] / MW_PER_GW
        long["vintage"] = int(self.spec.get("vintage", 0))
        long["series_kind"] = "forecast"
        long["source_url"] = self.spec.get("monthly_url", "")

        out = long[["zone", "month", "large_load_mw", "large_load_gw", "vintage",
                    "series_kind", "source_url"]].sort_values(["zone", "month"])
        dedupe_key_check(out, self.KEY_COLUMNS, "treatment/pjm_large_load")
        return out.reset_index(drop=True)

    def write(self, df: pd.DataFrame) -> Path:
        df.to_csv(self.output_path, index=False)
        self.log.info("wrote %s (%d rows, %d zones, %s..%s)", self.output_path, len(df),
                      df["zone"].nunique(), df["month"].min(), df["month"].max())
        return self.output_path

    def _read_cached(self) -> pd.DataFrame:
        if not self.output_path.exists():
            raise FileNotFoundError(
                f"{self.output_path} not built. Run: python -m src.data.treatment"
            )
        return pd.read_csv(self.output_path)

    def coverage(self) -> CoverageRow:
        try:
            df = self.load()
        except FileNotFoundError as exc:
            return CoverageRow(
                source=self.SOURCE_NAME, table=self.TABLE_NAME, rows=0, date_min="", date_max="",
                n_units=0, unit_kind=self.UNIT_KIND, pct_missing_key=100.0,
                key_column=self.VALUE_COLUMN, fetch_timestamp="", flags="NOT BUILT",
                notes=str(exc)[:200],
            )
        panel_end = str(self.cfg.get("data.window.end"))
        overlap = df[df["month"] <= panel_end]["month"].nunique()
        return self.coverage_from(
            df,
            flags="FORECAST ONLY -- NOT REALIZED LOAD",
            notes=f"PJM Table B-9b forward forecast; only {overlap} month(s) overlap the panel "
                  f"window ending {panel_end}. Not usable as the realized-load treatment.",
        )


# ---------------------------------------------------------------------------
# Curated data-center load events
# ---------------------------------------------------------------------------


class DcLoadEventsLoader(BaseFetcher):
    """The curated, fully cited data-center load event table."""

    SOURCE_NAME = "treatment_data"
    TABLE_NAME = "dc_load_events"
    SCHEMA = EVENTS_SCHEMA
    KEY_COLUMNS = ("zone", "project_name", "event_date", "status")
    VALUE_COLUMN = "mw"
    TIME_COLUMN = "event_date"
    UNIT_COLUMN = "zone"
    UNIT_KIND = "PJM zone"

    def __init__(self, cfg: Config) -> None:
        super().__init__(cfg)
        self.spec = cfg.get("data.treatment_data", {})

    @property
    def events_path(self) -> Path:
        p = REPO_ROOT / self.spec.get("events_csv", "data/reference/dc_load_events.csv")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def ensure_template(self) -> Path:
        """Create the header-only file so its schema is explicit before curation."""
        if not self.events_path.exists():
            cols = self.spec.get("required_event_columns", list(EVENTS_SCHEMA.columns))
            pd.DataFrame(columns=cols).to_csv(self.events_path, index=False)
            self.log.warning("created empty %s -- curate it before estimating treatment effects",
                             self.events_path)
        return self.events_path

    def fetch(self, refresh: bool = False) -> list[Path]:
        return [self.ensure_template()]

    def _read_cached(self) -> pd.DataFrame:
        self.ensure_template()
        df = pd.read_csv(self.events_path, dtype=str)
        if df.empty:
            return pd.DataFrame(columns=list(EVENTS_SCHEMA.columns))
        df["mw"] = pd.to_numeric(df["mw"], errors="coerce")
        bad = df[df["source_url"].isna() | ~df["source_url"].astype(str).str.match(r"^https?://")]
        if len(bad):
            raise ValueError(
                f"{len(bad)} row(s) in {self.events_path} have no resolvable source_url. "
                f"Every treatment event must be traceable:\n{bad.head().to_string()}"
            )
        zones = set(self.cfg.get("markets.pjm_zones", []))
        unknown = set(df["zone"]) - zones
        if unknown:
            raise ValueError(f"{self.events_path} references unknown zones: {sorted(unknown)}")
        return df

    def load(self, validate: bool = True) -> pd.DataFrame:
        df = self._read_cached()
        if df.empty:
            self.log.warning("%s is empty -- treatment intensity is UNAVAILABLE", self.events_path)
            return df
        return super().load(validate=validate)

    def coverage(self) -> CoverageRow:
        df = self._read_cached()
        if df.empty:
            return CoverageRow(
                source=self.SOURCE_NAME, table=self.TABLE_NAME, rows=0, date_min="", date_max="",
                n_units=0, unit_kind=self.UNIT_KIND, pct_missing_key=100.0,
                key_column=self.VALUE_COLUMN, fetch_timestamp="",
                flags="EMPTY -- TREATMENT UNAVAILABLE",
                notes="no curated data-center load events; none fabricated. "
                      "Phase 3 cannot construct the treatment variable until this is populated.",
            )
        zones = self.cfg.get("markets.pjm_zones", [])
        covered = df["zone"].nunique()
        flags = "" if covered >= len(zones) else f"THIN COVERAGE: {covered}/{len(zones)} zones"
        return self.coverage_from(df, flags=flags)


# ---------------------------------------------------------------------------
# Treatment panel construction
# ---------------------------------------------------------------------------


def build_treatment_panel(cfg: Config, events: pd.DataFrame) -> pd.DataFrame:
    """Zone x month cumulative data-center load, both variants plus the binary.

    Cumulative capacity is a step function, so months with no event inherit the
    running total. That is only true *after* a zone's evidence begins, and only
    up to the completeness of the underlying census -- two limits this function
    is built around, because getting them wrong fabricates the control group.

    A cumulative sum over curated events silently asserts a zero increment in
    every month with no event. Where the event census is a partial inventory of
    named facilities (the usual case), the running total is a **lower bound** on
    zonal load, not its value; where a zone has no events at all, the honest
    value is *missing*, not zero. Filling the grid with zeros would manufacture
    a clean untreated comparison group out of the absence of research, which is
    the single most damaging error available to this study. So every cell
    carries a ``value_status`` drawn from four mutually exclusive states:

    ``evidenced_value``
        A census-quality source reports total zonal data-center load directly.
    ``lower_bound``
        Named facilities sum to at least this much; the remainder is unknown.
    ``evidenced_zero``
        A source affirmatively establishes no data-center load. Zero is a
        substantive empirical claim and needs its own evidence.
    ``missing``
        Not established. The default, and never silently upgraded.

    ``lower_bound`` is not merely "missing with extra steps": because zonal load
    is monotone in the facilities that make it up, a bound *above* the treatment
    threshold establishes treatment, so those cells are analytically usable for
    partial-identification bounds. A bound *below* the threshold establishes
    nothing, which is why ``treated_post`` is nullable here.
    """
    zones = list(cfg.get("markets.pjm_zones", []))
    months = expected_months(cfg)
    grid = pd.MultiIndex.from_product([zones, months.astype(str)], names=["zone", "month"])
    panel = pd.DataFrame(index=grid).reset_index()

    status_groups = cfg.get("data.treatment_data.statuses", {}) or {}
    requested = {s.lower() for s in status_groups.get("requested", [])}
    energized = {s.lower() for s in status_groups.get("energized", [])}

    def cumulative(mask_statuses: set[str], colname: str) -> pd.DataFrame:
        if events.empty:
            return pd.DataFrame({"zone": [], "month": [], colname: [], f"_n_{colname}": []})
        sub = events[events["status"].str.lower().isin(mask_statuses)].copy()
        if sub.empty:
            return pd.DataFrame({"zone": [], "month": [], colname: [], f"_n_{colname}": []})
        sub["month"] = pd.to_datetime(sub["event_date"], errors="coerce").dt.to_period("M").astype(str)
        agg = sub.groupby(["zone", "month"], as_index=False).agg(
            mw=("mw", "sum"), n=("mw", "size")
        )
        return agg.rename(columns={"mw": colname, "n": f"_n_{colname}"})

    for statuses, col in ((requested, "dc_load_gw_request"), (energized, "dc_load_gw_energized")):
        agg = cumulative(statuses, col)
        panel = panel.merge(agg, on=["zone", "month"], how="left")
        panel[f"_n_{col}"] = panel.get(f"_n_{col}", pd.Series(0, index=panel.index)).fillna(0)
        panel = panel.sort_values(["zone", "month"])
        # Zero-fill only *within* a zone's evidenced span: after the first event a
        # month with no event genuinely adds nothing, but before it we have no
        # evidence either way. Zones with no events keep an all-NaN column.
        increments = panel[col]
        seen = increments.notna().groupby(panel["zone"]).cummax()
        panel[col] = increments.where(~seen.astype(bool) | increments.notna(), 0.0)
        panel[col] = panel.groupby("zone")[col].cumsum() / MW_PER_GW
        panel[col] = panel[col].where(seen.astype(bool))
        panel[f"_n_{col}"] = panel.groupby("zone")[f"_n_{col}"].cumsum()

    variants = cfg.get("treatment.variants", {})
    primary_key = cfg.get("treatment.primary_variant", "energized_based")
    primary_col = variants.get(primary_key, "dc_load_gw_energized")
    panel["dc_load_gw"] = panel[primary_col]
    panel["n_events_cumulative"] = panel["_n_dc_load_gw_energized"].astype(int)

    # Which zones have a census-quality basis, and so earn ``evidenced_value``
    # rather than ``lower_bound``. Absent an explicit declaration every curated
    # event is treated as one named facility among an unknown number.
    census_zones = {
        str(z).upper() for z in (cfg.get("treatment.census_quality_zones", []) or [])
    }
    zero_zones = {
        str(z).upper() for z in (cfg.get("treatment.evidenced_zero_zones", []) or [])
    }
    observed = panel["dc_load_gw"].notna()
    zone_upper = panel["zone"].str.upper()
    panel["value_status"] = np.where(
        observed & zone_upper.isin(census_zones), "evidenced_value",
        np.where(
            observed, "lower_bound",
            np.where(zone_upper.isin(zero_zones), "evidenced_zero", "missing"),
        ),
    )
    # An evidenced zero is a value, so it belongs in the numeric column too.
    panel.loc[panel["value_status"] == "evidenced_zero", ["dc_load_gw"]] = 0.0

    threshold = float(cfg.get("treatment.threshold_gw", 1.0))
    over = panel["dc_load_gw"] >= threshold
    cohort = (
        panel.loc[over].groupby("zone")["month"].min().rename("treatment_cohort").reset_index()
    )
    panel = panel.merge(cohort, on="zone", how="left")
    crossed = panel["treatment_cohort"].notna() & (
        panel["month"] >= panel["treatment_cohort"].fillna("9999-99")
    )
    # Monotonicity buys us a one-sided conclusion and no more: at or above the
    # threshold the zone is treated whatever the unobserved remainder adds, but
    # below it a lower bound cannot rule treatment out.
    undetermined = (panel["value_status"] == "lower_bound") & ~crossed
    panel["treated_post"] = np.where(crossed, 1.0, np.where(undetermined, np.nan, 0.0))
    panel.loc[panel["value_status"] == "missing", "treated_post"] = np.nan

    panel = panel.drop(columns=[c for c in panel.columns if c.startswith("_n_")])
    dedupe_key_check(panel, ("zone", "month"), "treatment/panel")
    return panel.sort_values(["zone", "month"]).reset_index(drop=True)


def build_treatment_panel_from_curated(cfg: Config) -> pd.DataFrame:
    """Zone x month treatment from the reconciliation-gated curated panels.

    Supersedes the events-only construction whenever the two curated inputs exist:

    * ``data/reference/dc_zone_month_panel.csv`` (``make dc-panel``) -- realized
      data-center load, derived from census-quality zone observations (PJM's own
      "Historical July Peak" of data-center load, four zones) plus named facility
      events (lower bounds). Every non-missing cell reconciles to a cited input row.
    * ``data/reference/pjm_forecast_dose_panel.csv`` (``make forecast-dose``) -- the
      anticipatory dose: cumulative like-for-like revisions to PJM's three-year-
      ahead zonal peak forecast, all twenty zones, stepped at publication month.

    Encoding rules, each argued in docs/decisions.md and docs/qa_report.md:

    * ``dc_load_gw`` carries **evidenced values only** -- the July coincident peaks.
      A July peak is not a monthly level (QA 5.5), so the other eleven months stay
      missing rather than inherit it. Lower bounds from named facilities go to
      ``dc_load_gw_lower_bound``; putting a 30 MW facility sum in the same column
      as a 3,000 MW zone total would invent within-zone swings that are pure
      measurement artefacts.
    * The binary cohort (S2) is the first month either an evidenced value or a
      lower bound reaches ``treatment.threshold_gw`` -- a bound above the line
      establishes treatment whatever the unfound remainder adds (A6).
    * ``treated_post`` is 0 only where an evidenced value sits below the threshold;
      a lower bound below it, or a missing cell, leaves treatment undetermined.
    * The forecast dose is carried in GW (so coefficients read per GW, like the
      realized dose) and as a share of the fixed 2014 zone peak. The 2015 baseline
      is primary because it is the one pre-registered in the builder before any
      outcome was examined; the 2021 baseline rides alongside as the sensitivity.
    """
    if not CURATED_PANEL_CSV.exists() or not FORECAST_DOSE_CSV.exists():
        raise FileNotFoundError(
            f"curated treatment inputs missing ({CURATED_PANEL_CSV.name}, "
            f"{FORECAST_DOSE_CSV.name}); run `make treatment` first"
        )
    zones = list(cfg.get("markets.pjm_zones", []))
    months = expected_months(cfg).astype(str)
    grid = pd.MultiIndex.from_product([zones, months], names=["zone", "month"])
    panel = pd.DataFrame(index=grid).reset_index()

    realized = pd.read_csv(CURATED_PANEL_CSV, dtype={"month": str})
    realized = realized[realized["zone"].isin(zones)]
    dedupe_key_check(realized, ("zone", "month"), "treatment/curated_realized")
    evidenced = realized["value_status"].eq("evidenced_value")
    bound = realized["value_status"].eq("lower_bound")
    realized = realized.assign(
        dc_load_gw_energized=realized["dc_load_gw"].where(evidenced),
        dc_load_gw_lower_bound=realized["dc_load_gw"].where(bound),
        dc_load_share_zone_peak=realized["dc_load_share_zone_peak"].where(evidenced),
        n_events_cumulative=realized["contributing_ids"].fillna("").map(
            lambda s: sum(1 for i in str(s).split(";") if i and not i.startswith("LVL-"))
        ),
    )
    keep = [
        "zone", "month", "dc_load_gw_energized", "dc_load_gw_lower_bound",
        "dc_load_share_zone_peak", "value_status", "n_events_cumulative",
    ]
    panel = panel.merge(realized[keep], on=["zone", "month"], how="left")
    panel["value_status"] = panel["value_status"].fillna("missing")
    panel["n_events_cumulative"] = panel["n_events_cumulative"].fillna(0).astype(int)
    # No interconnection-request events have been curated; the column stays so the
    # schema (and the request-vs-energized sensitivity) is explicit about that.
    panel["dc_load_gw_request"] = np.nan
    panel["dc_load_gw"] = panel["dc_load_gw_energized"]

    threshold = float(cfg.get("treatment.threshold_gw", 1.0))
    over = (panel["dc_load_gw_energized"] >= threshold) | (
        panel["dc_load_gw_lower_bound"] >= threshold
    )
    panel = panel.sort_values(["zone", "month"])
    cohort = panel.loc[over].groupby("zone")["month"].min().rename("treatment_cohort")
    panel = panel.merge(cohort.reset_index(), on="zone", how="left")
    crossed = panel["treatment_cohort"].notna() & (
        panel["month"] >= panel["treatment_cohort"].fillna("9999-99")
    )
    established_zero = panel["value_status"].eq("evidenced_value") & ~crossed
    panel["treated_post"] = np.where(
        crossed, 1.0, np.where(established_zero, 0.0, np.nan)
    )

    forecast = pd.read_csv(FORECAST_DOSE_CSV, dtype={"month": str})
    forecast = forecast[forecast["zone"].isin(zones)]
    dedupe_key_check(forecast, ("zone", "month"), "treatment/forecast_dose")
    forecast = forecast.assign(
        forecast_dose_gw=forecast["forecast_dose_mw_from2015"] / MW_PER_GW,
        forecast_dose_gw_from2021=forecast["forecast_dose_mw_from2021"] / MW_PER_GW,
        forecast_vintage_year=forecast["vintage_year"].astype("Int64"),
    )
    panel = panel.merge(
        forecast[
            ["zone", "month", "forecast_dose_gw", "forecast_dose_gw_from2021",
             "forecast_dose_share_from2015", "forecast_dose_share_from2021",
             "forecast_revision_mw", "forecast_vintage_year"]
        ],
        on=["zone", "month"], how="left",
    )
    dedupe_key_check(panel, ("zone", "month"), "treatment/panel")
    return panel.sort_values(["zone", "month"]).reset_index(drop=True)


def main() -> None:
    """CLI entry point: treatment intensity: data-center load by zone and month."""
    ap = base_parser("Build data-center treatment intensity by zone and month.")
    ap.add_argument("--refresh", action="store_true", help="re-attempt remote downloads")
    args = ap.parse_args()
    cfg = load_config(args.config)

    events_loader = DcLoadEventsLoader(cfg)
    banner(events_loader.log, "PHASE 2.4 -- treatment intensity")

    lbnl = LbnlQueueFetcher(cfg)
    try:
        lbnl.fetch(refresh=args.refresh)
        lbnl.log.info("LBNL queue rows: %d", len(lbnl.load(validate=False)))
    except (ManualDownloadRequired, FileNotFoundError) as exc:
        lbnl.log.warning("LBNL queue PENDING: %s", exc)

    large = PjmLargeLoadForecast(cfg)
    try:
        large.fetch(refresh=args.refresh)
        ll = large.build()
        large.write(ll)
        LARGE_LOAD_SCHEMA.validate(ll, lazy=True)
        panel_end = str(cfg.get("data.window.end"))
        overlap = ll[ll["month"] <= panel_end]
        large.log.warning(
            "PJM large-load is a FORECAST (%s..%s); only %d month(s) fall inside the "
            "panel window ending %s, so it cannot serve as the realized-load treatment",
            ll["month"].min(), ll["month"].max(), overlap["month"].nunique(), panel_end,
        )
    except (FileNotFoundError, ValueError) as exc:
        large.log.warning("PJM large-load forecast unavailable: %s", exc)

    events = events_loader.load()
    if events.empty:
        events_loader.log.error(
            "TREATMENT UNAVAILABLE: %s holds no cited events. "
            "No treatment series was fabricated; the gap is recorded in the coverage report.",
            events_loader.events_path,
        )
    if CURATED_PANEL_CSV.exists() and FORECAST_DOSE_CSV.exists():
        panel = build_treatment_panel_from_curated(cfg)
        CURATED_TREATMENT_SCHEMA.validate(panel, lazy=True)
        basis = f"curated panels ({CURATED_PANEL_CSV.name} + {FORECAST_DOSE_CSV.name})"
    else:
        events_loader.log.warning(
            "curated zone-month panels not found; falling back to the events-only "
            "construction, which yields lower bounds at best. Run `make treatment`."
        )
        panel = build_treatment_panel(cfg, events)
        TREATMENT_SCHEMA.validate(panel, lazy=True)
        basis = f"events only ({events_loader.events_path.name})"

    out = REPO_ROOT / "data/processed/treatment_panel.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(out, index=False)
    status = panel["value_status"].value_counts()
    events_loader.log.info(
        "wrote %s from %s | zones=%d months=%d treated_zones=%d max_dc_load_gw=%.3f | "
        "evidenced=%d lower_bound=%d missing=%d",
        out, basis, panel["zone"].nunique(), panel["month"].nunique(),
        int(panel.groupby("zone")["treated_post"].max().fillna(0).sum()),
        float(panel["dc_load_gw"].max()) if panel["dc_load_gw"].notna().any() else float("nan"),
        int(status.get("evidenced_value", 0)), int(status.get("lower_bound", 0)),
        int(status.get("missing", 0)),
    )


if __name__ == "__main__":
    main()
