"""Installed generation capacity mix by zone and month.

The confounder the DAG actually licenses. `rto_fuel` gives *realized* generation
shares, which respond to load within the hour -- and load contains the treatment,
so those are mediators (docs/dag.md §3.3). This module builds the admissible
alternative: **installed nameplate capacity**, a slow-moving, largely
pre-determined feature of a zone's fleet.

Three steps, each with a documented assumption:

1. **Generator -> zone.** EIA-860M reports each generator's state and county.
   PJM zones are utility service territories, so a generator is assigned to the
   zone(s) whose territory covers its county, restricted to generators whose
   balancing authority is PJM. Counties claimed by more than one zone are split
   by `county_weight` from `data/reference/zone_county_map.csv`. Donor
   balancing authorities need none of this: their generators are identified by
   `balancing_authority_code` directly.

2. **Snapshot -> month.** Snapshots are quarterly; months between them inherit
   the most recent snapshot (backward-fill for months before the first). The
   fill is flagged.

3. **Level -> share, then lag.** Shares are taken over total installed capacity
   in the zone, then lagged by `panel_build.capacity_mix.lag_months` so the
   fleet mix conditioned on pre-dates the load it is asked to explain.

The county assignment is the weak point and is stated plainly: whole-county
granularity over-counts where a utility serves only part of a county, and 46% of
the zone x county rows sit in counties claimed by more than one zone. This is a
confounder proxy, not a measurement of each zone's physical fleet.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.data.crosswalk import CrosswalkBuilder, load_county_map, load_crosswalk
from src.data.eia import InstalledCapacityFetcher
from src.utils.config import Config
from src.utils.logging import get_logger

LOG = get_logger("features.capacity_mix")

SHARE_PREFIX = "installed_"
SHARE_SUFFIX = "_capacity_share"


def _norm_county_key(state: pd.Series, county: pd.Series) -> pd.Series:
    """Match EIA-860M county names to the crosswalk's normalized county keys."""
    from src.data.crosswalk import _norm_county

    return pd.Series(
        [_norm_county(s, c) for s, c in zip(state, county)], index=county.index, dtype=str
    )


def generators_to_units(cfg: Config, generators: pd.DataFrame) -> pd.DataFrame:
    """Allocate generator-level capacity to analysis units.

    Returns one row per (unit, period, fuel_group) with allocated MW.
    """
    county_map = load_county_map(cfg)
    crosswalk = load_crosswalk(cfg)
    donors = sorted(set(crosswalk.loc[crosswalk["unit_kind"] == "donor_ba", "eia_ba_code"]))

    gens = generators.copy()
    gens["ckey"] = _norm_county_key(gens["stateid"], gens["county"])

    # --- PJM zones: county-level assignment, PJM generators only -----------
    pjm = gens[gens["balancing_authority_code"].str.upper() == "PJM"].copy()
    known_counties = county_map[["state", "ckey"]].drop_duplicates().assign(_matched=True)
    pjm = pjm.merge(
        known_counties, left_on=["stateid", "ckey"], right_on=["state", "ckey"], how="left"
    ).drop(columns=["state"])
    matched = pjm["_matched"].eq(True)

    zonal = pjm[matched].merge(
        county_map[["unit", "state", "ckey", "county_weight"]],
        left_on=["stateid", "ckey"],
        right_on=["state", "ckey"],
        how="inner",
    )
    zonal["allocated_mw"] = zonal["nameplate_capacity_mw"] * zonal["county_weight"]

    # A PJM generator can sit in a county no zone's retail territory covers --
    # a municipal or cooperative county, or a plant just outside the mapped
    # footprint. Dropping it would bias the mix if those plants differ by fuel,
    # so it is spread across that state's zones by their residential-customer
    # shares. Coarser than the county assignment, and flagged as such.
    orphan = pjm[~matched].copy()
    if len(orphan):
        state_shares = (
            crosswalk[crosswalk["unit_kind"] == "pjm_zone"]
            .groupby(["state", "unit"], as_index=False)["residential_customers"].sum()
        )
        state_shares["county_weight"] = state_shares["residential_customers"] / state_shares.groupby(
            "state"
        )["residential_customers"].transform("sum")
        spread = orphan.merge(
            state_shares[["state", "unit", "county_weight"]],
            left_on="stateid", right_on="state", how="inner",
        )
        spread["allocated_mw"] = spread["nameplate_capacity_mw"] * spread["county_weight"]
        recovered = float(spread["allocated_mw"].sum())
        lost_mw = float(orphan["nameplate_capacity_mw"].sum())
        total_mw = float(pjm["nameplate_capacity_mw"].sum())
        LOG.warning(
            "capacity_mix: %d PJM generator-rows (%.1f GW, %.1f%% of PJM capacity) sit in "
            "counties absent from the zone map; %.1f GW spread across their state's zones "
            "by customer share, %.1f GW unrecoverable (state has no mapped zone). e.g. %s",
            len(orphan), lost_mw / 1000, 100 * lost_mw / max(total_mw, 1),
            recovered / 1000, (lost_mw - recovered) / 1000,
            sorted(set(zip(orphan["stateid"], orphan["county"])))[:5],
        )
        zonal = pd.concat([zonal, spread], ignore_index=True)

    # --- Donor BAs: the BA code is exact, no county logic needed -----------
    donor = gens[gens["balancing_authority_code"].str.upper().isin(donors)].copy()
    donor["unit"] = donor["balancing_authority_code"].str.upper()
    donor["allocated_mw"] = donor["nameplate_capacity_mw"]

    both = pd.concat(
        [zonal[["unit", "period", "fuel_group", "allocated_mw"]],
         donor[["unit", "period", "fuel_group", "allocated_mw"]]],
        ignore_index=True,
    )
    out = both.groupby(["unit", "period", "fuel_group"], as_index=False)["allocated_mw"].sum()
    LOG.info(
        "capacity_mix: allocated %.1f GW across %d units and %d snapshots",
        out["allocated_mw"].sum() / 1000, out["unit"].nunique(), out["period"].nunique(),
    )
    return out


