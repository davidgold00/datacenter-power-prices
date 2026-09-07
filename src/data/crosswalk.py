"""Zone crosswalk: the join key for the entire panel.

Every other source keys to ``data/reference/zone_crosswalk.csv``. One row per
(analysis unit x state), so a zone spanning several states appears several
times with population weights that sum to one.

How the weights are built -- and why
------------------------------------
A PJM transmission zone is a set of incumbent wires utilities, not a political
boundary, so state-level series (retail price, degree days) must be allocated to
zones by *how much of the zone lives in each state*. We derive that from data
rather than assertion:

1.  EIA-861 ``Service_Territory`` gives, for each utility, the counties it
    serves. Competitive retail suppliers are excluded -- they report customers in
    PJM states but own no territory, so counting them would double-count people.
2.  Census county population estimates supply the numerator.
3.  ``pop_weight`` = zone population in a state / zone population overall.

Two known limitations, carried into the data dictionary rather than smoothed
over: EIA-861 reports service territory at whole-county granularity even where a
utility serves only part of a county, and the county footprint is a single
vintage held fixed across the 2015-2026 panel.

Vintage choice: EIA-861 2023 is the newest year in which FirstEnergy's four
Pennsylvania operating companies still report separately. They were merged into
a single EIA utility in 2024, which would collapse the METED, PENELEC, ATSI, and
APS zone boundaries.
"""

from __future__ import annotations

import io
import re
import time
import zipfile
from pathlib import Path
from typing import Any

import pandas as pd
import pandera.pandas as pa

from src.data.base import BaseFetcher, ApiSession, is_cached, write_raw
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner

STATE_ABBR = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
    "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "District of Columbia": "DC",
    "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL",
    "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA",
    "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI",
    "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT",
    "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ",
    "New Mexico": "NM", "New York": "NY", "North Carolina": "NC", "North Dakota": "ND",
    "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA",
    "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN",
    "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA",
    "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
}

CENSUS_DIVISION_NAMES = {
    1: "New England", 2: "Middle Atlantic", 3: "East North Central",
    4: "West North Central", 5: "South Atlantic", 6: "East South Central",
    7: "West South Central", 8: "Mountain", 9: "Pacific",
}

_COUNTY_SUFFIX = re.compile(
    r"\s+(county|parish|borough|census area|city and borough|municipality)$", re.I
)

CROSSWALK_SCHEMA = pa.DataFrameSchema(
    {
        "unit": pa.Column(str, nullable=False),
        "unit_name": pa.Column(str, nullable=False),
        "unit_kind": pa.Column(str, pa.Check.isin(["pjm_zone", "donor_ba"]), nullable=False),
        "eia_ba_code": pa.Column(str, nullable=False),
        "eia_subba_code": pa.Column(str, nullable=True),
        "state": pa.Column(str, pa.Check.str_length(2, 2), nullable=False),
        "state_fips": pa.Column(str, pa.Check.str_length(2, 2), nullable=False),
        "noaa_location_id": pa.Column(str, pa.Check.str_startswith("FIPS:"), nullable=False),
        "census_division": pa.Column(int, pa.Check.in_range(1, 9), nullable=False),
        "census_division_name": pa.Column(str, nullable=False),
        "population": pa.Column(float, pa.Check.ge(0), nullable=False),
        "residential_customers": pa.Column(float, pa.Check.ge(0), nullable=False),
        "pop_weight": pa.Column(float, pa.Check.in_range(0.0, 1.0), nullable=False),
        "weight_customers": pa.Column(float, pa.Check.in_range(0.0, 1.0), nullable=False),
        "weight_county_pop": pa.Column(float, pa.Check.in_range(0.0, 1.0), nullable=False),
        "n_counties": pa.Column(int, pa.Check.ge(0), nullable=False),
        "n_utilities": pa.Column(int, pa.Check.gt(0), nullable=False),
        "donor_flag": pa.Column(int, pa.Check.isin([0, 1]), nullable=False),
        "weight_basis": pa.Column(str, nullable=False),
        "weight_source": pa.Column(str, nullable=False),
    },
    strict=False,
    unique=["unit", "state"],
    name="zone_crosswalk",
)


