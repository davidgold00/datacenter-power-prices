# Data Dictionary

This file is populated and schema-checked during Phase 3. Planned core fields
are listed now so units and causal roles are explicit before ingestion.

| Column | Unit | Role | Planned source / transformation |
|---|---:|---|---|
| `zone` | identifier | panel unit | PJM zone or balancing authority mapping |
| `month` | month start | panel time | normalized source timestamp |
| `retail_price_usd_mwh` | $/MWh | headline outcome | EIA-861M residential cents/kWh × 10 |
| `lmp_usd_mwh` | $/MWh | mechanism outcome | mean of PJM hourly day-ahead zonal LMP |
| `capacity_price_usd_mwday` | $/MW-day | capacity outcome | PJM BRA result |
| `dc_load_gw_energized` | GW | primary treatment | cumulative attributed energized MW ÷ 1,000 |
| `dc_load_gw_request` | GW | sensitivity treatment | cumulative attributed request MW ÷ 1,000 |
| `treatment_cohort` | month/index | discrete timing | first month treatment exceeds threshold |
| `treated_post` | 0/1 | discrete treatment | at/after cohort month |
| `henry_hub_usd_mmbtu` | $/MMBtu | fuel confounder | daily EIA series aggregated monthly |
| `cooling_degree_days` | degree-days | weather confounder | NOAA monthly aggregation |
| `heating_degree_days` | degree-days | weather confounder | NOAA monthly aggregation |
| `total_system_load_mwh` | MWh | candidate demand confounder | EIA-930; must exclude treatment load or be lagged |
| `gas_share` | fraction | supply confounder | EIA-930 gas generation / total generation |
| `coal_share` | fraction | supply confounder | EIA-930 coal generation / total generation |
| `renewable_share` | fraction | supply confounder | EIA-930 renewable generation / total generation |
| `reserve_margin` | fraction | supply confounder | available capacity less valid pre-treatment demand |

Each finalized row will include source table/endpoint, raw field, aggregation,
missing-value rule, coverage, and validation constraints.
