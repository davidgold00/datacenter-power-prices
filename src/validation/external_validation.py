"""External validation: does the study's number land near the market monitor's?

The PJM Independent Market Monitor (Monitoring Analytics) has published how much of
PJM's capacity-market cost it attributes to data-center load, most recently about
$6.3 billion for a single auction year and $29.4 billion cumulative over four auctions
(`data/reference/imm_attribution.csv`, with sources). Those figures come from the
IMM's own counterfactual re-clearing of the auctions without the data-center load, so
they measure a different mechanism (capacity market) than this study's outcome (retail
price). The comparison is therefore an **order-of-magnitude check**, and the
`acceptable_ratio_range` in conf/config.yaml (one third to three times) says exactly
how loose a bar that is.

Two bridges from the estimate to dollars are written, each with its arithmetic shown:

* **Dominion only.** The synthetic-control gap (in $/MWh of retail price) multiplied
  by Dominion's annual retail sales (MWh, all sectors, EIA-861 2023) gives the yearly
  cost Dominion's customers bear if the whole gap is passed through their bills.
* **PJM-wide, per GW.** The per-GW reading of the gap multiplied by the evidenced
  increase in PJM data-center load (the four zones PJM publishes; a lower bound) and by
  PJM's annual load (EIA-930, computed from the panel, not typed in) gives a PJM-wide
  yearly cost on the assumption that every GW acts like Dominion's did.

Both are then divided by the IMM's latest-year figure. Nothing is scaled to make the
ratio look better: the bridges, their inputs and their units are all in the table.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.data.imm import ImmAttributionLoader
from src.models.workflow import load_analysis_panel
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.io import write_csv
from src.utils.logging import banner, get_logger

LOG = get_logger("validation.external_validation")

EIA861_SALES = REPO_ROOT / "data/raw/crosswalk/eia861_2023/Sales_Ult_Cust_2023.xlsx"
DOMINION_UTILITY_ID = 19876          # Virginia Electric & Power Co (EIA utility number)
HOURS_PER_YEAR = 8760.0


def pjm_annual_load_mwh(panel: pd.DataFrame) -> tuple[float, str]:
    """PJM's annual load from EIA-930 in the panel: the last calendar year with 12 months.

    Every PJM zone carries the balancing-authority total, so one zone's series is the
    PJM total. Falls back to the configured approximation only if EIA-930 is absent.
    """
    zone = panel[(panel["unit_kind"] == "pjm_zone")]
    zone = zone[zone["zone"] == sorted(zone["zone"].unique())[0]]
    if "sysload_total_mwh" not in zone.columns or zone["sysload_total_mwh"].notna().sum() == 0:
        return float("nan"), "unavailable"
    ok = zone[zone["sysload_total_mwh"].notna() & ~zone["sysload_total_mwh_implausible"].fillna(False)]
    by_year = ok.groupby("year")["sysload_total_mwh"].agg(["sum", "size"])
    full = by_year[by_year["size"] == 12]
    if full.empty:
        return float("nan"), "no complete year"
    year = int(full.index.max())
    return float(full.loc[year, "sum"]), f"EIA-930 PJM demand, calendar {year}"


def dominion_annual_sales_mwh() -> tuple[float, str]:
    """Dominion's retail sales, all sectors, from the cached EIA-861 2023 workbook."""
    if not EIA861_SALES.exists():
        return float("nan"), "EIA-861 sales workbook not cached"
    sheet = pd.read_excel(EIA861_SALES, sheet_name="States", header=[0, 1, 2])
    util_col = next(c for c in sheet.columns if any(str(x).strip() == "Utility Number" for x in c))
    total_col = next(
        c for c in sheet.columns
        if str(c[0]).strip().upper() == "TOTAL" and str(c[2]).strip().lower().startswith("megawatt")
    )
    rows = sheet[pd.to_numeric(sheet[util_col], errors="coerce") == DOMINION_UTILITY_ID]
    sales = pd.to_numeric(rows[total_col], errors="coerce").sum()
    return float(sales), "EIA-861 2023 Sales_Ult_Cust, utility 19876, TOTAL sales MWh, all states"


def evidenced_pjm_dc_increment_gw(panel: pd.DataFrame, onset_period: str) -> tuple[float, str]:
    """Increase in evidenced PJM data-center load from the pre-onset level to the latest July.

    Sums the four zones PJM publishes. A lower bound on the true increment: sixteen
    zones have no published series and are counted as zero increase, not as missing.
    """
    pjm = panel[(panel["unit_kind"] == "pjm_zone")].dropna(subset=["dc_load_gw"])
    latest = pjm.sort_values("period").groupby("zone")["dc_load_gw"].last()
    baseline = pjm[pjm["period"] < onset_period].groupby("zone")["dc_load_gw"].mean()
    increment = float((latest - baseline.reindex(latest.index).fillna(0.0)).sum())
    return increment, (
        f"sum over {len(latest)} zones with a PJM-published series of (latest July peak - "
        f"mean pre-{onset_period} July peak); zones without a series contribute 0"
    )


