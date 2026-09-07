"""Forecast-dose treatment: zone-month exposure built from PJM forecast revisions.

The case for this as the primary treatment series
-------------------------------------------------
Realized data-center load is documented for essentially one PJM zone, which is
not a panel. PJM's *forecast* of each zone's summer peak, by contrast, is
official, zone-level, published on a dated cover, and complete for all 20 zones
across 20 vintages. And RPM capacity auctions clear against forecast load, not
metered load, so for the capacity outcome the forecast is not a proxy for the
treatment -- it *is* the quantity the market prices.

Construction, pre-registered in docs/decisions.md A10
-----------------------------------------------------
The object is a **like-for-like revision**: how much vintage *v* moved its view
of one fixed target year relative to vintage *v-1*'s view of that same year.

    revision[z, v] = F_v(z, v + H) - F_{v-1}(z, v + H)      H = 3

H = 3 matches RPM's three-year-forward procurement, so the revision is the news
arriving at the horizon the auction actually prices. Comparing F_v(z, v+H)
against F_{v0}(z, v+H) instead would slide the target year as v advances and
confound revision with the ordinary drift of a moving target -- so it is not
done that way.

Exposure accumulates, because a forecast that has been marked up and stays
marked up is a persistently different forecast:

    dose_mw[z, v]    = sum of revision[z, u] for baseline <= u <= v
    dose_share[z, v] = dose_mw[z, v] / metered_summer_peak_2014[z]

The denominator is the fixed 2014 metered peak (A3): predetermined with respect
to every in-window revision, so the treatment is not divided by a function of
itself.

Monthly alignment uses each vintage's own **publication month**, read off its
cover page -- not an assumed January. A revision is unknown to the market before
it is published, so the dose steps in the publication month and holds until the
next vintage supersedes it. Nothing is interpolated between vintages: the level
genuinely is constant, because no new forecast exists until the next one lands.

What this series is not
-----------------------
It is not realized load, and a zone with a large upward revision has not
necessarily energized anything. It measures *anticipated* load, which is the
right object for capacity prices and a leading indicator at best for retail
ones. Both readings are reported; they are not merged.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pandera.pandas as pa

from src.data.base import expected_months
from src.utils.config import REPO_ROOT, Config, base_parser, load_config
from src.utils.logging import banner, get_logger

LOG = get_logger("features.forecast_dose")

HORIZON_YEARS = 3          # RPM forward procurement period

# Two baselines, both reported, neither chosen on the strength of a result.
#
# The revision series contains a visible regime break that is a fact about PJM,
# not an artefact: vintages 2015-2021 revise nearly every zone *down* (the
# documented post-2010 load-growth slowdown), and 2022 onward revise the
# data-center zones sharply up -- DOM +1,666 then +2,193 MW, AEP +2,400 then
# +2,484 MW. Cumulating from 2015 therefore nets an era of efficiency-driven
# markdowns against the data-center era and partially cancels the signal.
#
# Cumulating from 2021 instead isolates the second regime, but choosing a
# baseline by looking at where the treatment variable turns is a judgment that
# has to be declared rather than buried. So BOTH columns are built and carried
# forward. No price series has been examined at the time of writing, so neither
# baseline can have been selected on an outcome; whichever is used downstream
# must be named in advance.
BASELINE_VINTAGES = (2015, 2021)
BASELINE_PRIMARY = 2015    # first vintage published inside the panel window

DOSE_SCHEMA = pa.DataFrameSchema(
    {
        "zone": pa.Column(str, nullable=False),
        "month": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}$"), nullable=False),
        "vintage_year": pa.Column("Int64", nullable=True),
        "target_year": pa.Column("Int64", nullable=True),
        "forecast_revision_mw": pa.Column(float, nullable=True),
        "forecast_dose_mw": pa.Column(float, nullable=True),
        "forecast_dose_share_2014_peak": pa.Column(float, nullable=True),
        "denominator_mw": pa.Column(float, pa.Check.gt(0), nullable=True),
        "value_status": pa.Column(
            str,
            pa.Check.isin(["evidenced_value", "lower_bound", "evidenced_zero", "missing"]),
            nullable=False,
        ),
        "source_url": pa.Column(str, nullable=True),
        "notes": pa.Column(str, nullable=False),
    },
    strict=False,
    unique=["zone", "month"],
    name="forecast_dose_panel",
)


def compute_revisions(forecast: pd.DataFrame, horizon: int = HORIZON_YEARS) -> pd.DataFrame:
    """Like-for-like revision of the horizon-year-ahead forecast, per zone-vintage."""
    at_horizon = forecast[forecast["target_year"] == forecast["vintage_year"] + horizon].copy()
    at_horizon = at_horizon[["zone", "vintage_year", "target_year", "forecast_summer_peak_mw"]]

    # The prior vintage's forecast of that SAME target year.
    prior = forecast[["zone", "vintage_year", "target_year", "forecast_summer_peak_mw"]].rename(
        columns={"vintage_year": "prior_vintage", "forecast_summer_peak_mw": "prior_mw"}
    )
    merged = at_horizon.merge(
        prior,
        left_on=["zone", "target_year"],
        right_on=["zone", "target_year"],
        how="left",
    )
    merged = merged[merged["prior_vintage"] == merged["vintage_year"] - 1].copy()
    merged["forecast_revision_mw"] = merged["forecast_summer_peak_mw"] - merged["prior_mw"]
    return merged[
        ["zone", "vintage_year", "target_year", "forecast_summer_peak_mw",
         "prior_mw", "forecast_revision_mw"]
    ].sort_values(["zone", "vintage_year"])


def build(cfg: Config) -> pd.DataFrame:
    ref = REPO_ROOT / "data/reference"
    forecast = pd.read_csv(ref / "pjm_forecast_summer_peak.csv")
    vintages = pd.read_csv(ref / "pjm_forecast_vintages.csv")
    actual = pd.read_csv(ref / "pjm_zone_summer_peak_actual.csv")

    base_year = int(cfg.get("treatment.dose_denominator.base_year", 2014))
    denom = (
        actual.loc[actual["year"] == base_year, ["zone", "metered_summer_peak_mw"]]
        .rename(columns={"metered_summer_peak_mw": "denominator_mw"})
    )

    revisions = compute_revisions(forecast)
    revisions = revisions[revisions["vintage_year"] >= min(BASELINE_VINTAGES)].copy()
    revisions = revisions.sort_values(["zone", "vintage_year"])
    for baseline in BASELINE_VINTAGES:
        col = f"forecast_dose_mw_from{baseline}"
        contrib = revisions["forecast_revision_mw"].where(
            revisions["vintage_year"] >= baseline, 0.0
        )
        revisions[col] = contrib.groupby(revisions["zone"]).cumsum()
    revisions["forecast_dose_mw"] = revisions[f"forecast_dose_mw_from{BASELINE_PRIMARY}"]

    pub = vintages[["vintage_year", "publication_month", "publication_date_status"]]
    revisions = revisions.merge(pub, on="vintage_year", how="left")

    zones = list(cfg.get("markets.pjm_zones", []))
    months = [str(m) for m in expected_months(cfg)]
    grid = pd.MultiIndex.from_product([zones, months], names=["zone", "month"])
    panel = pd.DataFrame(index=grid).reset_index()

    # Attach each vintage at its publication month, then carry it forward. This
    # is a step function by construction, not a fill of unknown values: between
    # publications the market's forecast genuinely is the last one published.
    dose_cols = [f"forecast_dose_mw_from{b}" for b in BASELINE_VINTAGES]
    stamped = revisions.rename(columns={"publication_month": "month"})
    panel = panel.merge(
        stamped[["zone", "month", "vintage_year", "target_year",
                 "forecast_revision_mw", "forecast_dose_mw", *dose_cols]],
        on=["zone", "month"], how="left",
    ).sort_values(["zone", "month"])

    for col in ["vintage_year", "target_year", "forecast_dose_mw", *dose_cols]:
        panel[col] = panel.groupby("zone")[col].ffill()
    # A revision is news in its own month only; it does not persist. The *level*
    # (forecast_dose_mw) is what carries forward.
    panel["forecast_revision_mw"] = panel["forecast_revision_mw"]

    panel = panel.merge(denom, on="zone", how="left")
    panel["forecast_dose_share_2014_peak"] = (
        panel["forecast_dose_mw"] / panel["denominator_mw"]
    )
    for baseline in BASELINE_VINTAGES:
        panel[f"forecast_dose_share_from{baseline}"] = (
            panel[f"forecast_dose_mw_from{baseline}"] / panel["denominator_mw"]
        )

    observed = panel["forecast_dose_mw"].notna() & panel["denominator_mw"].notna()
    panel["value_status"] = np.where(observed, "evidenced_value", "missing")
    panel["source_url"] = np.where(
        observed,
        "https://www.pjm.com/-/media/DotCom/planning/res-adeq/load-forecast/"
        "previous-load-forecast-reports.zip",
        None,
    )
    panel["notes"] = np.where(
        observed,
        f"Cumulative like-for-like revision of the {HORIZON_YEARS}-year-ahead zone "
        f"summer-peak forecast since the {BASELINE_PRIMARY} vintage, as a share of the "
        f"{base_year} metered peak. Stepped at each vintage's published month.",
        "No forecast vintage published on or before this month inside the window, "
        "or no base-year denominator for this zone.",
    )
    panel["vintage_year"] = panel["vintage_year"].astype("Int64")
    panel["target_year"] = panel["target_year"].astype("Int64")
    return panel.sort_values(["zone", "month"]).reset_index(drop=True)


def main() -> None:
    """CLI entry point: forecast-dose treatment: zone-month exposure built from PJM forecast revisions."""
    ap = base_parser("Build the forecast-dose treatment panel from PJM forecast revisions.")
    args = ap.parse_args()
    cfg = load_config(args.config)
    banner(LOG, "PHASE 4.D -- forecast-dose treatment series")

    panel = build(cfg)
    DOSE_SCHEMA.validate(panel, lazy=True)
    out = REPO_ROOT / "data/reference/pjm_forecast_dose_panel.csv"
    panel.to_csv(out, index=False)

    evidenced = panel[panel["value_status"] == "evidenced_value"]
    LOG.info(
        "wrote %s | %d zone-months | evidenced %d (%.0f%%) | zones with any dose %d/%d",
        out.name, len(panel), len(evidenced), 100 * len(evidenced) / max(len(panel), 1),
        int(evidenced.loc[evidenced["forecast_dose_mw"].abs() > 0, "zone"].nunique()),
        panel["zone"].nunique(),
    )
    top = (
        evidenced.sort_values("month").groupby("zone").last()
        .sort_values("forecast_dose_share_from2021", ascending=False)
    )
    LOG.info("final cumulative forecast dose as %% of %s peak "
             "(both baselines; ranked by the 2021 baseline):",
             cfg.get("treatment.dose_denominator.base_year", 2014))
    for zone, row in top.iterrows():
        LOG.info("  %-8s from2015 %+7.1f%%   from2021 %+7.1f%%  (%+8.0f MW)", zone,
                 100 * row["forecast_dose_share_from2015"],
                 100 * row["forecast_dose_share_from2021"],
                 row["forecast_dose_mw_from2021"])


if __name__ == "__main__":
    main()
