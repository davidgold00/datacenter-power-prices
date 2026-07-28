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

| Column | Unit | Transformation |
|---|---|---|
| `zone` / `month` | identifier / YYYY-MM | Full 20 × 138 grid |
| `dc_load_gw_request` | GW | Cumulative MW of request-dated events ÷ 1,000 |
| `dc_load_gw_energized` | GW | Cumulative MW of energized events ÷ 1,000 (**primary**) |
| `dc_load_gw` | GW | Alias of the configured `primary_variant` |
| `treatment_cohort` | YYYY-MM | First month `dc_load_gw` ≥ `treatment.threshold_gw` (default 1.0) |
| `treated_post` | 0/1 | 1 at and after the cohort month |
| `n_events_cumulative` | count | Energized events to date; a thinness indicator |

Cumulative capacity is a step function: months without an event inherit the
running total rather than being treated as missing.

**Status: EMPTY — treatment is currently UNAVAILABLE.** No curated events have
been sourced and **none were fabricated**. The panel builds correctly with all
zeros and zero treated zones. Phase 3 cannot construct a treatment variable, and
no causal estimate is possible, until this file is populated.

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

## Deferred to Phase 3

`reserve_margin`, `month_of_year`, and `year` are constructed during panel
assembly, not ingested. They will be documented here when built.
