# Data Dictionary

Every column of every Phase 2 source, with units, provenance, transformation, and
known caveats. Current fetch status for each source is in
[`results/tables/data_coverage.md`](../results/tables/data_coverage.md); this
file describes the *contract* each source meets once fetched.

Conventions used throughout:

- `period` / `month` are `YYYY-MM` strings on a month-start convention.
- Money is US dollars, nominal, not deflated at ingestion. Any deflation happens
  in Phase 3 and is recorded there.
- Raw payloads are immutable under `data/raw/<source>/`, each beside a
  `*.manifest.json` giving endpoint, parameters, UTC fetch time, row count, and
  any dtype coercion applied to make the payload storable.

---

## 1. `data/reference/zone_crosswalk.csv` — the panel join key

Built by [`src/data/crosswalk.py`](../src/data/crosswalk.py). One row per
(analysis unit × state). 101 rows: 20 PJM zones and 12 donor balancing
authorities.

| Column | Unit | Source / transformation |
|---|---|---|
| `unit` | identifier | PJM transmission zone code, or donor BA code |
| `unit_name` | text | Human-readable name of the zone or BA |
| `unit_kind` | enum | `pjm_zone` \| `donor_ba` |
| `eia_ba_code` | identifier | EIA balancing authority code (`PJM` for all zones) |
| `eia_subba_code` | identifier | EIA-930 PJM sub-region code (`DOM`, `AE`, `CE`, …); **verified against live EIA metadata by `src/data/eia.py --describe`** |
| `state` | 2-letter | State/DC the unit serves |
| `state_fips` | 2-digit | Census state FIPS |
| `noaa_location_id` | text | `FIPS:<state_fips>`, the NOAA CDO location id |
| `census_division` | 1–9 | Census division, for joining EIA STEO degree days |
| `census_division_name` | text | e.g. `South Atlantic` |
| `population` | persons | Census population of the counties the unit's utilities serve |
| `residential_customers` | count | EIA-861 residential customers, utility × state |
| **`pop_weight`** | fraction | **The weight used for state→zone joins.** Sums to 1 per unit |
| `weight_customers` | fraction | Customer-share basis (primary; see below) |
| `weight_county_pop` | fraction | County-population basis (sensitivity) |
| `n_counties` | count | Counties in the unit's footprint in that state |
| `n_utilities` | count | Utilities resolved for the unit |
| `donor_flag` | 0/1 | 1 = synthetic-control donor pool member |
| `weight_basis` | text | Which basis filled `pop_weight` for this row |
| `weight_source` | text | Full provenance string (EIA-861 vintage × Census vintage) |

### How `pop_weight` is derived, and why

State-level series (retail price, degree days) must be allocated to PJM zones,
which are sets of utilities rather than political boundaries. Two bases are
computed; **residential customers is primary** (`data.crosswalk.primary_weight_basis`).

- **`weight_customers`** — EIA-861 `Sales_Ult_Cust` residential customers by
  utility × state. Reported exactly per state. In restructured states the
  incumbent wires utility reports *Bundled* (default service) and *Delivery*
  (customers who shop) as disjoint sets; both are summed. Competitive suppliers
  report *Energy* and are excluded, so no customer is double-counted.
- **`weight_county_pop`** — Census population of the counties in EIA-861
  `Service_Territory`. Kept as a sensitivity.

The two disagree materially, which is why the choice is documented rather than
assumed. EIA-861 records service territory at **whole-county** granularity even
where a utility serves only part of a county, which inflates states a utility
barely touches. The clearest case is the flagship treated unit:

| Basis | DOM Virginia | DOM North Carolina |
|---|---:|---:|
| County population | 0.834 | 0.166 |
| **Residential customers (used)** | **0.956** | **0.044** |

Dominion serves ~107k North Carolina customers against ~2.36M in Virginia, so
the customer basis is the accurate one. The county basis also breaks down for
donor BAs: WAPA carries SPP's BA code across the West and would have assigned
SPP a 31% California weight despite having zero retail customers there. States
where a unit has no retail presence are dropped and the remaining weights
renormalized; the drops are logged.

**Caveats.** (1) The footprint is a single vintage (EIA-861 2023) held fixed
across the 2015–2026 panel; territory changes within the window are not tracked.
(2) EIA-861 2023 is the newest vintage in which FirstEnergy's four Pennsylvania
operating companies report separately — they merged into one EIA utility in
2024, which would collapse the METED, PENELEC, ATSI, and APS boundaries.
(3) EKPC is a generation & transmission cooperative with no retail territory; its
footprint is resolved as the 16 Kentucky distribution cooperatives reporting BA
Code = PJM, which matches its documented membership exactly.
(4) 31 of 11,787 service-territory rows (0.26%) had no county population match;
Connecticut resolves against the 2010–2020 Census vintage because the 2020–2024
vintage replaced CT counties with planning regions.

