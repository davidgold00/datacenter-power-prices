# Donor pool assessment (Part F)

Access date 2026-07-29. All figures computed from
`data/reference/pjm_forecast_dose_panel.csv`, `dc_zone_month_panel.csv` and
`pjm_zone_summer_peak_actual.csv`; nothing here is asserted from memory.

## What changed, and why it matters

The donor-pool question was previously **assumed**: nineteen PJM zones were treated as
untreated controls because no data-center evidence had been found for them. That is the
fabricated-zero error in donor-pool clothing — *no evidence of growth* was being read as
*evidence of no growth*.

PJM's forecast revisions settle it with measurement. Every zone has a complete, official,
dated series, so for the first time the question "did the candidate donors also experience
a data-center demand shock?" has an answer instead of a silence.

**The answer is that they did not, mostly — but four zones clearly did, and one of those
four is the treated unit.**

## Measured exposure, all 20 zones

Cumulative revision to the three-year-ahead summer-peak forecast since the 2021 vintage, as
a share of each zone's fixed 2014 metered peak. Positive = PJM marked the zone up.

| zone | from 2021 | from 2015 | MW (2021 base) | donor verdict |
|---|---|---|---|---|
| **AEP** | **+21.3%** | +11.3% | +4,567 | **exclude — treated** |
| **DAY** | **+14.5%** | −1.3% | +463 | **exclude — treated** |
| **COMED** | **+11.3%** | −12.0% | +2,236 | **exclude — treated** |
| **DOM** | **+8.7%** | −3.2% | +1,629 | **the treated unit** |
| PPL | +4.7% | −1.3% | +314 | caution |
| PECO | +2.3% | −9.0% | +190 | caution |
| PSEG | +1.4% | −7.0% | +134 | acceptable |
| JCPL | +0.4% | −13.5% | +21 | clean |
| PEPCO | +0.3% | −16.2% | +19 | clean |
| ATSI | +0.3% | −10.1% | +33 | clean |
| BGE | −2.1% | −19.1% | −137 | clean |
| RECO | −2.1% | −9.3% | −8 | clean |
| EKPC | −4.0% | +1.4% | −75 | clean |
| DPL | −4.2% | −11.9% | −163 | clean |
| AECO | −4.5% | −14.0% | −109 | clean |
| PENELEC | −4.5% | −17.3% | −125 | clean |
| APS | −6.3% | −11.5% | −507 | clean |
| METED | −7.2% | −13.0% | −204 | clean |
| DUQ | −7.6% | −20.3% | −206 | clean |
| DEOK | −7.7% | −16.6% | −388 | clean |

Ten zones positive, seven above +1%, four above +5%.

## Corroboration: realized load agrees with the forecast ranking

PJM's load-forecast accuracy report carries *realized* data-center July peaks for four zones.
Three of them are among the four most-marked-up zones above — an independent confirmation
from a backward-looking product of what the forward-looking one implies:

| zone | realized DC load, 2024-07 | % of 2014 peak | forecast dose (from 2021) |
|---|---|---|---|
| **DOM** | **4,534 MW** | **24.3%** | +8.7% |
| **AEP** | **839 MW** (1,726 MW in 2025-07) | 3.9% | **+21.3%** |
| COMED | 497 MW | 2.5% | +11.3% |
| PSEG | 265 MW | 2.8% | +1.4% |

Two independent PJM data products identifying the same exposed zones is the strongest
validation available here. It also **hardens the exclusion**: AEP and COMED are not merely
forecast-exposed, they have measured data-center load and cannot serve as donors. PSEG becomes
a fourth marginal case — 2.8% of peak in realized terms, +1.4% in forecast terms — so a
drop-PSEG variant should be reported alongside.

DAY has no realized series (PJM publishes history only where the EDC/LSE supplied it), so its
+14.5% forecast markup is uncorroborated. It is excluded on the forecast evidence alone, which
is the conservative direction.

## Consequences for the synthetic control on DOM

**A 19-zone donor pool is not available.** Three donors — AEP, DAY, COMED — carry
data-center forecast exposure of the same order as DOM's own (+21.3%, +14.5%, +11.3% against
DOM's +8.7%). AEP's is more than double DOM's. Including them violates the requirement that
donors be unaffected by the treatment: a synthetic DOM built partly from AEP would subtract
part of the very shock being measured, biasing the estimate toward zero.

**Recommended donor pool: 15 zones**, dropping AEP, DAY and COMED. Two of the fifteen (PPL
+4.7%, PECO +2.3%) are flagged `caution` and a 13-zone variant excluding them should be
reported alongside. Making that choice visible matters more than which one is headline.

**This cuts the other way too, and it is the more interesting direction.** COMED, DAY and
AEP being independently marked up by PJM means the study is *not* a one-treated-unit problem
in the forecast metric. There are four exposed zones and roughly a dozen clean ones — a real
comparison. That is exactly the variation a single-case design cannot use and a continuous
dose-response design can.

## Non-PJM donors

`conf/config.yaml` also lists 12 non-PJM balancing authorities as candidate donors. **Their
exposure is unmeasured**: PJM's load report covers PJM zones only, and no equivalent
20-vintage zone-level forecast archive has been retrieved for other ISOs. They therefore
sit in the same position the PJM donors were in before this exercise — assumed clean, not
shown clean.

Two of them are known a priori to be data-center growth centres (ERCOT and the
Atlanta/Southeast footprint appear repeatedly in the trade coverage rejected in
`docs/treatment_coverage.md`), which is a reason for suspicion rather than a measurement.
**Recommendation: prefer the within-PJM donor pool for the headline**, and treat non-PJM
donors as a sensitivity whose donors are of unverified cleanliness — stated as such.

## What would improve this

1. **Table B-9b large-load attribution, all vintages.** PJM attributes adjustment MW to
   causes ("data-center load growth", "data-center construction"). Extracting it across
   vintages would replace *revision as a proxy for data-center news* with PJM's own
   attribution. Partially present already in `pjm_forecast_load.csv` (565 rows, 13 zones)
   and worth completing.
2. **Equivalent forecast archives for the non-PJM donors**, to put them on the same footing.
3. **Realized load for AEP and COMED.** Both are now measured as forecast-exposed; realized
   series for them would turn a 1-treated-unit realized design into a 3-unit one.