def snapshot_shares(cfg: Config, allocated: pd.DataFrame) -> pd.DataFrame:
    """Wide unit x snapshot installed-capacity shares plus the MW total."""
    groups = list(cfg.get("panel_build.capacity_mix.shares", ["gas", "coal", "nuclear",
                                                             "renewable", "other"]))
    wide = allocated.pivot_table(
        index=["unit", "period"], columns="fuel_group", values="allocated_mw", aggfunc="sum"
    ).reset_index()
    for group in groups:
        if group not in wide.columns:
            wide[group] = 0.0
    wide[groups] = wide[groups].fillna(0.0)

    wide["installed_capacity_mw"] = wide[groups].sum(axis=1)
    total = wide["installed_capacity_mw"].replace(0, np.nan)
    for group in groups:
        wide[f"{SHARE_PREFIX}{group}{SHARE_SUFFIX}"] = wide[group] / total

    cols = ["unit", "period", "installed_capacity_mw"] + [
        f"{SHARE_PREFIX}{g}{SHARE_SUFFIX}" for g in groups
    ]
    return wide[cols].sort_values(["unit", "period"]).reset_index(drop=True)


def build_capacity_mix(cfg: Config, months: list[str], units: list[str]) -> pd.DataFrame:
    """Zone x month installed-capacity shares, snapshot-filled and lagged.

    Emits both the contemporaneous share (for the profile report and any
    mechanism work) and the lagged share that actually enters `X`.
    """
    fetcher = InstalledCapacityFetcher(cfg)
    generators = fetcher.load()
    allocated = generators_to_units(cfg, generators)
    shares = snapshot_shares(cfg, allocated)

    groups = list(cfg.get("panel_build.capacity_mix.shares", []))
    share_cols = [f"{SHARE_PREFIX}{g}{SHARE_SUFFIX}" for g in groups]
    value_cols = ["installed_capacity_mw", *share_cols]

    # Extend the grid backwards by the lag so the lagged share is defined in the
    # panel's first months from real 2014 snapshots rather than being dropped.
    lag = int(cfg.get("panel_build.capacity_mix.lag_months", 12))
    first = pd.Period(min(months), freq="M") - lag
    history = [str(p) for p in pd.period_range(first, pd.Period(min(months), freq="M") - 1,
                                               freq="M")]
    grid = pd.MultiIndex.from_product(
        [units, history + list(months)], names=["unit", "period"]
    ).to_frame(index=False)
    merged = grid.merge(shares, on=["unit", "period"], how="left").sort_values(
        ["unit", "period"]
    )
    observed = merged[share_cols[0]].notna()

    # Snapshots are quarterly: carry each one forward to the months that follow
    # it, and backward only to cover months before the first snapshot.
    filled = merged.groupby("unit")[value_cols].ffill()
    filled = filled.groupby(merged["unit"]).bfill()
    merged[value_cols] = filled
    merged["installed_capacity_imputed"] = (~observed) & merged[share_cols[0]].notna()

    lagged = merged.groupby("unit")[share_cols].shift(lag)
    for col in share_cols:
        merged[f"{col}_current"] = merged[col]
        merged[col] = lagged[col]
    merged = merged[merged["period"].isin(set(months))]

    tol = float(cfg.get("panel_build.capacity_mix.sum_tolerance", 1e-3))
    present = merged[[f"{c}_current" for c in share_cols]].notna().all(axis=1)
    sums = merged.loc[present, [f"{c}_current" for c in share_cols]].sum(axis=1)
    if len(sums) and (sums - 1.0).abs().max() > tol:
        raise ValueError(
            f"installed capacity shares do not sum to 1 "
            f"(max deviation {float((sums - 1.0).abs().max()):.6f})"
        )

    LOG.info(
        "capacity_mix: %d unit-months, %.1f%% observed at a snapshot, %d lagged by %d months",
        len(merged), 100 * observed.mean(), int(merged[share_cols[0]].notna().sum()), lag,
    )
    return merged.reset_index(drop=True)


def county_map_quality(cfg: Config) -> pd.DataFrame:
    """Per-zone diagnostics for the county assignment, for the profile report."""
    cmap = load_county_map(cfg)
    builder = CrosswalkBuilder(cfg)
    return (
        cmap.groupby("unit")
        .agg(
            n_counties=("ckey", "nunique"),
            n_states=("state", "nunique"),
            n_shared_counties=("n_zones_claiming", lambda s: int((s > 1).sum())),
            mean_county_weight=("county_weight", "mean"),
        )
        .assign(county_map=str(builder.county_map_path.name))
        .reset_index()
        .rename(columns={"unit": "zone"})
    )