---

## 2. EIA Open Data API v2 — [`src/data/eia.py`](../src/data/eia.py)

All routes are self-describing. `python -m src.data.eia --describe` prints each
route's live facets, data columns, frequency, and period range and reconciles
them against config before any bulk pull. Drift is reported, not absorbed.

### 2.1 `retail_sales` — EIA-861M — **headline outcome**

Route `electricity/retail-sales`, monthly, faceted by `stateid` × `sectorid`.
Key: (`period`, `stateid`, `sectorid`).

| Column | Unit | Transformation / caveat |
|---|---|---|
| `period` | YYYY-MM | As returned |
| `stateid` | 2-letter | Facet value |
| `sectorid` | enum | `RES` (headline), `COM`, `IND`, `ALL` |
| `price_cents_kwh` | ¢/kWh | Raw `price` field, unmodified |
| **`retail_price_usd_mwh`** | $/MWh | `price_cents_kwh × 10`. **The headline outcome** |
| `sales_mwh` | MWh | Raw `sales` |
| `revenue_musd` | million $ | Raw `revenue` |
| `customers` | count | Raw `customers` |

*Caveat.* EIA-861M is a **state × sector** series, not a zone series. It reaches
zone level only through the crosswalk's `pop_weight`, so a multi-state zone's
price is a weighted average of state prices and cannot reflect within-state
variation across zones. EIA-861M also publishes with roughly a two-month lag, so
the realized `date_max` will trail the configured window end.

### 2.2 `henry_hub` — natural gas spot — dominant confounder

Daily series aggregated to monthly. Key: (`period`).

| Column | Unit | Transformation |
|---|---|---|
| `period` | YYYY-MM | Derived from daily `period` |
| `henry_hub_usd_mmbtu` | $/MMBtu | Mean of daily spot within the month |
| `n_daily_obs` | count | Daily observations behind the mean; guards thin months |

*Caveat.* The exact series id is discovered from live metadata rather than
assumed; the configured `RNGWHHD` is a starting hypothesis reconciled at fetch time.

### 2.3 `rto_region` — EIA-930 hourly demand — confounder / context

Route `electricity/rto/region-data`, hourly, faceted by `respondent` × `type`.
Fetched one respondent-year per cached chunk and resumable. Raw hourly is
retained for the later hourly panel; `load()` returns the monthly aggregate.
Key: (`period`, `respondent`, `type`).

| Column | Unit | Transformation |
|---|---|---|
| `period` | YYYY-MM | Month of the hourly timestamp |
| `respondent` | BA code | Facet value |
| `type` | enum | `D` demand, `NG` net generation, `TI` total interchange, `DF` demand forecast |
| `value_mwh` | MWh | **Sum** of hourly values within the month |
| `n_hours` | count | Hours behind the sum; a short month signals a gap |

*Caveat — causal, not just descriptive.* `total_system_load_mwh` derived from
`type = D` **includes data-center load**, making it a mediator of the treatment
rather than a confounder. Conditioning on contemporaneous total load would block
the causal channel and bias the estimate toward zero. Phase 3 must either exclude
it or use a lagged/pre-treatment construction; see `docs/methodology.md`.

*Caveat — coverage.* **EIA-930 begins 2019-01, not 2015-01.** Confirmed against
live route metadata on 2026-07-28 (`python -m src.data.eia --describe`). The
panel window is deliberately kept at 2015-01 .. 2026-06 to preserve the full
pre-treatment retail-price history that identifies the synthetic control, so the
demand and fuel-share confounders are **structurally missing for 2015-01 ..
2018-12** — roughly a third of the window. Consequences Phase 3 must honor:

- The coefficient-stability table runs the `demand` and `supply` confounder
  blocks on the 2019+ subsample; the `fuel` (Henry Hub) and `weather` blocks run
  on the full window.
- These months are **missing, not zero**. Any imputation must be explicit and
  reported; filling them with zeros would fabricate a demand collapse.
- Fetches are clamped to `data.eia.tables.*.available_from` so no request is
  issued for a period the source cannot serve.

### 2.4 `rto_fuel` — EIA-930 generation by fuel — confounder

Same chunking as 2.3. Key: (`period`, `respondent`, `fueltype`).

| Column | Unit | Transformation |
|---|---|---|
| `period` | YYYY-MM | Month of the hourly timestamp |
| `respondent` | BA code | Facet value |
| `fueltype` | enum | `COL`, `NG`, `NUC`, `WND`, `SUN`, `WAT`, `OIL`, `OTH` |
| `generation_mwh` | MWh | Sum of hourly generation |
| `n_hours` | count | Hours behind the sum |

