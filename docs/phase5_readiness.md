# Phase 5 readiness (Part H)

> **Erratum (2026-09-06).** This document states that with *G* treated clusters the wild cluster bootstrap admits only 2^G distinct draws and cannot return a p-value below 2^-G. That is incorrect: the distinct-draw count depends on the total number of clusters (2^20 here), and a large enough effect can produce a small bootstrap p even with one treated cluster. The real limitations, measured in `results/tables/inference_validation.csv`, are that the cluster-robust t over-rejects and the restricted wild bootstrap has little power with one or two treated clusters, and that exact randomization inference over which zone is treated has a floor of 1/20. The design conclusions below stand on those corrected grounds; the original text is kept as the record of the reasoning at the time. See AUDIT.md S2-1.

> **Superseded in part (2026-09-06, audit decisions D1/D2).** This document was written
> against the 2024-12 curation window, where G = 1 under S2. The window was then extended
> to 2025-12: AEP crosses 1 GW at 2025-07, so the realized binary encoding has **two**
> treated clusters, and `estimation.sample_end` is **2026-05** (2024-12 is kept as
> `robustness_sample_end` and reported as the pre-registered-window variant). The
> recommendation itself stands: the synthetic control on DOM is the estimate
> (`estimation.primary_arm`), the binary DiD is a diagnostic reported as underpowered, and
> DML / causal forest are not estimable on the realized dose. Current numbers: `RESULTS.md`.


Written 2026-07-29, after Parts A–G. Every number is computed from the curated files; none
is recalled or estimated.

---

## 1. Treated-cluster count under each specification

This is the section that decides what Phase 5 can honestly report.

### Realized-load specifications

Realized data-center load is now evidenced for **four** zones, from PJM's own load-forecast
accuracy report (`Historical July Peak`, tier A), at **July** resolution:

| zone | evidenced Julys in window | 2015 → 2024 | 2024 as % of 2014 peak |
|---|---|---|---|
| **DOM** | 10 (2015–2024) | 662 → **4,534 MW** | **24.3%** |
| **AEP** | 6 (2019–2024) | 16 → **839 MW** | 3.9% |
| COMED | 10 (2015–2024) | 190 → 497 MW | 2.5% |
| PSEG | 6 (2019–2024) | 205 → 265 MW | 2.8% |

| spec | treatment | treated clusters *G* | onset | wild-bootstrap floor 2⁻ᴳ |
|---|---|---|---|---|
| **S1** | continuous dose | **4 zones with variation** | — | n/a (continuous) |
| **S2** | binary, 1.0 GW absolute | **1** (DOM) | **2017-07** | **0.50** |
| **S3** | binary, growth ≥ 1 pp of 2014 peak/yr | **2** (DOM 2017-07, AEP 2024-07) | staggered | **0.25** |

**Stated plainly, as requested:**

- **S2 gives G = 1. The wild cluster bootstrap cannot return a p-value below 2⁻¹ = 0.50 at
  that count, whatever the effect size, because there are only two distinct Rademacher sign
  assignments. Inference is unavailable.**
- **S3 gives G = 2, floor 2⁻² = 0.25. Also unavailable at conventional levels** — 0.25 is
  above 0.05 — though S3 is the only realized specification with genuine *staggered* timing
  and therefore the only one where Callaway–Sant'Anna has more than one cohort to compare.

**Both are properties of the design, not defects in the data.** No further curation changes
them; only a third and fourth zone crossing a threshold would.

AEP is the zone to watch: it reaches 839 MW in 2024-07 and **1,726 MW in 2025-07**, which is
above the 1.0 GW S2 threshold. That observation falls outside the 2024-12 curation window
(the treatment is right-censored there). **Extending the window to 2025 would make S2's
G = 2.** That is a defensible future revision, not something to reach for now.

### Forecast-dose specification

| spec | treatment | zones with variation | notes |
|---|---|---|---|
| **S4** | continuous forecast dose | **20 of 20** | 10 positive, 7 above +1%, 4 above +5% |
| S4-binary | forecast dose ≥ +5% of 2014 peak | **4** (AEP, DAY, COMED, DOM) | floor 2⁻⁴ = **0.062** |

S4 is the only specification in this study with a complete panel: full coverage, real
cross-sectional spread, and timing set by PJM's own publication dates rather than by our
reconstruction.

**The two metrics agree on who is exposed, which is the strongest validation available.**
The four zones PJM marked up most in forecast (AEP, DAY, COMED, DOM) include three of the
four with realized evidence (AEP, COMED, DOM). Two independent PJM data products, one
forward-looking and one backward-looking, identify the same zones.

---

## 2. Is a synthetic control on DOM the honest primary specification?

**For the realized-load treatment: yes, and it is what I recommend.** With G = 1 under S2
there is no staggered adoption to decompose, no second cohort, and no attainable p-value from
cluster-robust or wild-bootstrap inference. Synthetic control draws inference from donor
permutation (RMSPE ratios), which does not require many treated clusters — which is exactly
why it survives here where DiD does not.

Preconditions:

