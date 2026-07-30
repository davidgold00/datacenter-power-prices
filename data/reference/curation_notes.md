# Treatment curation notes

Access date: 2026-07-29.

## Deliverable layout

The request contains an unresolved schema contradiction:

- The prompt's “Required schema” is a literal placeholder, so it supplies no
  missing sentinel or column contract.
- The repository's actual `EVENTS_SCHEMA` requires one positive-MW **event** per
  row (`zone, project_name, event_date, mw, status, source_url, source_note`).
- The prose requests one row per **zone-month**, including missing values.

One file cannot satisfy both structures. I therefore kept
`data/reference/dc_load_events.csv` compatible with the repository's actual event
schema and created `data/reference/dc_load_zone_month.csv` as the requested
2,880-row observation panel. I did not change code or silently reinterpret missing
values as zero.

The repository loader cumulatively sums events and fills non-event cells with zero.
That behavior is incompatible with the user's zero rule when the event census is
incomplete. The event file must not be used as if it were a complete census of zonal
capacity.

## Judgment calls

1. **Canonical zone identities.** I treated PJM `DLCO`, PJM company label `DQE`,
   and repository `DUQ` as one Duquesne Light zone. I added RECO as the omitted
   twentieth distinct zone. I did not create duplicate DLCO and DUQ observations.
2. **Panel size.** I used the explicit 20-zone, 2013-01 through 2024-12 request:
   2,880 rows. I did not force the unrelated 4,416 count.
3. **Missing sentinel.** Because the prompt omitted its schema, the zone-month CSV
   uses an empty CSV field for missing numeric values and an explicit `value_status`
   field explaining why each is missing.
4. **Confidence on missing rows.** `confidence=A` grades the official source used
   to document the search/withholding, not confidence that load was absent.
   Coverage counts only nonmissing numeric values.
5. **Observed peak versus capacity.** PJM's historical values are actual monthly
   data-center peaks supplied by EDCs/LSEs. They are a realized-load measure, not
   contracted or commissioned nameplate. The distinction is explicit in
   `capacity_basis`.
6. **July means July only.** The workbook's annual historical rows are labeled
   “Historical July Peak.” I placed them only in July. I did not carry them to
   adjacent months or spread annual changes across months.
7. **No chart digitization.** PJM plots monthly 2024/2025 curves in the report but
   does not expose their exact points in the downloadable data workbook. I did not
   infer values from plot coordinates.
8. **PSEG 2024 exclusion.** Although the workbook labels 265.26 MW as a historical
   July peak, the report says PJM lacked 2024 hourly history and put an estimate in
   the annual graph. I treated the narrative caveat as controlling and left the
   value missing.
9. **Project-event role.** Commissioned/delivered critical-capacity events are
   retained only when both capacity and completion timing are explicit. They form
   a partial identified-project inventory, not total zonal load and not an
   automatic step function.
10. **SEC source tier.** A Form 10-K or SEC-filed exhibit is treated as Tier A
    regulatory evidence. A company's own release is Tier B. No aggregator or trade
    press value enters either dataset.
11. **Connection is not energization.** PJM customer tie-line and transmission-work
    dates were excluded when the source gave only requested/ultimate peak demand or
    when the operator still called the facility “in development.”
12. **Current capacity is not a historical event.** Operator pages giving today's
    critical IT MW without a dated phase history were retained only as leads.
13. **Annual utility demand is not monthly load.** Dominion's annual billing-demand
    series was not interpolated, placed in January/December, or substituted for
    the aggregate DOM-zone PJM series.
14. **No implicit zero.** No treatment row contains zero. “No historical data,”
    an absent PJM worksheet, and a zero forecast adjustment are not evidence that
    energized data-center load was zero.
15. **Forecast attribution.** `forecast_load_adjustment_mw` reports PJM's complete
    B-9 adjustment. `forecast_data_center_adjustment_mw` is populated only when
    PJM attributes the entire zonal adjustment to data centers. Mixed rows remain
    missing in the data-center-specific column.
16. **Forecast vintages beyond the outcome window.** I retained retrievable 2025
    and 2026 vintages because the request says “2013 onward” and forecast revisions
    after 2024 are relevant to anticipation tests. They are not treatment values.
17. **Archive citation.** For 2013-2025 forecast rows, `source_url` points to PJM's
    resolvable official previous-reports ZIP and `page_or_table` names the archive
    member and exact table/page. The 2026 rows cite the current official workbook.
18. **Hillsboro.** The widely referenced Hillsboro data-center market is in Oregon,
    outside PJM. No out-of-region local record was imported.
19. **Month-resolution bar.** A quarter-only completion, a current capacity
    snapshot, a grid connection, or a grand-opening date that conflicts with an
    earlier in-service disclosure was not assigned to an arbitrary month.
20. **Composite evidence.** A project whose capacity and commissioning statements
    occur in separate releases was excluded when the releases did not themselves
    resolve the actual energization month. This is why Stream Chicago I is logged
    as a lead but not entered.
21. **Forecast signs.** A B-9 adjustment is a change relative to load already
    embedded in PJM's model, not a physical load level. I preserved PJM's negative
    DOM data-center adjustments in the 2020 and 2021 vintages; they must not be
    interpreted as negative data-center load.

