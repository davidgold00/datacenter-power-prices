# Data-center load evidence log

Access date for all sources: 2026-07-29.

## Scope and structural checks

The requested design is 20 zones × 144 months (2013-01 through 2024-12), or
**2,880 zone-months**, not 4,416. The latter is the repository's separate 32-unit ×
138-month panel count.

The supplied zone list also contains one duplicate identity. PJM identifies **DLCO**
as Duquesne Light Company; the repository aliases that same zone to **DUQ**. They
are not two distinct PJM zones. The canonical 20-zone set used in the files is:

`AECO, AEP, APS, ATSI, BGE, COMED, DAY, DEOK, DOM, DPL, DUQ, EKPC, JCPL,
METED, PECO, PENELEC, PEPCO, PPL, PSEG, RECO`.

This replaces the duplicate `DLCO`/`DUQ` entry with the omitted `RECO`. `ComEd` is
normalized to the repository's `COMED` identifier. The mapping is supported by
[PJM's 2026 Load Forecast Report, TO Zones and Sub-Zones, printed pp. 1-2](https://www.pjm.com/-/media/DotCom/library/reports-notices/load-forecast/2026-load-report.pdf).

EKPC joined PJM on **2013-06-01**. Its 2013-01 through 2013-05 rows are structural
missing values, not zero-load observations. No other canonical zone has an
integration date inside 2013-2024 in PJM's table.

## Common source searches

These source families were searched before operator and aggregator material:

1. Utility/regulatory material: AEP Ohio/PUCO litigation and filings, ComEd/ICC
   grid-plan discovery, Dominion utility presentations and SCC-related material,
   public FirstEnergy, Exelon, PPL, PSEG and utility filing pages, and public FERC/
   SEC filings where they contained utility or commissioned-property evidence.
2. PJM: every retrievable annual Load Forecast Report from 2013 through 2026,
   Tables B-1, B-9 and B-9b; the 2026 Data Center Accuracy Report and workbook;
   AEP local RTEP submissions; and PJM construction-status XML.
3. Local government: Loudoun permit publications; Prince William's occupancy
   process and GIS data-center layer; New Albany planning material; and Chicago
   zoning material. These establish site/occupancy status but generally do not
   publish commissioned critical/IT MW.
4. Operator primary disclosures and SEC-filed REIT material. Current capacity
   snapshots without a historical commissioning date were retained only as leads.
5. Aggregators were not used as row evidence.

The [PJM accuracy methodology](https://www.pjm.com/-/media/DotCom/planning/res-adeq/load-forecast/2026-load-forecast-accuracy-report.pdf)
says historical data are supplied by EDCs/LSEs and that the actual peak is the true
peak for a month or year. Its downloadable
[workbook](https://www.pjm.com/-/media/DotCom/planning/res-adeq/load-forecast/2026-accuracy-report.xlsx)
publishes exact historical July observations only. Curves visible in the PDF were
not digitized.

## Zone-by-zone results

### AECO

- Searched PJM forecast Tables B-1/B-9 for all vintages, the accuracy report/data,
  public Atlantic City Electric/NJBPU material, SEC REIT supplementals, operator
  newsrooms and commissioning releases.
- PJM's accuracy data have no AE/AECO historical data-center sheet or exact
  observation.
- Found no exact dated, energized critical/IT MW event in the window.
- All monthly values remain missing. There is no basis for zero.

### AEP

- Searched PJM accuracy data, Ohio Power/AEP Ohio regulatory material, AEP local
  RTEP plans, PJM construction XML, AEP investor disclosures, and operator releases.
- Admitted six A-tier realized July peaks: 16.5 MW (2019), 97.9 (2020), 187.6
  (2021), 277.7 (2022), 485.5 (2023), and 839.4 (2024).
- [AEP's Project Cyprus table](https://docs.aep.com/docs/investors/eventspresentationsandwebcasts/AnalystDayPresentation2022.pdf)
  says 50 MW and in-service 2022-10-31, but does not define MW as critical/IT,
  contracted demand, or realized usage. Excluded.
- PJM RTEP records for QTS, Kileville/Shire, Cologix and other customer connections
  state requested peak demand and grid-work dates. Those are not facility
  commissioning or realized load and were excluded.
- A [2026 Ohio Supreme Court filing](https://www.supremecourt.ohio.gov/pdf_viewer/pdf_viewer.aspx?pdf=1000454.pdf&source=DL_Clerk&subdirectory=2025-1458%5CDocketItems)
  retrospectively states that about 600 MW of Central Ohio's 2024 peak was existing
  data-center usage. It is a geographic subset, not the AEP zone, so it is not
  substituted for the 839.4 MW PJM zonal observation.
- No month was coded zero.

### APS

- Searched PJM forecasts/accuracy data, FirstEnergy/Potomac Edison public material,
  and operator disclosures.
- PJM states, “This zone does not have historical large load data” (accuracy report,
  printed p. 10).
- Later forecasts identify future data-center adjustments, not realized history.
- All monthly values remain missing. There is no basis for zero.

### ATSI

- Searched PJM forecasts/accuracy data, FirstEnergy public material, and operator
  disclosures in the Cleveland market.
- PJM states that the zone has no historical large-load data (printed p. 13).
- Expedient publishes current Cleveland critical-IT capacity, but not historical
  phase dates; the snapshot was excluded.
- All monthly values remain missing. There is no basis for zero.

### BGE

- Searched PJM forecasts/accuracy data and public BGE/Maryland PSC material.
- PJM says historical data are **not shown because they are attributable to a
  single large-load customer** (printed p. 14).
- This is withheld data, not a zero. Every month remains missing.

### COMED

- Searched PJM accuracy data, all forecast vintages, ICC Dockets
  22-0486/23-0055, operator newsrooms and SEC-filed REIT disclosures.
- Admitted eleven A-tier realized July peaks: 178.701 MW (2014), 190.401 (2015),
  215.620 (2016), 231.237 (2017), 239.555 (2018), 264.153 (2019), 269.755
  (2020), 299.143 (2021), 315.219 (2022), 396.883 (2023), and 496.952 (2024).
- Retained four separately identified commissioned-capacity events in
  `dc_load_events.csv`: DuPont Fabros CH2 Phases I-III (7.1, 6.3 and 11.3 MW
  critical load) and CoreSite CH2 Phase I (6 MW commissioned capacity).
- [ComEd's filed discovery response](https://icc.illinois.gov/docket/P2023-0055/documents/352947/files/617784.pdf)
  reports 117.8 MW aggregate 2023 peak for 12 distribution-system data centers
  connected since 2017. That narrower customer cohort does not equal PJM's full
  zone scope; the PJM zonal value is retained.
- ICC material also reports premises counts and growth rates, but no exact
  month-by-month aggregate levels for the full zone.
- Excluded DuPont Fabros
  [CH2 Phase IV](https://www.sec.gov/Archives/edgar/data/1407739/000140773917000042/dft4q16earningsreleasefinal.pdf),
  Digital Realty [9355 W. Grand](https://investor.digitalrealty.com/static-files/c55b265a-4625-4abd-952e-18662a77f92c)
  and [9377 W. Grand](https://www.sec.gov/Archives/edgar/data/1297996/000129799617000049/a1q17financialsupplemental.htm),
  and later CH3 phases because the public filings resolve completion only to a
  quarter. Excluded an undated 0.9 MW increase in CH2 Phase I and CoreSite's
  undated later increase from 6 MW to 18 MW.
- Excluded Stream Chicago I Phase I: one operator release gives
  [3 MW planned critical infrastructure](https://www.streamdatacenters.com/news/stream-data-centers-supports-growing-activity-from-cloud-providers-and-enterprises-in-chicago/)
  and a later release says the [first phase was commissioned](https://www.streamdatacenters.com/news/stream-data-centers-chicago-facility-immediately-available/),
  but neither states the actual commissioning date. Excluded NTT CH1 because its
  [construction update](https://services.global.ntt/de-de/newsroom/global-data-centers-construction-update-press-release)
  gives a 6 MW first increment while the
  [opening release](https://services.global.ntt/en-us/newsroom/ntt-opens-two-new-data-centers-in-illinois-and-oregon)
  markets a 36 MW building.
- No month was coded zero.

### DAY

- Searched PJM forecasts/accuracy data, AES Ohio public large-load material and
  operator disclosures.
- PJM states that the zone has no historical large-load data (printed p. 16).
- A disclosed Amazon commercial-operation date is in 2026, outside the window.
- All monthly values remain missing. There is no basis for zero.

### DEOK

- Searched PJM forecasts, Duke Energy Ohio public material, CyrusOne SEC/operator
  disclosures and current facility pages.
- Current Cincinnati/Lebanon/Florence capacities lack directly matched historical
  energization dates and use inconsistent facility/UPS/IT definitions.
- PJM's 2024 DEOK adjustment concerns non-retail behind-the-meter generation, not
  data-center load.
- All monthly values remain missing. There is no basis for zero.

### DOM

- Searched PJM accuracy data and forecasts, Dominion utility presentations,
  Loudoun and Prince William records, operator releases and SEC-filed REIT material.
- Admitted eleven A-tier realized July peaks: 572.125459 MW (2014), 662.021552
  (2015), 806.224944 (2016), 1,010.991800 (2017), 1,218.782829 (2018),
  1,503.360588 (2019), 1,901.369284 (2020), 2,493.093725 (2021),
  3,193.722357 (2022), 3,908.144663 (2023), and 4,534.015244 (2024).
- Nine directly dated commissioned/delivered critical-capacity events are retained
  in `dc_load_events.csv`: ACC6 Phase II; four ACC7 phases; ACC9 Phase I; NTT VA3;
  Vantage Ashburn Phase I; and Iron Mountain VA-2 Phase I.
- [Prince William's public GIS layer](https://gisweb.pwcva.gov/arcgis/rest/services/Planning/Build_Out_Analysis/MapServer/9)
  contains occupancy dates but no critical/IT MW. Loudoun permit publications
  similarly do not provide the required matched capacity measure.
- Dominion's annual LSE billing-demand series is not monthly and covers a narrower
  utility scope than the aggregate DOM zone (which also includes NOVEC/ODEC/REC).
  It was not spread over months or substituted for PJM observations.
- No month was coded zero.

### DPL

- Searched PJM forecast/accuracy material and public Delmarva Power/utility filing
  material.
- No DPL historical data-center sheet or exact commissioned critical/IT event was
  found.
- All monthly values remain missing. There is no basis for zero.

### DUQ (official PJM label DLCO; company label DQE)

- Searched PJM forecasts/accuracy data, Duquesne Light material and operator
  disclosures.
- PJM states that DLCO submitted a large-load adjustment for the first time in
  2026 and that it has no historical large-load data (printed p. 17).
- Expedient publishes current Pittsburgh critical-IT capacities but no historical
  phase dates.
- The user-supplied `DLCO` and `DUQ` entries are one zone; no values are duplicated.
- All monthly values remain missing. There is no basis for zero.

### EKPC

- Searched PJM forecasts/accuracy material and public EKPC material.
- PJM reports an integration date of 2013-06-01. The first five panel months are
  structural missing.
- PJM's later forecast adjustment is a peak-shaving program, not data-center load.
- No exact realized data-center observation or commissioned event was found.
- All in-membership months remain missing. There is no basis for zero.

### JCPL

- Searched PJM forecasts/accuracy data, NJBPU/JCP&L material and operator
  disclosures, including NJFX construction/commissioning releases and Cologix
  specifications.
- PJM says JCPL first submitted a large-load adjustment in 2026 and has no
  historical large-load data (printed p. 23).
- NJFX's 10 MW design and 9 MW reserved capacity do not establish commissioned
  critical/IT capacity; Cologix's utility-territory specification has no dated
  capacity addition. Both were excluded.
- Future adjustments are not realized history.
- All monthly values remain missing. There is no basis for zero.

### METED

- Searched PJM forecasts/accuracy data, Pennsylvania PUC/FirstEnergy material and
  operator disclosures.
- PJM says METED first submitted a large-load adjustment in 2026 and has no
  historical large-load data (printed p. 24).
- All monthly values remain missing. There is no basis for zero.

### PECO

- Searched PJM forecasts/accuracy data, Pennsylvania PUC/PECO material and operator
  disclosures.
- PJM states that the zone has no historical large-load data (printed p. 25).
- The 2025/2026 data-center adjustments are forecasts outside the realized panel.
- All monthly values remain missing. There is no basis for zero.

### PENELEC

- Searched PJM forecast/accuracy data and Pennsylvania PUC/FirstEnergy material.
- PJM has no PENELEC historical data-center sheet. Its 2024 B-9 adjustment is
  attributed to NRBTMG transitioning to demand response, not data centers.
- All monthly values remain missing. There is no basis for zero.

### PEPCO

- Searched PJM forecasts/accuracy data, public Pepco/Exelon and commission material,
  and operator disclosures.
- PJM says PEPCO first submitted a large-load adjustment in 2026 and has no
  historical large-load data (printed p. 26).
- All monthly values remain missing. There is no basis for zero.

### PPL

- Searched PJM forecasts/accuracy data, PPL/Pennsylvania PUC public material and
  operator disclosures.
- PJM states that the zone has no historical large-load data (printed p. 29).
- Current large-load pipelines and forecast adjustments were not treated as
  realized load.
- All monthly values remain missing. There is no basis for zero.

### PSEG

- Searched PJM accuracy/forecast data, PSEG/NJBPU public filings and operator
  disclosures, SEC-filed REIT supplementals, commissioning releases and PSE&G's
  official service-territory list.
- Admitted five A-tier realized July peaks: 204.95 MW (2019), 210.84 (2020),
  222.26 (2021), 235.80 (2022), and 246.38 (2023).
- The workbook labels 265.26 MW for July 2024 as historical, but the report says
  PJM lacked 2024 hourly history and included an **estimate** of existing
  data-center load in the annual graph (printed p. 30). The 2024 value is excluded.
- A March 2014 CoreSite NY2
  [grand-opening release](https://caryl.com/coresites-ny2-data-center-celebrates-grand-opening/)
  describes 4.5 MW of Phase I critical capacity, but an
  [SEC filing](https://www.sec.gov/Archives/edgar/data/1490892/000110465914009388/a14-5524_1ex99d2.htm)
  says the first computer room entered service in December 2013 and does not
  give MW. A marketing opening is not a defensible incremental energization date,
  so no project event was entered.
- Digital Realty Piscataway, later CoreSite NY2 phases and Iron Mountain NJE-1
  disclose capacity with only quarter-level timing; CoreWeave and Equinix disclose
  openings without site MW; QTS, CyrusOne and DataBank disclosures are acquisition,
  design, planned or undated-current capacity. All were excluded.
- No month was coded zero.

### RECO

- Searched PJM forecast/accuracy material and public Rockland Electric/NJBPU
  material, operator disclosures and SEC references to NYSE's Mahwah facility.
- No RECO historical data-center sheet or exact commissioned critical/IT event was
  found.
- The Mahwah facility predates the panel and no evidenced 2013-2024 incremental
  critical/IT MW event was found.
- All monthly values remain missing. There is no basis for zero.

## Local-government search disposition

- Prince William publishes building status and occupancy dates, but its public GIS
  schema has no commissioned critical/IT MW field.
- Loudoun permit lists identify buildings and phased occupancy but do not expose a
  matching critical/IT-capacity field.
- New Albany and Chicago public planning/zoning records establish land-use and
  construction status; they do not prove energized IT capacity.
- The commonly referenced Hillsboro data-center market is in Oregon and outside
  PJM. No out-of-region record was used.

## Zero register

**No treatment zero was written.** No zone-month met the requested positive-search
standard for proving absence of material energized data-center load. Zeros in
`pjm_forecast_load.csv` are published forecast-adjustment values from PJM tables;
they are not treatment zeros.

## Conflict register and resolutions

| Conflict | Resolution |
|---|---|
| Supplied list has both DLCO and DUQ | Treated as one Duquesne Light zone; repository identifier `DUQ`; restored omitted `RECO`. |
| Stated 4,416 observations vs 20 × 144 | Built 2,880 requested zone-months; documented the arithmetic mismatch. |
| AEP 2024 Central Ohio usage about 600 MW vs PJM AEP July peak 839.4 MW | Geographic scopes differ; retained the PJM full-zone observation. |
| ComEd 2023 connected-cohort peak 117.8 MW vs PJM COMED July peak 396.883 MW | Cohort/distribution scope differs from full zone; retained PJM full-zone observation. |
| Dominion LSE billing demand differs from aggregate DOM-zone July peaks | Utility/LSE and zone scopes differ; billing series not substituted or interpolated. |
| PSEG workbook labels July 2024 “Historical” while report says it is estimated | Report narrative controls; excluded 2024 as non-realized. |
| ACC7 Phase I later filings give July, August or September 2014 | Used the contemporaneous Q2 2014 SEC exhibit: July. |
| ACC7 Phase III planned 11.9 MW vs delivered 11.5 MW | Used delivered 11.5 MW. |
| ACC7 Phase IV planned 7.8-7.9 MW vs delivered 8.2 MW | Used delivered 8.2 MW. |
| ACC7 phase sum 40.49 MW vs later 41.6 MW facility total | Did not allocate the unexplained 1.11 MW. |
| Original DuPont Fabros CH2 Phase III release says CH3; corrected 8-K/A says CH2 | Used the corrected SEC filing and recorded 11.3 MW at CH2. |
| CH2 Phases II/III planned for 5.7/12.5 MW vs delivered at 6.3/11.3 MW | Used the placed-in-service values; forecasts were not treatment. |
| NTT Chicago CH1 opening markets 36 MW while construction update says the first 6 MW would be online in Q1 | Excluded the event; neither source resolves exact energized phase capacity and timing. |
| CoreSite NY2 first room entered service December 2013 but a March 2014 grand opening calls Phase I 4.5 MW | Excluded the project event; a marketing opening cannot be treated as incremental energization. |
| Project Cyprus building in-service 2022-10-31 vs PJM grid work 2022-11-18 | Kept as evidence only; excluded because the 50 MW basis is undefined. |
| QTS New Albany grid ties completed in 2024 while operator labels campuses “In Development” | Grid connection is not facility energization; excluded. |
| Cologix COL3/COL4 disclosures use inconsistent 18+/20 and 40/50 MW scopes | Excluded rather than choose a measure. |
| A forecast row mixes data centers with a chip plant, port, voltage program or NRBTMG | Kept total B-9 adjustment; left the data-center-specific column missing. |

## Coverage

- Realized zone-month treatment values: **33 / 2,880 = 1.1458%**, all Tier A.
- Tier B zone-month values: **0 / 2,880 = 0%**.
- Tier C zone-month values: **0 / 2,880 = 0%**.
- Strict project-capacity evidence: **13 events** retained separately: nine Tier A
  and four Tier B (nine DOM events and four COMED events). These are not treated
  as complete zonal load.

---

# Part D addendum — PJM forecast vintages, auction calendar, Dominion census levels

Added 2026-07-29. Every URL in this section was requested and its content read in-session;
none is recalled or constructed. Where a fetch returned something other than the expected
document, that is recorded here rather than silently dropped.

## D.1 Sources used

| source | URL | verification | what it supplied |
|---|---|---|---|
| PJM archived load forecast reports, 20 vintages 2007–2026 | `https://www.pjm.com/-/media/DotCom/planning/res-adeq/load-forecast/previous-load-forecast-reports.zip` | downloaded fresh; **sha256 954b3ed06ca04557… byte-identical** to the cached copy, so the tables read are the tables published | Table B-1 zone summer peaks (6,392 forecast cells) and base-year metered actuals (387 zone-years) |
| PJM 2026 load report tables | `https://www.pjm.com/-/media/DotCom/library/reports-notices/load-forecast/2026-load-report-tables.xlsx` | HTTP 206, workbook opened, sheet `Table B1` read | 2026 vintage, cell-level (no text extraction) |
| PJM 2025 load report tables | `https://www.pjm.com/-/media/DotCom/library/reports-notices/load-forecast/2025-load-report-tables.xlsx` | opened from the archive | 2025 vintage |
| PJM RPM auction schedule | `https://www.pjm.com/-/media/DotCom/markets-ops/rpm/rpm-auction-info/rpm-auction-schedule.xlsx` | downloaded, sheet `Future Schedule Post` read | scheduled BRA dates, 2028/29 and 2029/30 only |
| PJM BRA reports, 11 delivery years | `…/rpm-auction-info/{DY}/{DY}-base-residual-auction-report.pdf` and `…/{DY}-bra-report.pdf` (paths differ by era) | **each file type-checked as PDF**; sha256 recorded per row in `auction_calendar.csv` | delivery windows, 3 cover dates |
| Dominion Energy Virginia, "Data Center Forecasting" | `https://www.in.gov/iurc/files/1.-Data-Center-Forecasting.pdf` | re-downloaded and re-read in-session; slide 6 data labels confirmed | DOM annual billing demand 2013–2024 (census-quality zone totals) |

## D.2 Leads that did not become citations

| lead | why it is not cited |
|---|---|
| `…/rpm-auction-info/{DY}/{DY}-bra-report.pdf` for 2018/19–2025/26 | Returned **HTTP 200 with an HTML error page**, eight files byte-identical at 25,463 bytes. A status code is not proof of a document; the file type was checked and these were discarded. |
| "BRA clears against the January-preceding load forecast vintage" | Searched for in all eleven BRA reports; **stated in none**. Probably true, but a convention is not a citation, so `forecast_vintage_used` is missing in all 11 rows. |
| Search-engine summary giving 2028/29 results as "announced July 14, 2026" | A search summary is not a source. The 2028/29 report cover says 2026-05-12 and PJM's schedule says 2026-06-23; **both recorded, neither adopted, cell left missing.** |
| Dominion slide 9 (3,514 MW for 2024) | Conflicts with slide 6 (3,584 MW) by 70 MW. Slide 6 used because it labels the actual/forecast boundary; **conflict logged in the source row, not averaged.** |
| Dominion 2025F–2030P | Forecast, not actual. Excluded; the series is right-censored at 2024. |

## D.3 Coverage restatement

The earlier coverage line (33 / 2,880 = 1.15%) was computed on a 2013-01…2024-12 grid. The
curation window is now **2015-01…2024-12** (20 × 120 = 2,400), matching the estimation
sample. On that grid:

| dataset | populated | zones |
|---|---|---|
| realized `dc_zone_month_panel.csv` | **9.8%** — 5.0% `evidenced_value`, 4.8% `lower_bound`, **0% `evidenced_zero`** | **2 / 20** |
| `pjm_forecast_dose_panel.csv` | **100%** | **20 / 20** |
| `pjm_forecast_summer_peak.csv` | 20 / 20 vintages complete | 20 / 20 |

The realized series is sparse and says so. The forecast series is complete — and it is
official, zone-level and dated by PJM's own cover pages, which is why Part F can measure
donor exposure instead of assuming it.
