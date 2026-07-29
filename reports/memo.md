# Data-center load and electricity prices

## Executive finding

The data pipeline completed, but no causal effect can yet be estimated because the cited realized-load event table is empty.

## Estimation status

- **Continuous DML effect ($/MWh per GW):** not estimable — realized treatment has no variation; curate cited events in data/reference/dc_load_events.csv and rerun `make data panel`.
- **Threshold-crossing DiD:** not estimable — realized treatment has no variation; curate cited events in data/reference/dc_load_events.csv and rerun `make data panel`.
- **Dominion synthetic control:** not estimable — realized treatment has no variation; curate cited events in data/reference/dc_load_events.csv and rerun `make data panel`.
- **Causal-forest sensitivity:** not estimable — realized treatment has no variation; curate cited events in data/reference/dc_load_events.csv and rerun `make data panel`.

## What is available

The analysis panel contains **4,416 rows**, **32 units**, and
**138 months** (2015-01 through 2026-06).
Retail prices, gas prices, weather, EIA-930 demand/generation, fuel mix, and PJM capacity
prices are incorporated where available. Raw pulls remain cached and reproducible.

## Decision and next action

Do not quote a causal dollar effect yet. Populate `data/reference/dc_load_events.csv`
with cited request and energized events, then rerun `make data panel identify estimate
robustness figures report`. A PJM Data Miner key is also needed for the wholesale-LMP
mechanism outcome, though it is not required for the headline retail-price estimate.

## Caveats

- 7 of 13 source tables carry coverage or provenance flags.
- EIA-930 begins in 2019, so demand and fuel-mix specifications use a shorter sample.
- The PJM large-load table is a forward forecast, not realized historical treatment.
- Observational estimates require conditional exchangeability, overlap, no anticipation,
  and limited cross-zone spillovers; diagnostics cannot prove those assumptions.