def bridge_table(
    *,
    att: float,
    per_gw: float,
    dominion_sales_mwh: float,
    dominion_sales_source: str,
    dc_increment_gw: float,
    dc_increment_source: str,
    pjm_load_mwh: float,
    pjm_load_source: str,
    imm_latest_usd: float,
    imm_cumulative_usd: float,
    ratio_low: float,
    ratio_high: float,
) -> pd.DataFrame:
    """The two dollar bridges, as pure arithmetic so a test can check the units.

    dominion_customers:  $/MWh  x  MWh/yr                      -> $/yr
    pjm_wide_per_gw:     $/MWh per GW  x  GW  x  MWh/yr        -> $/yr
    """
    rows = [
        {
            "bridge": "dominion_customers",
            "study_quantity": "mean post-onset retail gap ($/MWh)",
            "study_value": att,
            "scale_quantity": "Dominion annual retail sales (MWh)",
            "scale_value": dominion_sales_mwh,
            "scale_source": dominion_sales_source,
            "study_annual_cost_usd": att * dominion_sales_mwh,
            "comparison_note": (
                "Yearly cost to Dominion's own customers if the entire retail gap is "
                "passed through. The IMM figure is PJM-wide, so this bridge should land "
                "BELOW it; the ratio is reported for scale, not as a test."
            ),
        },
        {
            "bridge": "pjm_wide_per_gw",
            "study_quantity": "gap per GW of added data-center load ($/MWh per GW)",
            "study_value": per_gw,
            "scale_quantity": "evidenced PJM data-center load increment (GW) x PJM annual load (MWh)",
            "scale_value": dc_increment_gw * pjm_load_mwh,
            "scale_source": f"{dc_increment_source}; {pjm_load_source}",
            "study_annual_cost_usd": per_gw * dc_increment_gw * pjm_load_mwh,
            "comparison_note": (
                "Assumes every evidenced GW of PJM data-center load moved retail prices "
                "the way Dominion's did, over all PJM load. The IMM figure counts capacity-"
                "market cost only; a retail-price effect includes capacity, energy and "
                "transmission channels, so the two are order-of-magnitude comparable, not equal."
            ),
        },
    ]
    table = pd.DataFrame(rows)
    table["imm_latest_auction_usd"] = imm_latest_usd
    table["imm_four_auctions_usd"] = imm_cumulative_usd
    table["ratio_to_imm_latest"] = table["study_annual_cost_usd"] / imm_latest_usd
    table["acceptable_ratio_low"] = ratio_low
    table["acceptable_ratio_high"] = ratio_high
    table["within_order_of_magnitude"] = table["ratio_to_imm_latest"].abs().between(ratio_low, ratio_high)
    table["evidenced_dc_increment_gw"] = dc_increment_gw
    table["pjm_annual_load_mwh"] = pjm_load_mwh
    table["dominion_annual_sales_mwh"] = dominion_sales_mwh
    return table


def build(cfg: Config) -> tuple[pd.DataFrame, str]:
    imm = ImmAttributionLoader(cfg).load()
    latest = imm[imm["metric"] == "dc_attributed_capacity_cost_latest_auction"]
    cumulative = imm[imm["metric"] == "dc_attributed_capacity_cost_four_auctions"]
    imm_latest = float(latest["value_usd"].iloc[0]) if len(latest) else float("nan")
    imm_cum = float(cumulative["value_usd"].iloc[0]) if len(cumulative) else float("nan")
    lo, hi = cfg.get("external_validation.acceptable_ratio_range", [0.33, 3.0])

    path = cfg.table("synthetic_control_estimate.csv")
    if not path.exists():
        return _not_estimable("synthetic-control table missing; run `make estimate`", imm_latest), ""
    sc = pd.read_csv(path)
    primary = sc[sc.get("is_primary", False) & (sc["status"] == "estimated")]
    if primary.empty:
        reason = str(sc.loc[sc.get("is_primary", False), "reason"].iloc[0]) if "reason" in sc else "no estimate"
        return _not_estimable(f"primary synthetic control not estimated: {reason}", imm_latest), ""
    row = primary.iloc[0]
    att = float(row["estimate"])
    per_gw = float(row["per_gw_incremental"])
    onset = str(row["onset_period"])

    panel = load_analysis_panel(cfg)
    pjm_load, pjm_load_src = pjm_annual_load_mwh(panel)
    if not np.isfinite(pjm_load):
        pjm_load = float(cfg.get("external_validation.pjm_annual_load_twh", 800)) * 1e6
        pjm_load_src = "config fallback pjm_annual_load_twh"
    dom_sales, dom_sales_src = dominion_annual_sales_mwh()
    dc_inc, dc_inc_src = evidenced_pjm_dc_increment_gw(panel, onset)

    table = bridge_table(
        att=att, per_gw=per_gw, dominion_sales_mwh=dom_sales, dominion_sales_source=dom_sales_src,
        dc_increment_gw=dc_inc, dc_increment_source=dc_inc_src, pjm_load_mwh=pjm_load,
        pjm_load_source=pjm_load_src, imm_latest_usd=imm_latest, imm_cumulative_usd=imm_cum,
        ratio_low=float(lo), ratio_high=float(hi),
    )
    table["synthetic_control_p_rmspe_ratio"] = row.get("p_rmspe_ratio", np.nan)
    table["status"] = "estimated"
    table["reason"] = ""
    md = _markdown(table, row)
    return table, md