def _norm_county(state: str, name: Any) -> str:
    """Canonical county key. EIA-861 drops hyphens and accents; Census keeps them.

    Virginia's independent cities share names with surrounding counties, so the
    'city' marker is preserved there and only there.
    """
    raw = str(name).strip()
    s = raw.lower().replace("&", " and ").replace(".", "").replace("'", "").replace("-", " ")
    s = (
        s.replace("ñ", "n").replace("á", "a").replace("é", "e")
        .replace("í", "i").replace("ó", "o").replace("ú", "u")
    )
    s = re.sub(r"\bst\b", "saint", s)
    is_va_city = state == "VA" and re.search(r"\bcity$", s) is not None
    s = _COUNTY_SUFFIX.sub("", s)
    if is_va_city and not s.endswith(" city"):
        s = s + " city"
    elif not is_va_city:
        s = re.sub(r"\s+city$", "", s)
    return re.sub(r"\s+", " ", s).strip()


class CrosswalkBuilder(BaseFetcher):
    """Builds data/reference/zone_crosswalk.csv from EIA-861 + Census."""

    SOURCE_NAME = "crosswalk"
    TABLE_NAME = "zone_crosswalk"
    SCHEMA = CROSSWALK_SCHEMA
    KEY_COLUMNS = ("unit", "state")
    VALUE_COLUMN = "pop_weight"
    TIME_COLUMN = ""
    UNIT_COLUMN = "unit"
    UNIT_KIND = "zone/BA"

    def __init__(self, cfg: Config) -> None:
        super().__init__(cfg)
        self.xw = cfg.get("data.crosswalk", {})
        self.vintage = int(self.xw["eia861"]["vintage"])
        self.unmatched_counties: pd.DataFrame = pd.DataFrame()
        self.fallback_rows = 0
        self.dropped_states: list[dict[str, str]] = []

    @property
    def raw_dir(self) -> Path:
        p = REPO_ROOT / self.xw.get("raw_dir", "data/raw/crosswalk")
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def output_path(self) -> Path:
        p = REPO_ROOT / self.xw.get("output", "data/reference/zone_crosswalk.csv")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    # -- fetch ------------------------------------------------------------
    def fetch(self, refresh: bool = False) -> list[Path]:
        """Download the EIA-861 vintage zip and both Census county vintages."""
        session = ApiSession.from_config(self.cfg, "crosswalk")
        paths: list[Path] = []

        zip_path = self.raw_dir / f"f861{self.vintage}.zip"
        if refresh or not zip_path.exists():
            t0 = time.monotonic()
            url = self.xw["eia861"]["archive_url"].format(year=self.vintage)
            resp = session.get(url)
            if not resp.content.startswith(b"PK"):
                url = self.xw["eia861"]["current_url"].format(year=self.vintage)
                resp = session.get(url)
            if not resp.content.startswith(b"PK"):
                raise RuntimeError(f"EIA-861 {self.vintage} did not return a zip archive: {url}")
            zip_path.write_bytes(resp.content)
            with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                zf.extractall(self.raw_dir / f"eia861_{self.vintage}")
            self.log_fetch(params={"url": url}, rows=0, duration_s=time.monotonic() - t0,
                           cache_hit=False, chunk=f"eia861_{self.vintage}")
        else:
            self.log_fetch(params={"vintage": self.vintage}, rows=0, duration_s=0.0,
                           cache_hit=True, chunk=f"eia861_{self.vintage}")
        paths.append(zip_path)

        for key, fname in (("url", "census_counties.csv"), ("fallback_url", "census_counties_prior.csv")):
            dest = self.raw_dir / fname
            if refresh or not is_cached(dest, self.manifest_suffix):
                t0 = time.monotonic()
                url = self.xw["census"][key]
                resp = session.get(url)
                df = pd.read_csv(io.BytesIO(resp.content), encoding="latin-1")
                write_raw(df, dest, source=self.SOURCE_NAME, table=fname, endpoint=url,
                          params={}, manifest_suffix=self.manifest_suffix)
                self.log_fetch(params={"url": url}, rows=len(df),
                               duration_s=time.monotonic() - t0, cache_hit=False, chunk=fname)
            else:
                self.log_fetch(params={"file": fname}, rows=0, duration_s=0.0,
                               cache_hit=True, chunk=fname)
            paths.append(dest)
        return paths

    # -- source frames ----------------------------------------------------
    def _eia861_dir(self) -> Path:
        return self.raw_dir / f"eia861_{self.vintage}"

    def _service_territory(self) -> pd.DataFrame:
        spec = self.xw["eia861"]
        path = self._eia861_dir() / spec["service_territory_file"].format(year=self.vintage)
        df = pd.read_excel(path, sheet_name=spec["service_territory_sheet"], header=0)
        df.columns = ["year", "util_id", "util_name", "short_form", "state", "county"]
        df["util_id"] = pd.to_numeric(df["util_id"], errors="coerce")
        return df.dropna(subset=["util_id", "state", "county"])

    def _sales(self) -> pd.DataFrame:
        spec = self.xw["eia861"]
        path = self._eia861_dir() / spec["sales_file"].format(year=self.vintage)
        df = pd.read_excel(path, sheet_name=spec["sales_sheet"], header=None, skiprows=3)
        df.columns = [
            "year", "util_id", "util_name", "part", "service_type", "data_type", "state",
            "ownership", "ba_code",
            "res_rev", "res_sales", "res_cust", "com_rev", "com_sales", "com_cust",
            "ind_rev", "ind_sales", "ind_cust", "tr_rev", "tr_sales", "tr_cust",
            "tot_rev", "tot_sales", "tot_cust",
        ]
        df["util_id"] = pd.to_numeric(df["util_id"], errors="coerce")
        return df.dropna(subset=["util_id"])

    def _county_population(self) -> pd.DataFrame:
        """County population with a documented fallback vintage.

        The 2020-2024 Census vintage replaced Connecticut's counties with
        planning regions while EIA-861 still reports legacy counties; those keys
        resolve against the 2010-2020 vintage and are flagged per row.
        """
        cfgc = self.xw["census"]
        frames = []
        for fname, col, vintage in (
            ("census_counties.csv", cfgc["pop_col"], "primary"),
            ("census_counties_prior.csv", cfgc["fallback_pop_col"], "fallback"),
        ):
            d = pd.read_csv(self.raw_dir / fname, encoding="latin-1")
            d = d[d["COUNTY"] != 0].copy()
            d["state"] = d["STNAME"].map(STATE_ABBR)
            d = d.dropna(subset=["state"])
            d["ckey"] = [_norm_county(s, c) for s, c in zip(d["state"], d["CTYNAME"])]
            d["population"] = pd.to_numeric(d[col], errors="coerce")
            d["state_fips"] = d["STATE"].astype(int).astype(str).str.zfill(2)
            d["census_division"] = d["DIVISION"].astype(int)
            d["pop_vintage"] = vintage
            frames.append(
                d[["state", "ckey", "population", "state_fips", "census_division", "pop_vintage"]]
            )
        primary, fallback = frames
        primary = primary.drop_duplicates(["state", "ckey"])
        fallback = fallback.drop_duplicates(["state", "ckey"])
        extra = fallback[~fallback.set_index(["state", "ckey"]).index.isin(
            primary.set_index(["state", "ckey"]).index
        )]
        return pd.concat([primary, extra], ignore_index=True)

    def _customer_counts(self, sales: pd.DataFrame) -> pd.DataFrame:
        """Residential customers by utility x state, wires utilities only.

        In restructured states the incumbent reports Bundled (default service)
        and Delivery (customers who shop) as disjoint sets; summing both gives
        total connected customers. Competitive suppliers report "Energy" and are
        excluded, so no customer is counted twice.
        """
        keep = self.xw.get("retail_service_types", ["Bundled", "Delivery"])
        df = sales[sales["service_type"].isin(keep)].copy()
        df["res_cust"] = pd.to_numeric(df["res_cust"], errors="coerce").fillna(0.0)
        return df[["util_id", "state", "res_cust", "ba_code"]]

    # -- unit -> utility resolution ---------------------------------------
    def _zone_utilities(self, sales: pd.DataFrame) -> dict[str, dict[str, Any]]:
        """PJM zone -> utility ids, resolving EKPC's members from the data."""
        spec = dict(self.xw["pjm_zone_utilities"])
        derived = self.xw.get("derived_members", {}) or {}
        for unit, rule in derived.items():
            if unit not in spec:
                continue
            members = sales[
                (sales["ba_code"] == rule["ba_code"])
                & (sales["state"] == rule["state"])
                & (sales["ownership"] == rule["ownership"])
            ]
            ids = sorted(int(i) for i in members["util_id"].unique())
            spec[unit] = {**spec[unit], "utilities": ids, "resolved_from": "derived_members"}
            self.log.info("%s resolved to %d member cooperatives from EIA-861", unit, len(ids))
        return spec

    def _donor_utilities(self, sales: pd.DataFrame, territory_ids: set[int]) -> dict[str, list[int]]:
        """Donor BA -> utility ids, taken straight from the EIA-861 BA Code."""
        out: dict[str, list[int]] = {}
        for ba in self.cfg.get("markets.donor_bas", []):
            ids = sales.loc[sales["ba_code"] == ba, "util_id"].dropna().astype(int).unique()
            out[ba] = sorted(i for i in ids if i in territory_ids)
        return out

    # -- build ------------------------------------------------------------
    def build(self) -> pd.DataFrame:
        territory = self._service_territory()
        sales = self._sales()
        pop = self._county_population()

        exceptions = self.xw.get("county_exceptions", {}) or {}
        territory["ckey"] = [_norm_county(s, c) for s, c in zip(territory["state"], territory["county"])]
        territory["ckey"] = [
            exceptions.get(s, {}).get(k, k) for s, k in zip(territory["state"], territory["ckey"])
        ]

        merged = territory.merge(pop, on=["state", "ckey"], how="left")
        miss = merged[merged["population"].isna()]
        self.unmatched_counties = miss[["state", "county", "util_id", "util_name"]].drop_duplicates()
        self.fallback_rows = int((merged["pop_vintage"] == "fallback").sum())
        if len(miss):
            self.log.warning(
                "%d service-territory rows (%.2f%%) have no county population match",
                len(miss), 100 * len(miss) / len(merged),
            )

        territory_ids = set(territory["util_id"].astype(int))
        zone_spec = self._zone_utilities(sales)
        donor_spec = self._donor_utilities(sales, territory_ids)

        customers = self._customer_counts(sales)
        state_meta = (
            pop[["state", "state_fips", "census_division"]].drop_duplicates("state")
            .set_index("state")
        )

        basis = self.xw.get("primary_weight_basis", "residential_customers")
        rows: list[dict[str, Any]] = []
        weight_source = (
            f"EIA-861 {self.vintage} "
            f"({'Sales_Ult_Cust residential customers' if basis == 'residential_customers' else 'Service_Territory'})"
            f" x Census county population ({self.xw['census']['pop_col']})"
        )

        def emit(unit: str, name: str, kind: str, ba: str, subba: str, util_ids: list[int]) -> None:
            # County population: a county served by two utilities of the same
            # unit counts once.
            geo = (
                merged[merged["util_id"].astype("Int64").isin(util_ids)]
                .drop_duplicates(["state", "ckey"])
                .dropna(subset=["population"])
                .groupby("state", as_index=False)
                .agg(population=("population", "sum"), n_counties=("ckey", "nunique"))
            )
            cust = (
                customers[customers["util_id"].astype("Int64").isin(util_ids)]
                .groupby("state", as_index=False)
                .agg(residential_customers=("res_cust", "sum"))
            )
            grp = geo.merge(cust, on="state", how="outer").fillna(
                {"population": 0.0, "n_counties": 0, "residential_customers": 0.0}
            )
            grp = grp[(grp["population"] > 0) | (grp["residential_customers"] > 0)]
            if grp.empty:
                self.log.error("%s resolved to no populated states -- omitted", unit)
                return

            # Choose the basis, falling back if the primary is unavailable here.
            totals = {
                "residential_customers": grp["residential_customers"].sum(),
                "county_population": grp["population"].sum(),
            }
            order = [basis] + [b for b in totals if b != basis]
            used = next((b for b in order if totals[b] > 0), basis)
            primary_col = "residential_customers" if used == "residential_customers" else "population"

            # A state where the unit has no retail presence contributes nothing
            # to any join. Wholesale-only entities (e.g. WAPA carries SPP's BA
            # code across the West) would otherwise import spurious geography.
            dropped = grp[grp[primary_col] <= 0]
            if len(dropped):
                self.log.warning(
                    "%s: dropped %d state(s) with no %s -- %s",
                    unit, len(dropped), used, ", ".join(sorted(dropped["state"])),
                )
                self.dropped_states.extend(
                    {"unit": unit, "state": s, "reason": f"no {used}"} for s in dropped["state"]
                )
            grp = grp[grp[primary_col] > 0]
            if grp.empty:
                self.log.error("%s has no state with a positive %s -- omitted", unit, used)
                return

            pop_total = grp["population"].sum()
            cust_total = grp["residential_customers"].sum()
            w_pop = grp["population"] / pop_total if pop_total > 0 else grp["population"] * 0.0
            w_cust = (
                grp["residential_customers"] / cust_total
                if cust_total > 0
                else grp["residential_customers"] * 0.0
            )
            primary = w_cust if used == "residential_customers" else w_pop

            for (_, r), wp, wc, pw in zip(grp.iterrows(), w_pop, w_cust, primary):
                st = r["state"]
                if st not in state_meta.index:
                    self.log.error("%s: state %s has no Census metadata -- omitted", unit, st)
                    continue
                meta = state_meta.loc[st]
                rows.append({
                    "unit": unit,
                    "unit_name": name,
                    "unit_kind": kind,
                    "eia_ba_code": ba,
                    "eia_subba_code": subba,
                    "state": st,
                    "state_fips": meta["state_fips"],
                    "noaa_location_id": f"FIPS:{meta['state_fips']}",
                    "census_division": int(meta["census_division"]),
                    "census_division_name": CENSUS_DIVISION_NAMES[int(meta["census_division"])],
                    "population": float(r["population"]),
                    "residential_customers": float(r["residential_customers"]),
                    "pop_weight": float(pw),
                    "weight_customers": float(wc),
                    "weight_county_pop": float(wp),
                    "n_counties": int(r["n_counties"]),
                    "n_utilities": len(util_ids),
                    "donor_flag": 1 if kind == "donor_ba" else 0,
                    "weight_basis": used,
                    "weight_source": weight_source,
                })

        for zone in self.cfg.get("markets.pjm_zones", []):
            if zone not in zone_spec:
                self.log.error("PJM zone %s has no utility mapping in config -- omitted", zone)
                continue
            s = zone_spec[zone]
            emit(zone, s["name"], "pjm_zone", "PJM", s.get("eia_subba", ""),
                 [int(u) for u in s.get("utilities", [])])

        for ba, ids in donor_spec.items():
            emit(ba, f"{ba} balancing authority", "donor_ba", ba, "", ids)

        df = pd.DataFrame(rows).sort_values(["unit_kind", "unit", "pop_weight"],
                                            ascending=[True, True, False]).reset_index(drop=True)
        return df

    def write(self, df: pd.DataFrame) -> Path:
        df.to_csv(self.output_path, index=False)
        self.log.info("wrote %s (%d rows, %d units)", self.output_path, len(df), df["unit"].nunique())
        return self.output_path

    # -- county map (Phase 3) ---------------------------------------------
    @property
    def county_map_path(self) -> Path:
        rel = (self.xw.get("county_map", {}) or {}).get(
            "output", "data/reference/zone_county_map.csv"
        )
        p = REPO_ROOT / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def build_county_map(self) -> pd.DataFrame:
        """PJM zone x county service-territory map with an allocation weight.

        Phase 3 assigns generators to zones by the county they sit in. County
        granularity keeps within-state variation that a state-level blend would
        destroy: all five Pennsylvania zones would otherwise share one fleet
        mix, and `gas_cost_exposure` would lose most of its identifying
        variation.

        A county claimed by more than one zone is split by the claiming zones'
        residential-customer shares in that state, on the reasoning that the
        larger utility most likely serves the larger part of the shared county.
        `county_weight` sums to 1 within (state, county). Whole-county
        granularity still over-counts where a utility serves only part of a
        county -- the same caveat the population weights carry.
        """
        territory = self._service_territory()
        sales = self._sales()
        exceptions = self.xw.get("county_exceptions", {}) or {}
        territory["ckey"] = [
            _norm_county(s, c) for s, c in zip(territory["state"], territory["county"])
        ]
        territory["ckey"] = [
            exceptions.get(s, {}).get(k, k) for s, k in zip(territory["state"], territory["ckey"])
        ]

        zone_spec = self._zone_utilities(sales)
        customers = self._customer_counts(sales)
        # Zone x state residential customers, the tiebreaker for shared counties.
        cust_by_zone_state: dict[tuple[str, str], float] = {}
        rows: list[dict[str, Any]] = []

        for zone in self.cfg.get("markets.pjm_zones", []):
            spec = zone_spec.get(zone)
            if not spec:
                continue
            ids = [int(u) for u in spec.get("utilities", [])]
            if not ids:
                self.log.warning("%s has no utilities to resolve counties from", zone)
                continue
            counties = (
                territory[territory["util_id"].astype("Int64").isin(ids)]
                .drop_duplicates(["state", "ckey"])
            )
            zone_cust = (
                customers[customers["util_id"].astype("Int64").isin(ids)]
                .groupby("state")["res_cust"].sum()
            )
            for _, r in counties.iterrows():
                cust_by_zone_state[(zone, r["state"])] = float(zone_cust.get(r["state"], 0.0))
                rows.append({
                    "unit": zone,
                    "unit_name": spec["name"],
                    "unit_kind": "pjm_zone",
                    "eia_ba_code": "PJM",
                    "state": r["state"],
                    "county": r["county"],
                    "ckey": r["ckey"],
                })

        cmap = pd.DataFrame(rows)
        if cmap.empty:
            raise ValueError("no zone x county rows resolved from EIA-861 service territory")

        cmap["zone_state_customers"] = [
            cust_by_zone_state.get((u, s), 0.0) for u, s in zip(cmap["unit"], cmap["state"])
        ]
        totals = cmap.groupby(["state", "ckey"])["zone_state_customers"].transform("sum")
        claimants = cmap.groupby(["state", "ckey"])["unit"].transform("nunique")
        # Where no claiming zone reports customers in the state, fall back to an
        # equal split so the county is neither dropped nor arbitrarily assigned.
        cmap["county_weight"] = (cmap["zone_state_customers"] / totals).where(
            totals > 0, 1.0 / claimants
        )
        cmap["n_zones_claiming"] = claimants.astype(int)
        cmap["weight_basis"] = (
            pd.Series("residential_customers", index=cmap.index).where(totals > 0, "equal_split")
        )

        shared = int((cmap["n_zones_claiming"] > 1).sum())
        self.log.info(
            "county map: %d zone x county rows, %d counties, %d rows in counties claimed "
            "by more than one zone",
            len(cmap), cmap.groupby(["state", "ckey"]).ngroups, shared,
        )
        check = cmap.groupby(["state", "ckey"])["county_weight"].sum()
        if not ((check - 1.0).abs() < 1e-9).all():
            bad = check[(check - 1.0).abs() >= 1e-9]
            raise ValueError(f"county weights do not sum to 1 for {len(bad)} counties:\n{bad.head()}")
        return cmap.sort_values(["unit", "state", "ckey"]).reset_index(drop=True)

    def write_county_map(self, df: pd.DataFrame) -> Path:
        df.to_csv(self.county_map_path, index=False)
        self.log.info(
            "wrote %s (%d rows, %d zones, %d counties)",
            self.county_map_path, len(df), df["unit"].nunique(),
            df.groupby(["state", "ckey"]).ngroups,
        )
        return self.county_map_path

    # -- BaseFetcher contract ---------------------------------------------
    def _read_cached(self) -> pd.DataFrame:
        if not self.output_path.exists():
            raise FileNotFoundError(
                f"{self.output_path} not built. Run: python -m src.data.crosswalk"
            )
        df = pd.read_csv(self.output_path, dtype={"state_fips": str, "eia_subba_code": str})
        df["eia_subba_code"] = df["eia_subba_code"].fillna("")
        return df