`fuel_shares()` derives `gas_share`, `coal_share`, `nuclear_share`, and
`renewable_share` (= WND + SUN + WAT) as fractions of monthly total generation.

### 2.5 `steo_degree_days` — weather confounder (preferred source)

STEO monthly population-weighted degree days by census division. Series ids are
**discovered from live facet metadata**, not hardcoded. Key: (`period`, `series_id`).

| Column | Unit | Transformation |
|---|---|---|
| `period` | YYYY-MM | As returned |
| `series_id` | text | STEO series id |
| `region` | text | Census division parsed from the series id |
| `measure` | enum | `heating` \| `cooling` |
| `degree_days` | degree-days | As returned; already population weighted |

Preferred over NOAA because it arrives population-weighted and joins to
`census_division` in the crosswalk without further assumptions. Its limitation is
geographic resolution: census division, not state.

---

### 2.6 `installed_capacity` — EIA-860M operable generators — supply confounder

Added in Phase 3. Generator-level operable inventory: `stateid`, `county`,
`balancing_authority_code`, `energy_source_code`, `status`, `nameplate-capacity-mw`.
Quarterly snapshots (Jan/Apr/Jul/Oct), 2014-01 through the latest published month.

| Column | Unit | Source / transformation |
|---|---|---|
| `period` | YYYY-MM | Snapshot month |
| `stateid`, `county` | identifier | Generator location; the join key to the zone × county map |
| `balancing_authority_code` | identifier | Restricts PJM zone assignment to PJM generators |
| `energy_source_code` | code | Mapped to `fuel_group` ∈ gas/coal/nuclear/renewable/other |
| `status` | code | Filtered to operable (`OP`, `SB`, `OA`, `OS`) |
| `nameplate_capacity_mw` | MW | Nameplate rating |

**Why this and not `rto_fuel`.** `rto_fuel` is *realized generation*, which responds
to load within the hour — and load contains the treatment, making it a mediator.
Installed nameplate capacity is slow-moving and largely pre-determined, so it is
admissible in `X` at a lag. See [`docs/dag.md`](dag.md) §3.3.

**Why 2014 and not 2015.** The shares enter `X` lagged 12 months, so without 2014
snapshots the whole of 2015 would drop out of the estimation sample.

**Why snapshots and not reconstruction.** Generators retired mid-sample — exactly
the coal retirements that drive zonal price levels — have already dropped out of the
current inventory, so the fleet cannot be reconstructed backwards from the latest
vintage's operating dates.

### 2.7 `data/reference/zone_county_map.csv` — zone × county service territory

Written by `python -m src.data.crosswalk --county-map` from the same EIA-861
service-territory data as the crosswalk. 737 zone × county rows over 557 counties.

| Column | Unit | Source / transformation |
|---|---|---|
| `unit`, `state`, `county`, `ckey` | identifier | Zone and its normalized county key |
| `county_weight` | fraction | Sums to 1 within (state, county) |
| `n_zones_claiming` | count | How many zones' territories cover this county |
| `weight_basis` | enum | `residential_customers`, or `equal_split` where no claimant reports customers |

**Why county and not state.** Assigning generators by state would give all five
Pennsylvania zones one identical fleet mix and all three New Jersey zones another,
destroying most of the zone-time variation that makes `gas_cost_exposure` a useful
control.

**The caveat.** 46% of zone × county rows sit in counties claimed by more than one
zone, split by the claiming zones' residential-customer shares. Capacity attribution
is therefore a weighted approximation, not a measurement.

---

## 3. PJM — [`src/data/pjm.py`](../src/data/pjm.py)

### 3.1 `capacity` — RPM Base Residual Auction — **the 10× story**

Parsed from PJM's **published** BRA workbooks; no API key needed. Delivery years
run 1 June – 31 May. Key: (`zone`, `delivery_year`).

| Column | Unit | Transformation |
|---|---|---|
| `zone` | identifier | PJM zone |
| `delivery_year` | YYYY-YYYY | e.g. `2025-2026` |
| `delivery_start` / `delivery_end` | YYYY-MM | June of the first year / May of the second |
| `capacity_price_usd_mwday` | $/MW-day | Zone clearing price |
| `priced_lda` | text | The LDA whose price the zone took |
| `price_basis` | enum | `pricing_points_sheet` \| `lda_nesting` |
| `source_file` | filename | Workbook the row came from |

**Zone prices are never inferred by us.** Newer workbooks carry a `Pricing Points`
sheet listing `<ZONE>_LDA_CP` directly (`price_basis = pricing_points_sheet`).
Older workbooks carry a `Preliminary Zonal Results` table giving each zone's
LDA1/LDA2/LDA3 nesting as PJM publishes it; we take the most specific LDA that
has a clearing price in that year's Summary sheet (`price_basis = lda_nesting`).