## Coverage and fitness for use

The realized zone-month panel contains 33 nonmissing values:

| Tier | Nonmissing zone-months | Fraction of 2,880 |
|---|---:|---:|
| A | 33 | 1.1458% |
| B | 0 | 0.0000% |
| C | 0 | 0.0000% |

The values are AEP July 2019-2024, COMED July 2014-2024, DOM July 2014-2024,
and PSEG July 2019-2023. All other zone-months are missing, withheld,
structurally pre-integration, or explicitly excluded as estimated.

The project event file is a separate lower-bound inventory: 13 events, nine Tier A
and four Tier B. Those events must not be counted as complete zone-month treatment
coverage or mechanically carried forward as a complete zonal stock.

No estimator should treat the public series as a balanced treatment panel. That
would require either a missing-data-capable design or additional confidential/
public-record data.

## Synthetic-control donor suitability

Every PJM zone is too thin to be certified as a clean donor from this public
treatment series:

- **AEP, COMED, DOM and PSEG** have positive observed data-center peaks and cannot
  be assumed untreated. Their histories are still only isolated July points.
- **AECO, APS, ATSI, BGE, DAY, DEOK, DPL, DUQ/DLCO, EKPC, JCPL, METED, PECO,
  PENELEC, PEPCO, PPL and RECO** have no complete realized series. Missing is not
  zero, so they cannot be certified untreated donors.
- **DOM** is also the natural treated unit, not a donor, and its public project
  inventory is intentionally incomplete.

The donor problem is not that these zones are proven contaminated; it is that the
available evidence cannot prove they are uncontaminated.

## Specific access needed to raise coverage

1. **PJM underlying accuracy-report data.** Exact monthly 2013-2024 EDC/LSE
   historical data-center peak submissions, including the points plotted but not
   included in `2026-accuracy-report.xlsx`, plus the zone/customer inclusion rules.
   PJM should also clarify whether earlier years are revised retrospectively.
2. **BGE withheld history.** The single-customer historical series suppressed on
   printed p. 14 of PJM's accuracy report, released in anonymized/aggregated form.
3. **PSEG 2024 source data.** The missing hourly data referenced on printed p. 30,
   or a utility filing establishing a realized 2024 monthly peak rather than the
   report's estimate.
4. **AEP Ohio/PUCO Case 24-508-EL-ATA.** Confidential/protected workpapers behind
   AEP Ohio Exhibits 2 and 3: monthly existing-customer data-center peaks, executed
   electric-service agreements, ramp schedules, and the customer-to-PJM-zone map.
5. **ComEd ICC Dockets 22-0486/23-0055.** The customer-level response to
   CONSTELLATION-COMED 5.01 and underlying monthly on-peak billing-demand workpapers,
   which were provided only in aggregate or under confidentiality restrictions.
6. **Dominion/SCC and LSE data.** Monthly, customer-level Dominion Energy Virginia
   billing/peak series plus NOVEC, ODEC and REC submissions needed to reconcile the
   utility series to the full DOM zone.
7. **FirstEnergy utilities.** The historical load-adjustment request forms and
   underlying monthly customer peaks for APS, ATSI, JCPL, METED and PENELEC,
   including service-agreement milestones and data-center classification.
8. **Exelon utilities.** The historical load-adjustment submissions and monthly
   customer peaks for AECO, BGE, COMED, DPL, PECO and PEPCO, with confidential
   customers anonymized but consistently identified over time.
9. **PPL, Duquesne, Duke Ohio, AES Ohio, EKPC and RECO.** Utility workpapers behind
   PJM forecast adjustments, large-load tariffs and distribution planning that
   distinguish requests, contracted demand, energized capacity and metered load.
10. **County permit joins.** Bulk permit/occupancy exports from Loudoun, Prince
    William, Franklin County/New Albany and Chicago-area jurisdictions joined to
    electrical service permits showing energized transformer/service MW. Public
    building layers alone lack the capacity field.
11. **Operator historical phase registers.** Archived REIT supplemental tables and
    commissioning certificates that give actual phase completion date and critical
    IT MW. Paywalled Baxtel/Data Center Map/DCD records are useful only as leads
    unless upgraded to a primary or regulatory source.

## Forecast panel notes

`pjm_forecast_load.csv` contains 4,680 unique vintage-target-zone rows:

- 2013-2024 vintages: 20 zones × 16 target years each.
- 2025-2026 vintages: 20 zones × 21 target years each.
- No missing summer-peak forecast values and no duplicate
  `(forecast_vintage_year, target_year, zone)` keys.
- B-9 adjustment zeros are retained because they are explicit published forecast
  values. They do not imply zero realized data-center load.
- The 2013 vintage has no EKPC B-9 adjustment rows because its report predates
  EKPC's June 2013 integration; those 16 adjustment cells are missing rather than
  zero.
- Three DOM data-center adjustments are negative exactly as published (2020
  target 2020: -96 MW; 2021 targets 2021/2022: -221/-114 MW). They are relative
  forecast-model adjustments, not negative physical load.
