"""Every raw file has a manifest, and the derived layers rebuild identically."""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.eia import fuel_shares
from src.data.manifests import known_source, missing_manifests
from src.data.treatment import CURATED_PANEL_CSV, FORECAST_DOSE_CSV, build_treatment_panel_from_curated
from src.utils.config import REPO_ROOT, load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config("conf/config.yaml")


def test_every_raw_file_has_a_manifest(cfg):
    raw = REPO_ROOT / "data/raw"
    if not raw.exists() or not any(raw.rglob("*")):
        pytest.skip("raw layer not present on this checkout")
    missing = missing_manifests(cfg)
    assert not missing, f"{len(missing)} raw files without a manifest, e.g. {missing[:5]}"


def test_known_sources_resolve_for_hand_fetched_files(cfg):
    url, note = known_source(cfg, REPO_ROOT / "data/raw/pjm/bra/2025-2026.xlsx")
    assert "pjm.com" in url and "2025-2026" in url
    url, _ = known_source(cfg, REPO_ROOT / "data/raw/treatment/pjm_forecast/2026-accuracy-report.xlsx")
    assert url.endswith("2026-accuracy-report.xlsx")


def test_treatment_panel_rebuilds_identically(cfg):
    if not (CURATED_PANEL_CSV.exists() and FORECAST_DOSE_CSV.exists()):
        pytest.skip("curated inputs not built")
    a = build_treatment_panel_from_curated(cfg)
    b = build_treatment_panel_from_curated(cfg)
    pd.testing.assert_frame_equal(a, b)


def test_fuel_share_sum_order_is_fixed():
    fuel = pd.DataFrame([
        {"period": "2020-01", "respondent": "PJM", "fueltype": f, "generation_mwh": v, "n_hours": 744}
        for f, v in (("WND", 0.1), ("SUN", 0.2), ("WAT", 0.3), ("NG", 0.4))
    ])
    a = fuel_shares(fuel)["renewable_share"].iloc[0]
    b = fuel_shares(fuel.iloc[::-1].reset_index(drop=True))["renewable_share"].iloc[0]
    assert a == b
