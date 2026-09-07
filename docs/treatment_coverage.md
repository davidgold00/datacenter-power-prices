# Treatment coverage: what could be sourced, and what could not

> **Erratum (2026-09-06).** This document states that with *G* treated clusters the wild cluster bootstrap admits only 2^G distinct draws and cannot return a p-value below 2^-G. That is incorrect: the distinct-draw count depends on the total number of clusters (2^20 here), and a large enough effect can produce a small bootstrap p even with one treated cluster. The real limitations, measured in `results/tables/inference_validation.csv`, are that the cluster-robust t over-rejects and the restricted wild bootstrap has little power with one or two treated clusters, and that exact randomization inference over which zone is treated has a floor of 1/20. The design conclusions below stand on those corrected grounds; the original text is kept as the record of the reasoning at the time. See AUDIT.md S2-1.


> **SUPERSEDED IN PART (2026-07-29).** Three claims below are now known to be wrong, and are
> left in place because the reasoning that produced them is part of the record:
>
> 1. **"Exactly one of twenty PJM zones has a documented realised series."** Four do — AEP,
>    COMED, DOM and PSEG — from PJM's own load-forecast accuracy report, which publishes a
>    historical data-center July peak per zone. That source had not been found when this was
>    written.
> 2. **"19 zones with zero dose throughout."** Those zones are **missing**, not zero. Writing
>    them as zero was a defect; see `docs/qa_report.md` §1.1.
> 3. **Dominion's billing-demand series is not the DOM zone series.** It measures the Dominion
>    Energy EDC (3,349 MW in 2024) rather than the DOM zone (4,534 MW); the difference is
>    NOVEC and ODEC. The derived onset of **2018-05 is therefore wrong twice over** — wrong
>    footprint, and monthly precision invented by interpolation. DOM crosses 1.0 GW at
>    **2017-07** on PJM's zone series.
>
> 4. **(added 2026-09-06, audit decisions D1/D2)** "`sample_end: 2024-12`" and "one treated
>    cluster" describe the pre-audit configuration. The estimation sample now runs to
>    **2026-05** (`estimation.sample_end`), with 2024-12 kept as `robustness_sample_end`
>    and reported as the pre-registered-window variant; and with the curation window
>    extended to 2025-12, **two** zones cross 1 GW on PJM's series (DOM 2017-07, AEP
>    2025-07). The synthetic control on DOM is the estimate (`estimation.primary_arm`);
>    DiD is reported as underpowered and DML / causal forest as not estimable, each with
>    its reason in `results/tables/main_estimates.csv`.
>
> Current figures: `RESULTS.md`. Defect log: `docs/qa_report.md`. Audit: `AUDIT.md`.
> Definitions: `docs/decisions.md`.

The treatment variable is cumulative energized data-center load by PJM zone and month.
This document records the search for it — what was found, what was rejected and why, and
the consequence for the design. It exists because the answer materially changes what
this study can be.

## The bar every row had to clear

`data/reference/dc_load_events.csv` is validated by a pandera schema in
`src/data/treatment.py` that requires, per row: a zone, a project name, an
`event_date` matching `YYYY-MM(-DD)`, `mw > 0`, a status, a **resolvable
`source_url`**, and a `source_note`. Rows without provenance are rejected, not imputed.

On top of the schema, I held to one rule: **only figures read directly out of a
retrievable document.** Nothing from a search-engine summary, and nothing interpolated
across sources to improve coverage.

## What was found

| Zone | Series | Span | Status | Verdict |
|---|---|---|---|---|
| **DOM** | Data-center **billing demand**, MW, annual | 2013–2024 actual (2025–2030 forecast, excluded) | ✅ **USED** | Transcribed from slide 6 of Dominion Energy's own "Data Center Forecasting" deck; verified by extracting the slide text directly |

DOM levels used (MW): 2013 462 · 2014 532 · 2015 636 · 2016 753 · 2017 931 ·
2018 1,113 · 2019 1,421 · 2020 1,808 · 2021 2,302 · 2022 2,767 · 2023 3,183 ·
2024 3,584.

