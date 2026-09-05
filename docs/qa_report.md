# QA report (Part G)

Checks run 2026-07-29 against the curated files. This records what was verified, what
failed and was fixed, and what remains wrong.

## 1. Defects found and fixed during this build

### 1.1 Fabricated zeros in the treatment panel — **fixed**

`build_treatment_panel` merged curated events onto the full zone-month grid, applied
`fillna(0.0)`, then `cumsum`. Every zone with no curated events therefore received
`dc_load_gw = 0.0` in all 138 months: **2,622 cells asserting, without evidence, that no
data centre existed** — a clean 19-zone control group manufactured out of the absence of
research.

Fixed by accumulating only inside a zone's evidenced span and grading every cell with the
four-state `value_status`. Verified after the fix: 2,501 `missing`, 259 `lower_bound`,
**0 zeros**, 18 zones entirely missing.

### 1.2 Table B-11 mis-parsed as Table B-1 — **fixed**

The de-doubler that collapses PJM's faux-bold headings used a blanket `(.)\1 → \1`, which
turns "Table B-**11**" into "Table B-1" and pulled four unrelated tables into the
extraction. Now only *fully* doubled lines are collapsed.

### 1.3 One zone's forecast path shifted by a year — **fixed**

Table B-1's history block is not a fixed width: most rows carry metered/unrestricted/normal
for the base year, but **ATSI in the 2010 vintage carries only two**, because PJM was still
integrating the zone. Aligning columns left-to-right from a counted header therefore shifted
ATSI's entire 2010-vintage forecast path one year early, and the error surfaced only as a
single empty cell at the far end. Now aligned from the right, where the last target year is
unambiguous. ATSI's 2009 metered peak (12,310 MW) is recovered correctly.

### 1.4 Catastrophic regex backtracking — **fixed**

The row pattern used a repeated numeric group, which backtracks exponentially on the many
near-miss prose lines in these reports; extraction hung rather than finished. Replaced with a
linear split-then-validate.

### 1.5 Eight "downloaded" BRA reports that were HTML error pages — **caught**

PJM serves a **200-status HTML page** for missing media. Guessing a uniform URL pattern
produced eight byte-identical 25,463-byte files with a `.pdf` extension. Caught by checking
the file type rather than the status code; the real paths differ by era and were read off
PJM's own RPM page. **Every PDF used here was type-verified.**

### 1.6 A plausible-looking date heuristic that was wrong — **caught, cell left missing**

Scanning BRA reports for the first date returns **"March 21, 2017" for the 2020/2021,
2021/2022 *and* 2022/2023 reports** — it is a FERC order date discussed in the text. Three
delivery years cannot share one auction date. Conduct dates are now taken only from
unambiguous cover pages (3 of 11) and are otherwise `missing`.

## 2. Cross-verification: two independent derivations agree exactly

The forecast table was transcribed by hand in an earlier pass and extracted programmatically
here. On the **4,680 cells present in both**, agreement is **exact — 0 disagreements**. The
extraction additionally recovers **1,711 cells** from the 2007–2012 vintages that the manual
pass did not cover.

Two independent methods agreeing to the megawatt on 4,680 cells is the strongest evidence
available that neither is systematically misreading these tables.

## 3. Reconciliation gate

`dc_zone_month_panel.csv` is a derived target. Every non-missing cell is re-derived from its
`contributing_ids` and compared to the stored value; any mismatch, any cell with no ids, and
any `missing` cell carrying a value fails the build.

**Result: all 234 non-missing cells reconcile.** A hand-edited value cannot survive this gate,
which is what makes the file regenerable rather than a spreadsheet.

## 4. Zero protocol

**No `evidenced_zero` cells were written.** No source was found that affirmatively
establishes the absence of data-center load in any zone-month. `dc_zero_evidence.csv` does
not exist, and the panel's 90.2% `missing` share is reported as missing.

## 5. Defects found and NOT fixed (outside curation remit)

### 5.1 `sysload_peak_mw` is contaminated

23 of 2,880 rows exceed 10⁶ MW, up to 2.147×10⁹. Even clean-looking rows are wrong at zone
level: RECO reads **417,669 MW** against PJM's measured **389 MW** — a factor of 1,074,
consistent with a balancing-authority quantity broadcast to zones. It is tagged `mediator` so
it never enters *X*, but `reports/panel_profile.md` lists it as available.