def _not_estimable(reason: str, imm_latest: float) -> pd.DataFrame:
    return pd.DataFrame([{
        "bridge": "none", "status": "not_estimable", "reason": reason,
        "imm_latest_auction_usd": imm_latest, "study_annual_cost_usd": np.nan,
        "ratio_to_imm_latest": np.nan,
    }])


def _markdown(table: pd.DataFrame, sc_row: pd.Series) -> str:
    lines = [
        "# External validation against the PJM market monitor",
        "",
        "The Independent Market Monitor attributes **$"
        f"{table['imm_latest_auction_usd'].iloc[0] / 1e9:.1f} billion** of capacity-market cost "
        "in the latest auction year, and **$"
        f"{table['imm_four_auctions_usd'].iloc[0] / 1e9:.1f} billion** over four auctions, to "
        "data-center load (sources in `data/reference/imm_attribution.csv`). Those numbers come "
        "from re-clearing the capacity auctions without that load; this study measures a retail "
        "price. The check below asks only whether the two are the same order of magnitude "
        f"(acceptable ratio {table['acceptable_ratio_low'].iloc[0]:g} to "
        f"{table['acceptable_ratio_high'].iloc[0]:g}).",
        "",
        f"Study input: synthetic-control gap for Dominion = **{sc_row['estimate']:+.2f} $/MWh** "
        f"(mean over {int(sc_row['post_periods'])} post-onset months; in-space placebo p = "
        f"{sc_row.get('p_rmspe_ratio', float('nan')):.2f}), which is "
        f"**{sc_row['per_gw_incremental']:+.2f} $/MWh per GW** over the "
        f"{sc_row['dose_increment_gw']:.2f} GW increase in Dominion's data-center load.",
        "",
        "| bridge | study quantity | value | scaled by | annual cost ($bn) | ratio to IMM latest | in range |",
        "|---|---|---|---|---|---|---|",
    ]
    for _, r in table.iterrows():
        lines.append(
            f"| {r['bridge']} | {r['study_quantity']} | {r['study_value']:+.2f} | "
            f"{r['scale_quantity']} = {r['scale_value']:.3g} | "
            f"{r['study_annual_cost_usd'] / 1e9:+.2f} | {r['ratio_to_imm_latest']:+.2f} | "
            f"{'yes' if r['within_order_of_magnitude'] else 'no'} |"
        )
    lines += [
        "",
        "## How to read this",
        "",
        "- The **Dominion-only** bridge is what Dominion's customers pay per year if the whole "
        "gap flows into bills. It is one utility, so it should be smaller than a PJM-wide figure.",
        "- The **PJM-wide** bridge extrapolates Dominion's per-GW response to every evidenced GW "
        "of data-center load in PJM. The load increment is a lower bound (only four zones "
        "publish a series) and the extrapolation is the strongest assumption in the study.",
        "- A negative gap means Dominion's retail price ran *below* its synthetic counterpart; "
        "the sign is reported as found, never flipped.",
        "",
        "Inputs: " + "; ".join(sorted(set(table["scale_source"]))) + ".",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    """CLI entry point: external validation: does the study's number land near the market monitor's?."""
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 6 -- EXTERNAL VALIDATION")
    table, md = build(cfg)
    write_csv(table, cfg.table("external_validation.csv"))
    if md:
        cfg.table("external_validation.md").write_text(md)
    show = [c for c in ("bridge", "status", "study_value", "study_annual_cost_usd",
                        "ratio_to_imm_latest", "within_order_of_magnitude", "reason") if c in table.columns]
    LOG.info("\n%s", table[show].to_string(index=False))
    LOG.info("wrote %s", cfg.table("external_validation.csv"))


if __name__ == "__main__":
    main()
