"""Integrity checks for the known-effect panel generator."""

from __future__ import annotations

import numpy as np

from src.utils.config import load_config
from src.validation.simulate import ORACLE_COLS, SimSpec, simulate_panel


def test_simulated_panel_integrity() -> None:
    cfg = load_config()
    spec = SimSpec.from_config(cfg)
    panel = simulate_panel(spec, np.random.default_rng(cfg["seed"]))

    assert len(panel) == spec.n_units * spec.n_periods
    assert not panel.duplicated(["zone", "month"]).any()
    assert set(ORACLE_COLS).issubset(panel.columns)
    assert panel.groupby("zone")["dc_load_gw"].apply(lambda x: x.is_monotonic_increasing).all()
    assert panel.groupby("zone")["treatment_cohort"].nunique().eq(1).all()
    assert panel["retail_price_usd_mwh"].notna().all()

    treated = panel["treatment_cohort"] > 0
    expected_post = treated & (panel["time_idx"] >= panel["treatment_cohort"])
    assert panel["treated_post"].eq(expected_post.astype(int)).all()
    assert np.allclose(panel["_true_effect"], spec.true_theta * panel["dc_load_gw"])