**Mitigation:** `pjm_zone_summer_peak_actual.csv` now supplies measured zone peaks for
2006–2025, all 20 zones, from PJM Table B-1. Use it instead.

### 5.2 A footprint error in the earlier DOM series — **found and corrected**

`docs/treatment_coverage.md` treated Dominion Energy's published billing-demand series as
*the DOM zone* series. PJM's accuracy report shows it is not. For 2024:

| series | MW |
|---|---|
| **DOM zone (VEPCO), PJM** | **4,534** |
| — Dominion Energy EDC component | 3,349 |
| — NOVEC component | 1,059 |
| — ODEC component | 137 |
| Dominion's own deck (billing demand) | 3,584 |

The deck's 3,584 MW sits just above the **Dominion Energy EDC component** (3,349 MW),
consistent with billing demand exceeding coincident peak — and roughly **26% below the DOM
zone total**. The missing quarter is two cooperatives inside the zone footprint.

So the earlier series measured a sub-zonal utility service territory while being used as a
zone series: precisely the A9 failure mode ("zone boundary versus utility service territory"),
caught in practice. **Corrected:** the panel now takes DOM from PJM's zone-level series, and
the Dominion deck is retained with `use_in_panel = False` as a shape cross-check only.

The two sources also agree on growth *shape* (both roughly 7× over 2014–2024), which is why
the deck remains useful as corroboration even though its level is wrong for this purpose.

### 5.3 Billing demand is not coincident peak

Retained as a caveat on the cross-check series only. The panel's own measure is PJM's
coincident July peak, which is the quantity that drives scarcity and capacity pricing, and it
shares its basis with the metered denominator — so `dc_load_share_zone_peak` is now a
like-for-like ratio rather than a mixed-basis index.

### 5.4 Slide 6 versus slide 9 in the Dominion deck

Slide 6 gives 3,584 MW for 2024A; slide 9 gives 3,514 MW. Slide 6 is used because it labels
the actual/forecast boundary explicitly. **The conflict is recorded in the source row, not
averaged away.** It now affects only a cross-check series.

### 5.5 A July peak is not a monthly level

The realized series is an **annual July peak**, at most 10 observations per zone in the
window. Carrying it across the other eleven months would assert that January's data-center
demand equals July's. It is therefore placed in July alone, which is why `evidenced_value` is
only 1.3% of cells. **An event study on realized load is annual, not monthly.**

## 6. Threshold sensitivity (A4 §9)

| threshold | treated zones | DOM onset |
|---|---|---|
| 1.0 GW absolute (S2) | 1 | 2018 (year precision) |
| 0.5 GW | 1 | 2016 |
| 2.0 GW | 1 | 2021 |
| max(25 MW, 1% of base peak) | 1 | **always-treated at 2015-01** (636 MW > 187 MW) |
| growth ≥ 1 pp/yr (S3) | 1 | 2019 |

**No threshold in this range changes the treated-zone count from 1.** The brief's stop-and-ask
trigger — a threshold that reassigns cohorts for more than three zones — is not tripped,
because there is only ever one cohort to assign.

## 7. Zone-integration events

ATSI (2011-06), DEOK (2012-01) and EKPC (2013-06) are absent from the earlier forecast
vintages because they had not yet joined PJM — a true structural absence, correctly rendered
as absent rather than zero. **All three predate the 2015-01 window start, so no
zone-integration event falls inside the panel.** That stop-and-ask trigger is not tripped
either.

## 8. Known remaining gaps

| gap | status |
|---|---|
| Realized load for 16 of 20 zones | **missing**. PJM's accuracy report carries historical data-center peaks for AEP, COMED, DOM and PSEG only; the other sixteen sheets have no historical rows, because PJM shows history only where the EDC/LSE supplied it |
| Realized load at monthly resolution | **not published**; July peaks only |
| BRA conduct dates, 7 of 11 delivery years | **missing**; not stated in the reports |
| Forecast vintage used by each BRA, 11 of 11 | **missing**; the January-preceding convention is uncited and so not encoded |
| Non-PJM donor exposure | **unmeasured**; no equivalent forecast archive retrieved |
| Table B-9b data-center attribution, older vintages | partial (565 rows, 13 zones) |