Source: [Dominion Energy Virginia, "Data Center Forecasting" (Stan Blackwell), hosted by
the Indiana Utility Regulatory Commission](https://www.in.gov/iurc/files/1.-Data-Center-Forecasting.pdf).

## What was rejected, and why

| Zone / source | What it actually publishes | Why rejected |
|---|---|---|
| **AEP Ohio** | 17,861 MW of *contracted* data-center capacity as of 2026-02-12, coming online progressively through 2035; tariff thresholds (25 MW / 1 MW) | Contracted capacity is not realised load. The widely repeated "100 MW (2020) → 600 MW (2024)" central-Ohio figure appears only in secondary summaries; I could not trace it to a retrievable document, so it is not cited |
| **ComEd** | ICC docket P2025-0893 load-forecast appendix; public figures of 14–28 GW in the large-load queue | The appendix has no data-center historical breakout (checked by text extraction). Queue figures are *requests*, not load |
| **PJM Table B-9b** | Zone-level large-load adjustments to summer peak, all 20 zones | Forward **forecast** covering 2026–2046. Only 6 months overlap the panel window, and it is a forecast even there |
| **PJM prior-vintage load reports** (2023–2026, cached) | One sheet per zone: total zone `PEAK_MW` and `ENERGY_GWH` | Total zone load with **no data-center split**, and each vintage starts in its own forecast year |
| **LBNL "Queued Up"** | Interconnection queue | *Generation* queue, not load. Automated fetch is also blocked by emp.lbl.gov |

## Three measurement caveats on the DOM series

1. **Billing demand is not average load.** It is the demand basis Dominion bills on. The
   same deck describes deriving a *coincident* demand forecast from billing demand using
   historical ratios, so billing demand sits above coincident peak and further above
   average load. Levels are therefore overstated relative to "GW of load"; the growth
   *shape* is the more reliable part.
2. **Annual resolution, interpolated to months.** Each annual increment is split into
   twelve equal monthly events, so the cumulative series has no artificial January step
   for an event study to misread as onset. Within-year timing is interpolated —
   **treatment timing is genuinely resolved to the year, not the month.** The derived
   onset month (2018-05) is an artefact of that interpolation to within roughly ±6
   months.
3. **Right-censored at 2024-12.** 2025 onward is forecast in the source, so no events are
   emitted past 2024-12 and the dose is flat at 3.584 GW across 2025-01…2026-06. Real
   load kept growing, so the last 18 months understate the dose. This is classical
   measurement error in `D` and attenuates any estimate toward zero. **Consider ending
   the estimation window at 2024-12.**

An internal inconsistency worth recording: slide 6 gives 3,584 MW for 2024, slide 9 of
the same deck gives 3,514 MW. Slide 6 is used because it labels the actual/forecast
boundary explicitly. The 70 MW discrepancy is unresolved.

## The consequence for the design

Exactly **one** of twenty PJM zones has a documented realised series. In the rebuilt
panel: 1 treated zone (DOM), onset 2018-05, dose 0.541 → 3.584 GW, and 19 zones with
zero dose throughout.

That is not a staggered-adoption panel, and saying so is more useful than proceeding as
if it were:

- **Staggered DiD / event study** — one treated cluster and one cohort. There is no
  staggering, so Goodman–Bacon has no forbidden weight to find (nothing to decompose).
  Inference collapses: with `G = 1` treated cluster the wild cluster bootstrap floor is
  `2^-1 = 0.5`, so **no p-value below 0.5 is attainable**, whatever the effect size.
- **Double ML on the continuous dose** — the dose is nonzero in one zone only, so it is
  collinear with the DOM zone fixed effect. Not identified with zone fixed effects; only
  identified without them, and then it is confounded by everything zone fixed effects
  were absorbing.
- **Synthetic control on DOM** — now the only credible arm, and the one
  `conf/config.yaml` already names (`estimation.synthetic_control.treated_unit: "DOM"`).
  Pre-period 2015-01…2018-04 is 40 months against the configured
  `synth_min_pre_periods: 18`; the donor pool is 12 non-PJM balancing authorities plus
  19 untreated PJM zones. Inference comes from donor-permutation RMSPE ratios, which do
  not need many treated clusters — which is exactly why the design survives here.

## What would change this

In rough order of value per unit of effort:

1. **AEP Ohio's PUCO case 24-0508-EL-ATA testimony and exhibits.** AEP's own filed
   testimony is the most likely public home of a realised central-Ohio data-center load
   series. Would add a second treated zone if the load crosses 1 GW.
2. **Dominion's IRP appendices filed with the Virginia SCC.** Likely to carry the same
   series at finer granularity, possibly monthly, and from the primary filer rather than
   a presentation hosted elsewhere.
3. **ComEd / Illinois ICC large-load dockets** for a realised series rather than queue
   totals.
4. **PJM's metered load research** — if PJM publishes historical large-load actuals by
   zone anywhere, that single source would replace all of the above.

Absent those, the honest framing is a **single-unit synthetic-control study of Dominion**
with the caveats above, not a twenty-zone panel study.

## Decisions taken (confirmed 2026-07-29)

Both are recorded in `conf/config.yaml` under `estimation`, with the reasoning inline so
the choice travels with the number.

1. **`primary_arm: synthetic_control`.** The synthetic control on DOM is the headline.
   The staggered-DiD, DML and causal-forest arms are listed in `underpowered_arms` and
   reported as explicitly underpowered cross-checks — they still triangulate, but a
   reader must not mistake their p-values for evidence when the attainable floor is 0.5.
2. **`sample_end: 2024-12`.** The estimation sample stops at the last month the treatment
   is *observed* rather than forecast. This drops 360 zone-months (2025-01…2026-06, 18
   months × 20 zones) and takes the estimation panel from 138 to 120 periods. The panel
   file itself still spans the full window — only the estimation sample is truncated, so
   nothing is deleted and the choice is reversible by changing one config key.

The cost is 18 months of post-period. The benefit is that no month in the estimation
sample carries a dose we know to be wrong, which would have attenuated every estimate
toward zero and made the dose-response curve flatten spuriously at the right-hand end.
