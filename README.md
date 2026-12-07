# Did data centers raise residential electricity prices in PJM?

**The completed study did not detect a reliable effect on Dominion's residential electricity prices through May 2026.** Prices averaged **$2.60/MWh above** the study's comparison after July 2017. Similar or larger changes in fit occurred in the placebo tests (p = 0.64), and the price gap switched direction when one comparison region was removed. A positive point estimate is not a demonstrated increase.

**[Open the completed study](https://github.com/davidgold00/datacenter-power-prices/tree/final)** · [Full results](https://github.com/davidgold00/datacenter-power-prices/blob/final/RESULTS.md) · [One-page decision memo](https://github.com/davidgold00/datacenter-power-prices/blob/final/reports/memo.md)

[![Dominion's observed residential prices and synthetic comparison](https://github.com/davidgold00/datacenter-power-prices/blob/final/results/figures/synthetic_control_path.png?raw=true)](https://github.com/davidgold00/datacenter-power-prices/tree/final)

<details>
<summary>Phase 1 archive: original plan and synthetic validation</summary>

This repository estimates how much one additional gigawatt (GW) of data-center
load changes regional electricity prices. The headline estimand is the average
marginal effect on residential retail price, measured in dollars per
megawatt-hour (`$/MWh per GW`), with a 95% confidence interval.

The study is observational. Its estimates are interpreted causally only under
the identifying assumptions documented in
[`docs/methodology.md`](docs/methodology.md). The design triangulates a
continuous-treatment double/debiased machine-learning estimate with modern
staggered difference-in-differences and synthetic control. Reinforcement
learning is not used because the problem is causal estimation, not sequential
decision-making.

## Reproducibility gate

No real-data estimate should be produced until the synthetic-data check passes:

```bash
uv sync --extra dev
make validate
make test
```

The validation data-generating process contains a known treatment effect,
siting selection, nonlinear time-varying confounding, and staggered adoption.
It is deliberately designed to make naive estimators fail.

## Configuration

All design choices live in [`conf/config.yaml`](conf/config.yaml), including
the 2015-01 through 2026-06 study window, PJM analysis zones, comparison
balancing authorities, 1 GW event threshold, fixed seed, and estimator
hyperparameters. API credentials are read from `.env`; copy
[`.env.example`](.env.example) and fill in the three values without committing
the resulting file.

## Pipeline

```text
make validate     known-effect synthetic recovery (must pass first)
make data         cached, schema-checked source ingestion
make panel        monthly and hourly analysis panels
make identify     pre-trends and coefficient-stability checks
make estimate     DML, staggered DiD, synthetic control, causal forest
make robustness   placebos, leave-one-out, and external validation
make figures      publication-ready figures
make report       one-page management memo
make all          full pipeline in dependency order
```

Raw downloads are cached under `data/raw/` and never committed. Derived panels,
tables, figures, and the memo are reproducible artifacts.

## Repository layout

```text
conf/                  single source of configuration
data/raw/              cached source data (git-ignored)
data/processed/        constructed analysis panels (git-ignored)
docs/                  estimands, assumptions, and data dictionary
src/data/              source-specific ingestion
src/features/          treatment and panel construction
src/identification/    diagnostics and falsification tests
src/models/            causal estimators
src/validation/        synthetic and external validation
src/viz/               required figures
src/report/            memo builder
tests/                 schema, integrity, and recovery tests
results/               generated tables and figures
reports/               generated consulting memo
```

## Honest-inference standard

Every reported point estimate must include an uncertainty interval and the
assumptions needed for a causal interpretation. Failed data pulls, weak
pre-trends, estimator disagreement, and missing coverage are reported rather
than hidden or replaced with fabricated data.

</details>