*Coverage caveat.* Delivery years 2015/16, 2016/17, and 2017/18 are **not
retrievable** — PJM no longer serves them at a resolvable URL. Capacity data
therefore begins 2018/19 (June 2018) while the panel begins January 2015.

### 3.2 `da_lmp` — day-ahead hourly zonal LMP — mechanism outcome

Data Miner 2 feed `da_hrl_lmps`, filtered to `type = ZONE`, one cached chunk per
year, resumable. Raw hourly retained; monthly mean on load. Key: (`period`, `zone`).

| Column | Unit | Transformation |
|---|---|---|
| `period` | YYYY-MM | Month of `datetime_beginning_ept` |
| `zone` | identifier | PJM zone |
| `lmp_usd_mwh` | $/MWh | Mean of hourly `total_lmp_da` |
| `congestion_usd_mwh` | $/MWh | Mean of hourly `congestion_price_da` |
| `loss_usd_mwh` | $/MWh | Mean of hourly `marginal_loss_price_da` |
| `n_hours` | count | Hours behind the mean |

*Caveat.* A simple hourly mean is not load-weighted, so it understates the price
actually paid when load and price covary. A load-weighted variant should be built
in Phase 3 from the retained hourly cache.

---

## 4. Treatment intensity — [`src/data/treatment.py`](../src/data/treatment.py)

### 4.1 `data/reference/dc_load_events.csv` — curated, fully cited

| Column | Unit | Requirement |
|---|---|---|
| `zone` | identifier | Must be a configured PJM zone |
| `project_name` | text | Project or campus identifier |
| `event_date` | YYYY-MM(-DD) | Date of the event |
| `mw` | MW | Nameplate/contracted load, > 0 |
| `status` | enum | `queued`/`requested`/`announced`/`under_construction` → request variant; `energized`/`operational`/`in_service` → energized variant |
| `source_url` | URL | **Mandatory.** Rows without a resolvable `http(s)` URL are rejected |
| `source_note` | text | What the source says, in one line |

### 4.2 `data/processed/treatment_panel.parquet` — zone × month

Built by `build_treatment_panel_from_curated` in
[`src/data/treatment.py`](../src/data/treatment.py) from two reconciliation-gated
curated inputs: `data/reference/dc_zone_month_panel.csv` (realized; `make dc-panel`)
and `data/reference/pjm_forecast_dose_panel.csv` (anticipatory; `make forecast-dose`).
The events-only construction (`build_treatment_panel`) remains as the fallback and
the unit-test fixture.

| Column | Unit | Transformation |
|---|---|---|
| `zone` / `month` | identifier / YYYY-MM | Full 20 × 138 grid |
| `dc_load_gw` | GW | **Realized D.** PJM's zonal data-center *Historical July Peak* (census quality, tier A), evidenced values only. Populated in **July** of each observed year for AEP (2019–24), COMED (2015–24), DOM (2015–24), PSEG (2019–24); missing everywhere else. A July peak is not a monthly level, so it is not carried across months (QA §5.5). |
| `dc_load_gw_energized` | GW | Alias of `dc_load_gw` under the primary (energized) variant |
| `dc_load_gw_request` | GW | Entirely missing: no request-dated events curated. The forecast dose plays the anticipatory role. |
| `dc_load_gw_lower_bound` | GW | Sum of named, cited facility phases (`dc_load_events.csv`). A **lower bound**, kept apart from `dc_load_gw` |
| `dc_load_share_zone_peak` | fraction | `dc_load_gw` ÷ fixed 2014 metered zone summer peak (A3) |
| `value_status` | enum | `evidenced_value` / `lower_bound` / `evidenced_zero` / `missing` per cell (A6); renamed `dc_load_value_status` in the monthly panel |
| `treatment_cohort` | YYYY-MM | First month an evidenced value **or** a lower bound reaches `treatment.threshold_gw` (1.0 GW): DOM at **2017-07** |
| `treated_post` | 0/1/null | 1 at and after the cohort; 0 only where an evidenced value sits below the threshold; null where undetermined |
| `n_events_cumulative` | count | Named facility phases behind the cell; a thinness indicator (collider, never a control) |
| `forecast_dose_gw` | GW | **Anticipatory D (S4).** Cumulative like-for-like revision to PJM's 3-year-ahead zonal summer-peak forecast since the 2015 vintage, stepped at each vintage's publication month. Complete, all 20 zones |
| `forecast_dose_gw_from2021` | GW | Same, cumulated from the 2021 vintage (pre-registered sensitivity baseline) |
| `forecast_dose_share_from2015` / `_from2021` | fraction | The two baselines ÷ fixed 2014 metered zone peak |
| `forecast_revision_mw` | MW | The single-vintage revision in its publication month only |
| `forecast_vintage_year` | year | Which vintage the month's dose comes from |

