"""Integrity of data/reference/zone_crosswalk.csv -- the panel's join key.

The crosswalk is committed reference data, so these run without network access.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.crosswalk import CROSSWALK_SCHEMA, CrosswalkBuilder
from src.utils.config import load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def crosswalk(cfg) -> pd.DataFrame:
    builder = CrosswalkBuilder(cfg)
    if not builder.output_path.exists():
        pytest.skip(f"{builder.output_path} not built; run `python -m src.data.crosswalk`")
    return builder.load()


def test_schema_validates(crosswalk) -> None:
    CROSSWALK_SCHEMA.validate(crosswalk, lazy=True)


def test_every_pjm_zone_present(cfg, crosswalk) -> None:
    configured = set(cfg.get("markets.pjm_zones", []))
    present = set(crosswalk.loc[crosswalk.unit_kind == "pjm_zone", "unit"])
    assert configured == present, f"missing {configured - present}, unexpected {present - configured}"


def test_every_donor_ba_present(cfg, crosswalk) -> None:
    configured = set(cfg.get("markets.donor_bas", []))
    present = set(crosswalk.loc[crosswalk.unit_kind == "donor_ba", "unit"])
    assert configured == present, f"missing {configured - present}, unexpected {present - configured}"


def test_each_unit_maps_to_at_least_one_ba_and_state(crosswalk) -> None:
    per_unit = crosswalk.groupby("unit").agg(
        n_states=("state", "nunique"), n_bas=("eia_ba_code", "nunique")
    )
    assert (per_unit.n_states >= 1).all()
    assert (per_unit.n_bas >= 1).all()
    assert crosswalk["eia_ba_code"].notna().all()
    assert (crosswalk["eia_ba_code"].str.len() > 0).all()


def test_weights_sum_to_one_per_unit(crosswalk) -> None:
    for col in ("pop_weight", "weight_customers", "weight_county_pop"):
        sums = crosswalk.groupby("unit")[col].sum()
        assert ((sums - 1.0).abs() < 1e-9).all(), f"{col} does not sum to 1: {sums[(sums-1).abs()>=1e-9]}"


def test_unit_state_key_is_unique(crosswalk) -> None:
    assert not crosswalk.duplicated(["unit", "state"]).any()


def test_pjm_zones_carry_a_subba_code(cfg, crosswalk) -> None:
    zones = crosswalk[crosswalk.unit_kind == "pjm_zone"]
    assert (zones["eia_ba_code"] == "PJM").all()
    assert zones["eia_subba_code"].str.len().gt(0).all()
    # One sub-BA code per zone, and no two zones sharing one.
    per_zone = zones.groupby("unit")["eia_subba_code"].nunique()
    assert (per_zone == 1).all()
    assert zones.drop_duplicates("unit")["eia_subba_code"].is_unique


def test_donor_flag_matches_unit_kind(crosswalk) -> None:
    assert (crosswalk.loc[crosswalk.unit_kind == "donor_ba", "donor_flag"] == 1).all()
    assert (crosswalk.loc[crosswalk.unit_kind == "pjm_zone", "donor_flag"] == 0).all()


def test_donors_are_disjoint_from_pjm(crosswalk) -> None:
    """A synthetic-control donor must not itself be a PJM unit."""
    zones = set(crosswalk.loc[crosswalk.unit_kind == "pjm_zone", "unit"])
    donors = set(crosswalk.loc[crosswalk.unit_kind == "donor_ba", "unit"])
    assert not (zones & donors)
    assert "PJM" not in crosswalk.loc[crosswalk.unit_kind == "donor_ba", "eia_ba_code"].values


def test_noaa_location_ids_are_well_formed(crosswalk) -> None:
    assert crosswalk["noaa_location_id"].eq("FIPS:" + crosswalk["state_fips"]).all()
    assert crosswalk["state_fips"].str.match(r"^\d{2}$").all()


def test_dominion_is_predominantly_virginia(cfg, crosswalk) -> None:
    """DOM is the flagship treated unit; a bad VA mapping would break the design."""
    dom = crosswalk[crosswalk.unit == cfg.get("estimation.synthetic_control.treated_unit", "DOM")]
    assert set(dom.state) >= {"VA"}
    va = dom.loc[dom.state == "VA", "pop_weight"].iloc[0]
    assert va > 0.9, f"Dominion Virginia weight {va:.3f} is implausibly low"
    assert dom.loc[dom.state == "VA", "eia_subba_code"].iloc[0] == "DOM"


def test_weights_are_probabilities(crosswalk) -> None:
    assert crosswalk["pop_weight"].between(0, 1).all()
    assert (crosswalk["pop_weight"] > 0).all(), "zero-weight rows contribute nothing to joins"
