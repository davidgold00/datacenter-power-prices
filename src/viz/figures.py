"""Generate publication-ready descriptive and estimate figures."""

from __future__ import annotations

import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from src.models.workflow import load_analysis_panel
from src.utils.config import base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("viz.figures")


def _save(cfg, name: str) -> None:
    path = cfg.figure(name)
    plt.tight_layout()
    plt.savefig(path, dpi=180, bbox_inches="tight")
    plt.close()
    LOG.info("wrote %s", path)


def main() -> None:
    args = base_parser(__doc__).parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 7 -- FIGURES")
    panel = load_analysis_panel(cfg)

    retail = panel.groupby("month", as_index=False)["retail_price_usd_mwh"].mean()
    plt.figure(figsize=(9, 4.5))
    plt.plot(pd.to_datetime(retail["month"]), retail["retail_price_usd_mwh"], color="#1f4e79")
    plt.ylabel("Residential retail price ($/MWh)")
    plt.xlabel("")
    plt.title("Average retail electricity price across analysis units")
    _save(cfg, "retail_price_trend.png")

    selected = ["DOM", *list(cfg.get("markets.donor_bas", []))[:5]]
    trends = panel[panel["zone"].isin(selected)]
    plt.figure(figsize=(9, 5))
    for zone, group in trends.groupby("zone"):
        plt.plot(
            group["month_date"],
            group["retail_price_usd_mwh"],
            label=zone,
            linewidth=2.2 if zone == "DOM" else 1,
            alpha=1 if zone == "DOM" else 0.7,
        )
    plt.ylabel("Residential retail price ($/MWh)")
    plt.xlabel("")
    plt.title("Dominion and selected donor price trends")
    plt.legend(ncol=3, fontsize=8)
    _save(cfg, "dom_donor_trends.png")

    treatment = panel[panel["unit_kind"].eq("pjm_zone")]
    latest = treatment.groupby("zone")["dc_load_gw"].max().sort_values()
    plt.figure(figsize=(9, 5))
    colors = ["#b2182b" if z == "DOM" else "#4c78a8" for z in latest.index]
    latest.plot.bar(color=colors)
    plt.ylabel("Cumulative energized load (GW)")
    plt.title(
        "Realized data-center treatment by PJM zone"
        if latest.max() > 0
        else "Realized treatment unavailable: curated event file is empty"
    )
    _save(cfg, "treatment_by_zone.png")

    coverage = pd.read_csv(cfg.table("data_coverage.csv"))
    coverage["coverage_pct"] = (100 - coverage["pct_missing_key"]).clip(0, 100)
    plt.figure(figsize=(9, 5.5))
    plt.barh(
        coverage["source"].astype(str) + " / " + coverage["table"].astype(str),
        coverage["coverage_pct"],
        color=["#4c956c" if str(x).strip() == "ok" else "#d99b3d" for x in coverage["flags"]],
    )
    plt.xlabel("Non-missing key values (%)")
    plt.title("Source availability (orange indicates a coverage flag)")
    _save(cfg, "data_coverage.png")


if __name__ == "__main__":
    main()