**Coverage (2015-01 … 2024-12 curation window, 20 × 120 cells):** realized
`evidenced_value` 32 cells (1.3%), `lower_bound` 214 (8.9%), `missing` 2,154 (89.8%),
`evidenced_zero` **0** — no source establishes the absence of data-center load in
any zone-month. Forecast dose: 100%. Months after 2024-12 are missing for the
realized series (right-censored by the curation window) and populated for the
forecast dose through 2026-06.

### 4.3 `data/reference/pjm_large_load_forecast.csv` — PJM Table B-9b

PJM's own quantification of data-center-driven load, at exactly the zone
granularity the panel needs. 5,040 rows: 20 zones × 2026-01 .. 2046-12.

| Column | Unit | Source / transformation |
|---|---|---|
| `zone` | identifier | PJM zone (PJM's labels mapped via `zone_aliases`: `AE`→AECO, `VEPCO`→DOM, `DQE`→DUQ, `DUKE`→DEOK, `PENLC`→PENELEC, `PL`→PPL, `PS`→PSEG, `DAYTON`→DAY). `UGI` is not an analysis zone and is excluded |
| `month` | YYYY-MM | Melted from the zone × calendar-month × forecast-year grid |
| `large_load_mw` | MW | Total large-load adjustment, as published |
| `large_load_gw` | GW | `large_load_mw ÷ 1,000` |
| `vintage` | year | Load report edition the figures came from (2026) |
| `series_kind` | enum | Always `forecast` — enforced by schema and test |
| `source_url` | URL | The workbook the row came from |

> **This is a forward FORECAST, not realized history.** The current vintage
> begins in its own forecast year, so only **6 months (2026-01 … 2026-06)**
> fall inside the panel window. It **cannot** serve as the realized-load
> treatment for the retail-price panel.

Where it *is* the right measure: the **capacity** outcome. RPM auctions procure
against PJM's forecast load rather than realized load, so forecast large load is
the causally relevant driver of capacity clearing prices.

Prior-vintage load reports (2023–2026) are cached under
`data/raw/treatment/pjm_forecast/` so Phase 3 can difference successive vintages
into a dated "forecast revision" series if that design is adopted. Note the
published note on the source table: values exclude Peak Shaving Adjustments.

Scale check, `large_load_gw` at each horizon:

| Zone | 2026 | 2030 | 2035 |
|---|---:|---:|---:|
| DOM | 7.30 | 14.06 | 22.59 |
| AEP | 3.37 | 9.13 | 17.00 |
| COMED | 1.01 | 5.85 | 10.85 |
| PPL | 0.23 | 5.41 | 6.30 |

### 4.4 LBNL "Queued Up" interconnection queue — context, not treatment

Generation-queue context only; the generation queue systematically under-captures
*load*. `emp.lbl.gov` serves static files but blocks automated requests to its
HTML pages, so the file could not be located automatically. Documented fallback:
download by hand to `data/raw/treatment/lbnl_queues_latest.xlsx`, or add the exact
static URL to `data.treatment_data.lbnl.file_urls` to automate it.

---

## 5. NOAA CDO — [`src/data/noaa.py`](../src/data/noaa.py) — fallback weather only

Built but **not activated**: EIA STEO degree days (§2.5) are preferred. Use only
if census-division resolution proves too coarse. GSOM, `datatypeid = HTDD, CLDD`,
`locationid = FIPS:<state>`, throttled well inside NOAA's 5 req/s and 10,000/day
limits with the daily budget tracked.

| Column | Unit | Transformation |
|---|---|---|
| `period` | YYYY-MM | Month of the GSOM record |
| `state_fips` | 2-digit | Parsed from the FIPS location id |
| `datatype` | enum | `HTDD` \| `CLDD` |
| `degree_days` | degree-days | Standard units; mapped to zones via `pop_weight` |

---

## 6. `data/reference/imm_attribution.csv` — [`src/data/imm.py`](../src/data/imm.py)

Published Monitoring Analytics figures our estimate is checked against in Phase 6.

| Column | Unit | Notes |
|---|---|---|
| `metric` | text | What the figure measures |
| `value_usd` | US$ | Absolute dollars, not billions |
| `period` | text | Auction or delivery-year range |
| `source_document` | text | Publisher and reporting outlet |
| `source_url` | URL | Mandatory and resolvable |
| `page` | text | Page in the primary document, where confirmed |
| `verification_status` | enum | `primary_verified` \| `secondary_reported` |
| `note` | text | Exactly what the figure covers |

**All four rows are currently `secondary_reported`** — sourced from trade press
reporting the IMM's figures, with page references in the primary Monitoring
Analytics *State of the Market* report still open. Note that the $9.3B (2025/26
price increase) and $6.3B (most recent auction) figures are **different metrics
for different auctions** and must not be conflated.

---

## 7. `data/processed/panel_monthly.parquet` — the estimation panel

Built by [`src/features/panel_build.py`](../src/features/panel_build.py) (`make panel`). One row per (`zone`, `period`): **4,416 rows x 87 columns**, 32 units x 138 months, 2015-01 to 2026-06.

The **role** column below is authoritative and comes from [`data/reference/causal_roles.csv`](../data/reference/causal_roles.csv); the reasoning behind each role is in [`docs/dag.md`](dag.md). The control set `X` is *exactly* the `confounder` rows — nothing else may be conditioned on, and [`tests/test_no_bad_controls.py`](../tests/test_no_bad_controls.py) enforces it.

### Keys and metadata

| Column | Unit | Role | Source | Transform | Missing-data rule |
|---|---|---|---|---|---|
| `zone` | — | `key` | data/reference/zone_crosswalk.csv | — | — |
| `period` | YYYY-MM | `key` | computed in src/features/panel_build.py | — | — |
| `month` | YYYY-MM | `key` | computed in src/features/panel_build.py | — | — |
| `month_date` | timestamp | `meta` | computed in src/features/panel_build.py | — | — |
| `month_num` | — | `meta` | computed in src/features/panel_build.py | — | — |
| `year` | — | `confounder` | computed in src/features/panel_build.py | — | — |
| `time_idx` | — | `key` | computed in src/features/panel_build.py | — | — |
| `unit_name` | — | `meta` | data/reference/zone_crosswalk.csv | — | — |
| `unit_kind` | — | `meta` | data/reference/zone_crosswalk.csv | — | — |
| `eia_ba_code` | — | `meta` | data/reference/zone_crosswalk.csv | — | — |
| `donor_flag` | — | `meta` | data/reference/zone_crosswalk.csv | — | — |
| `n_states_in_zone` | — | `meta` | data/reference/zone_crosswalk.csv | — | — |
| `cohort` | — | `treatment` | data/reference/dc_load_events.csv -> src/data/treatment.py | — | — |
| `row_complete_core` | — | `meta` | computed in src/features/panel_build.py | — | — |
| `row_estimable` | — | `meta` | computed in src/features/panel_build.py | — | — |

### Outcomes

| Column | Unit | Role | Source | Transform | Missing-data rule |
|---|---|---|---|---|---|
| `retail_price_usd_mwh` | $/MWh | `outcome` | EIA-861M, state x sector, customer-weighted to zones | cents/kWh x 10; weights renormalized over reporting states each month | NEVER imputed; missing rows fail row_complete_core |
| `retail_price_com_usd_mwh` | $/MWh | `outcome` | EIA-861M, state x sector, customer-weighted to zones | as above, commercial sector | NEVER imputed |
| `retail_price_ind_usd_mwh` | $/MWh | `outcome` | EIA-861M, state x sector, customer-weighted to zones | as above, industrial sector | NEVER imputed |
| `log_retail_price` | log $/MWh | `outcome` | computed in src/features/panel_build.py | natural log; non-positive values -> missing | — |
| `retail_price_usd_mwh_winsor` | $/MWh | `outcome` | computed in src/features/panel_build.py | clipped to the 1st/99th percentile -- ROBUSTNESS ONLY | — |
| `capacity_price_usd_mwday` | $/MW-day | `outcome` | PJM RPM Base Residual Auction, delivery year expanded to months | delivery-year clearing price broadcast to its 12 delivery months | NEVER imputed |
| `capacity_price_source_vintage` | — | `meta` | PJM RPM Base Residual Auction, delivery year expanded to months | — | — |
| `priced_lda` | — | `collider` | PJM RPM Base Residual Auction, delivery year expanded to months | — | — |

### Treatment (D)

| Column | Unit | Role | Source | Transform | Missing-data rule |
|---|---|---|---|---|---|
| `dc_load_gw` | GW | `treatment` | data/reference/dc_zone_month_panel.csv (PJM accuracy report July peaks) -> src/data/treatment.py | evidenced values only; July of each observed year, 4 zones | NEVER imputed; missing is not zero |
| `dc_load_gw_energized` | GW | `treatment` | as above | alias of the primary variant | NEVER imputed |
| `dc_load_gw_request` | GW | `treatment` | (no request-dated events curated) | entirely missing | NEVER imputed |
| `dc_load_gw_lower_bound` | GW | `treatment` | data/reference/dc_load_events.csv -> dc_zone_month_panel.csv | sum of named facility phases; a lower bound | NEVER imputed |
| `dc_load_share_zone_peak` | fraction | `treatment` | derived | dc_load_gw ÷ fixed 2014 zone summer peak | — |
| `dc_load_value_status` | enum | `meta` | src/data/treatment.py | evidence state per cell (A6) | — |
| `treated_post` | — | `treatment` | src/data/treatment.py | 1 from the threshold crossing; 0 only where evidenced below; null otherwise | — |
| `n_events_cumulative` | — | `collider` | data/reference/dc_load_events.csv -> src/data/treatment.py | — | — |
| `forecast_dose_gw` | GW | `treatment` | data/reference/pjm_forecast_dose_panel.csv -> src/data/treatment.py | cumulative 3-yr-ahead forecast revision since the 2015 vintage; stepped at publication month | step function by construction; never filled |
| `forecast_dose_gw_from2021` | GW | `treatment` | as above | 2021-baseline sensitivity | — |
| `forecast_dose_share_from2015` | fraction | `treatment` | as above | ÷ fixed 2014 zone peak | — |
| `forecast_dose_share_from2021` | fraction | `treatment` | as above | ÷ fixed 2014 zone peak | — |
| `forecast_revision_mw` | MW | `treatment` | as above | single-vintage news, publication month only | — |
| `forecast_vintage_year` | year | `meta` | as above | provenance | — |
| `forecast_dose_gw_l12` / `_l24` / `_l36` | GW | `treatment` | computed in src/features/panel_build.py | annual lags of the forecast dose, strictly backward-looking | — |
| `dc_load_gw_l1` | — | `treatment` | computed in src/features/panel_build.py | — | — |
| `dc_load_gw_l2` | — | `treatment` | computed in src/features/panel_build.py | — | — |
| `dc_load_gw_l3` | — | `treatment` | computed in src/features/panel_build.py | — | — |
| `dc_load_gw_l4` | — | `treatment` | computed in src/features/panel_build.py | — | — |
| `dc_load_gw_l5` | — | `treatment` | computed in src/features/panel_build.py | — | — |
| `dc_load_gw_l6` | — | `treatment` | computed in src/features/panel_build.py | — | — |

### Confounders (X) -- the ONLY columns any estimator may control for

| Column | Unit | Role | Source | Transform | Missing-data rule |
|---|---|---|---|---|---|
| `henry_hub_usd_mmbtu` | $/MMBtu | `confounder` | EIA natural-gas futures, national monthly mean | — | left missing and logged if absent; never filled |
| `gas_cost_exposure` | $/MMBtu x share | `confounder` | computed in src/features/panel_build.py | henry_hub_usd_mmbtu x installed_gas_capacity_share (already lagged 12m) | — |
| `cooling_degree_days` | degree-days | `confounder` | NOAA GSOM state degree days, customer-weighted to zones | station mean within state, then customer-weighted to zones | linear interpolation across ISOLATED single-month gaps only; flagged |
| `heating_degree_days` | degree-days | `confounder` | NOAA GSOM state degree days, customer-weighted to zones | station mean within state, then customer-weighted to zones | linear interpolation across ISOLATED single-month gaps only; flagged |
| `installed_gas_capacity_share` | — | `confounder` | EIA-860M generator inventory, county-mapped to zones | nameplate MW by fuel / total, LAGGED 12 MONTHS | carried from the nearest quarterly snapshot; flagged |
| `installed_coal_capacity_share` | — | `confounder` | EIA-860M generator inventory, county-mapped to zones | nameplate MW by fuel / total, LAGGED 12 MONTHS | carried from the nearest quarterly snapshot; flagged |
| `installed_nuclear_capacity_share` | — | `confounder` | EIA-860M generator inventory, county-mapped to zones | nameplate MW by fuel / total, LAGGED 12 MONTHS | carried from the nearest quarterly snapshot; flagged |
| `installed_renewable_capacity_share` | — | `confounder` | EIA-860M generator inventory, county-mapped to zones | nameplate MW by fuel / total, LAGGED 12 MONTHS | carried from the nearest quarterly snapshot; flagged |
| `month_of_year` | — | `confounder` | computed in src/features/panel_build.py | — | — |
| `season` | — | `confounder` | computed in src/features/panel_build.py | — | — |
| `summer_peak` | — | `confounder` | computed in src/features/panel_build.py | — | — |

### Mediators -- kept for mechanism analysis, FORBIDDEN in X

| Column | Unit | Role | Source | Transform | Missing-data rule |
|---|---|---|---|---|---|
| `sysload_total_mwh` | MWh | `mediator` | EIA-930 hourly demand by balancing authority, monthly aggregate | sum of hourly EIA-930 demand within the month | — |
| `sysload_peak_mw` | MW | `mediator` | EIA-930 hourly demand by balancing authority, monthly aggregate | max of hourly EIA-930 demand within the month | — |
| `sysload_net_generation_mwh` | MWh | `mediator` | EIA-930 hourly demand by balancing authority, monthly aggregate | — | — |
| `sysload_interchange_mwh` | MWh | `mediator` | EIA-930 hourly demand by balancing authority, monthly aggregate | — | — |
| `sysload_demand_forecast_mwh` | MWh | `mediator` | EIA-930 hourly demand by balancing authority, monthly aggregate | — | — |
| `reserve_margin_realized` | ratio | `mediator` | computed in src/features/panel_build.py | net generation / total load, both contemporaneous | — |
| `reserve_margin_installed` | ratio | `mediator` | computed in src/features/panel_build.py | installed_capacity_mw / sysload_peak_mw lagged 12 months | — |
| `gen_share_gas` | — | `mediator` | EIA-930 hourly generation by fuel, monthly shares | — | — |
| `gen_share_coal` | — | `mediator` | EIA-930 hourly generation by fuel, monthly shares | — | — |
| `gen_share_nuclear` | — | `mediator` | EIA-930 hourly generation by fuel, monthly shares | — | — |
| `gen_share_renewable` | — | `mediator` | EIA-930 hourly generation by fuel, monthly shares | — | — |

### Supporting columns and quality diagnostics

| Column | Unit | Role | Source | Transform | Missing-data rule |
|---|---|---|---|---|---|
| `installed_capacity_mw` | MW | `meta` | EIA-860M generator inventory, county-mapped to zones | quarterly snapshot allocated by county, forward-filled to months | — |
| `installed_other_capacity_share` | — | `meta` | EIA-860M generator inventory, county-mapped to zones | omitted reference category, LAGGED 12 MONTHS | carried from the nearest quarterly snapshot; flagged |
| `installed_capacity_imputed` | — | `meta` | computed in src/features/panel_build.py | — | — |
| `retail_price_usd_mwh_weight_coverage` | — | `meta` | computed in src/features/panel_build.py | — | — |
| `degree_days_weight_coverage` | — | `meta` | computed in src/features/panel_build.py | — | — |
| `sysload_total_mwh_implausible` | — | `meta` | computed in src/features/panel_build.py | — | — |

### Imputation flags

Every variable that was ever filled carries a boolean `<col>_imputed`. Outcome and treatment flags exist and are uniformly `False`, so the never-impute guarantee is visible in the data rather than only in prose.

| Flag | True count | Meaning |
|---|---|---|
| `capacity_price_usd_mwday_imputed` | 0 | NEVER imputed |
| `cooling_degree_days_imputed` | 0 | linear interpolation across ISOLATED single-month gaps only; flagged |
| `heating_degree_days_imputed` | 0 | linear interpolation across ISOLATED single-month gaps only; flagged |
| `henry_hub_usd_mmbtu_imputed` | 0 | left missing and logged if absent; never filled |
| `installed_capacity_imputed` | 2,944 | filled under the rule documented above |
| `installed_coal_capacity_share_imputed` | 2,944 | carried from the nearest quarterly snapshot; flagged |
| `installed_gas_capacity_share_imputed` | 2,944 | carried from the nearest quarterly snapshot; flagged |
| `installed_nuclear_capacity_share_imputed` | 2,944 | carried from the nearest quarterly snapshot; flagged |
| `installed_renewable_capacity_share_imputed` | 2,944 | carried from the nearest quarterly snapshot; flagged |
| `retail_price_usd_mwh_imputed` | 0 | NEVER imputed; missing rows fail row_complete_core |

### Sample-definition flags

| Flag | True count | Definition |
|---|---|---|
| `row_complete_core` | 4,384 | headline outcome **and** every available confounder present |
| `row_estimable` | 1,679 | `row_complete_core` **and** the treatment column present. Read with care: non-PJM donors carry a structural zero, so 1,644 of these are donors; the PJM cells with an evidenced realized dose are the 35 July observations. |

The Phase 3 brief asks that rows missing the outcome or treatment be dropped, and also that the spine be complete. Those cannot both hold, so the panel keeps the complete spine and marks the estimation sample with these flags. The counts a physical drop would have removed are logged by the builder and reported in [`reports/panel_profile.md`](../reports/panel_profile.md).

---

## 8. `data/processed/panel_hourly.parquet` — the mechanism panel

Keyed (`zone`, `datetime_ept`): `lmp_da_usd_mwh`, `congestion_price_da`, `marginal_loss_price_da`, `hour`, `dow`, `month`, `year`, `sysload_mwh` (mediator), and the month's `dc_load_gw` / `treated_post` broadcast as a step function. Built in Phase 3 for the Phase 5 time-of-day analysis; **not analyzed here**.

Currently **zero rows**: zonal LMP is the only hourly source resolved to PJM zones and `PJM_API_KEY` is unset, so the file carries the declared schema and no data. EIA-930 hourly demand is not a substitute — it reports at balancing-authority level, which would give all 20 PJM zones one identical series.