def load_crosswalk(cfg: Config) -> pd.DataFrame:
    """Convenience accessor used by every other source module."""
    return CrosswalkBuilder(cfg).load()


def zone_states(cfg: Config) -> dict[str, list[str]]:
    xw = load_crosswalk(cfg)
    return xw.groupby("unit")["state"].apply(list).to_dict()


def load_county_map(cfg: Config) -> pd.DataFrame:
    """Zone x county map, built on demand if it is not already on disk."""
    builder = CrosswalkBuilder(cfg)
    if not builder.county_map_path.exists():
        builder.write_county_map(builder.build_county_map())
    return pd.read_csv(builder.county_map_path)


def main() -> None:
    """CLI entry point: zone crosswalk: the join key for the entire panel."""
    ap = base_parser("Build the PJM zone / donor BA crosswalk.")
    ap.add_argument("--refresh", action="store_true", help="re-download raw reference files")
    ap.add_argument("--county-map", action="store_true",
                    help="also write the zone x county map used by Phase 3 capacity mapping")
    args = ap.parse_args()
    cfg = load_config(args.config)

    builder = CrosswalkBuilder(cfg)
    banner(builder.log, "PHASE 2.0 -- zone crosswalk")
    builder.fetch(refresh=args.refresh)
    df = builder.build()
    builder.write(df)
    CROSSWALK_SCHEMA.validate(df, lazy=True)

    sums = df.groupby("unit")["pop_weight"].sum()
    bad = sums[(sums - 1.0).abs() > 1e-9]
    if len(bad):
        raise AssertionError(f"pop_weight does not sum to 1 for: {bad.to_dict()}")

    zones = df[df.unit_kind == "pjm_zone"]
    donors = df[df.unit_kind == "donor_ba"]
    builder.log.info("PJM zones: %d (%d rows) | donor BAs: %d (%d rows)",
                     zones["unit"].nunique(), len(zones), donors["unit"].nunique(), len(donors))
    if len(builder.unmatched_counties):
        builder.log.warning("unmatched counties: %d (see coverage report)",
                            len(builder.unmatched_counties))

    if args.county_map:
        builder.write_county_map(builder.build_county_map())

    print(zones.to_string(index=False))


if __name__ == "__main__":
    main()
