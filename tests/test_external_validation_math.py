"""The scaling from the estimate to a dollar figure must be unit-correct."""

from __future__ import annotations

import pytest

from src.validation.external_validation import bridge_table


def test_bridges_carry_the_units_stated_in_their_docstring():
    table = bridge_table(
        att=2.0,                    # $/MWh
        per_gw=1.0,                 # $/MWh per GW
        dominion_sales_mwh=80e6,    # 80 TWh
        dominion_sales_source="fixture",
        dc_increment_gw=7.0,
        dc_increment_source="fixture",
        pjm_load_mwh=800e6,         # 800 TWh
        pjm_load_source="fixture",
        imm_latest_usd=6.3e9,
        imm_cumulative_usd=29.4e9,
        ratio_low=0.33, ratio_high=3.0,
    ).set_index("bridge")
    # $/MWh x MWh = $:  2 x 80e6 = 160 million
    assert table.loc["dominion_customers", "study_annual_cost_usd"] == pytest.approx(160e6)
    # $/MWh/GW x GW x MWh = $:  1 x 7 x 800e6 = 5.6 billion
    assert table.loc["pjm_wide_per_gw", "study_annual_cost_usd"] == pytest.approx(5.6e9)
    assert table.loc["pjm_wide_per_gw", "ratio_to_imm_latest"] == pytest.approx(5.6 / 6.3)
    assert bool(table.loc["pjm_wide_per_gw", "within_order_of_magnitude"]) is True
    assert bool(table.loc["dominion_customers", "within_order_of_magnitude"]) is False


def test_negative_gap_keeps_its_sign():
    table = bridge_table(att=-1.0, per_gw=-0.5, dominion_sales_mwh=1e6, dominion_sales_source="f",
                         dc_increment_gw=2.0, dc_increment_source="f", pjm_load_mwh=1e6,
                         pjm_load_source="f", imm_latest_usd=1e6, imm_cumulative_usd=4e6,
                         ratio_low=0.33, ratio_high=3.0)
    assert (table["study_annual_cost_usd"] < 0).all()