- **Pre-period.** DOM crosses 1.0 GW at **2017-07**, so the pre-period is 2015-01 … 2017-06 —
  **30 months** against the configured `synth_min_pre_periods: 18`. Adequate but not
  generous, and shorter than the 36 months implied by the earlier annual-precision onset.
  Under the economically correct materiality rule of A4, DOM is *always-treated* and there is
  no pre-period at all; that is reported as a result, not thresholded away.
- **Donor pool: 15 zones, not 19.** AEP, DAY and COMED must be dropped — Part F measures
  their data-center forecast exposure at +21.3%, +14.5% and +11.3% of base peak against DOM's
  +8.7%, and AEP and COMED now additionally have *realized* data-center load. A synthetic DOM
  built partly from AEP would subtract part of the shock being measured. PSEG (realized
  265 MW, 2.8% of peak) is a fourth marginal case: retain with a reported drop-PSEG variant.
- **Outcome.** `retail_price_usd_mwh`, complete for DOM across the window.

**But it should not be the only primary arm.** Part D changed the situation the question was
asked in. The honest headline is **two arms with different estimands**:

| arm | treatment | outcome it speaks to | estimator | inference |
|---|---|---|---|---|
| **A (primary, realized)** | DOM realized dose | retail price | synthetic control, 15 donors | donor permutation |
| **B (primary, anticipatory)** | S4 forecast dose, 20 zones | capacity price | Callaway–Sant'Anna, continuous | cluster bootstrap, 20 zones |

Arm B is closer to price formation for capacity: RPM clears against forecast load, so the
forecast *is* the priced quantity rather than a proxy for it. Arm A speaks to realized
consumption. **They answer different questions and must not be pooled, nor presented as
robustness checks on each other.**

So, to the question as posed — *"I would rather run the right design on one treated unit than
a staggered DiD on a treatment variable that only one zone has"* — the right design on one
treated unit is available and recommended for realized load; and a genuine multi-zone design
is separately available on the forecast metric.

---

## 3. What Phase 5 must not do

1. **Do not run staggered DiD, DML, or causal forest on the realized dose.** G ≤ 2; the dose
   is near-collinear with zone fixed effects; reported p-values would be floored at 0.25–0.50.
   Already listed in `estimation.underpowered_arms`.
2. **Do not treat `lower_bound` cells as levels.** 8.9% of the panel is a bound. They support
   one-sided (monotone) conclusions only: at or above the threshold establishes treatment,
   below it establishes nothing.
3. **Do not fill `missing`.** 89.8% of the realized panel is missing. That is the finding.
4. **Do not interpolate between July observations.** The realized series is a July peak, 10
   observations per zone at most. An event study on it is annual, not monthly.
5. **Do not merge the realized and forecast series** into one treatment column.
6. **Do not use the Dominion deck as a DOM zone series.** It measures the Dominion Energy EDC
   (3,349 MW in 2024) not the DOM zone (4,534 MW); the gap is NOVEC and ODEC. See §5.2 of the
   QA report.
7. **Do not use `sysload_peak_mw`** for anything, including as a denominator. It is
   contaminated (RECO 417,669 MW against a measured 389 MW). Use
   `pjm_zone_summer_peak_actual.csv`.

---

## 4. Honest coverage summary

| dataset | rows | populated | zones covered |
|---|---|---|---|
| `dc_zone_month_panel.csv` | 2,400 | **10.25%** — 1.3% `evidenced_value`, 8.9% `lower_bound`, **0% `evidenced_zero`** | **4 of 20** |
| `dc_zone_level_observations.csv` | 50 | 38 usable, 12 cross-check only | 4 |
| `facility_registry.csv` | 13 facilities | tier A 9, tier B 4 | 2 |
| `pjm_forecast_summer_peak.csv` | 6,392 | **100%**, 20/20 vintages complete | **20 of 20** |
| `pjm_zone_summer_peak_actual.csv` | 387 | 2006–2025 | 20 of 20 |
| `pjm_forecast_dose_panel.csv` | 2,760 | **100%** | **20 of 20** |
| `auction_calendar.csv` | 11 | conduct date 3 evidenced, 1 conflicted, 7 missing; forecast vintage 0/11 | — |

**Zero cells were written as evidenced zeros.** No source affirmatively establishes the
absence of data-center load in any zone-month, so the zero protocol was never satisfied and
`dc_zero_evidence.csv` does not exist.

---

## 5. Verdict

**Proceed — with the estimands the data supports, not the one originally scoped.**

The twenty-zone staggered-DiD study of realized data-center load is not available and will not
become available from public sources: G = 1 at a level threshold, G = 2 on growth, and
inference floors of 0.50 and 0.25 respectively. Two designs *are* available and defensible: a
single-case synthetic control on DOM against 15 measured-clean donors, and a twenty-zone
continuous dose-response on PJM's own forecast revisions.

The treatment dates that matter are real. DOM's levels are PJM's own accounting of realized
zonal data-center load at July resolution; every forecast vintage is dated from its own cover
page; and the four exposed zones are identified concordantly by two independent PJM data
products. The study's value rests on that, and it holds — provided the reported estimand
matches it.
