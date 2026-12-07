# Data-Center Load and U.S. Electricity Prices

> **Start with the completed study.** The [final branch](https://github.com/davidgold00/datacenter-power-prices/tree/final) contains the real-data analysis, figures, and decision memo. This branch preserves the original design and synthetic validation.
>
> **Result through May 2026:** Dominion's residential price was an estimated **$2.60/MWh** above its synthetic comparison. The study did not detect a reliable effect (placebo p = 0.64), and removing one comparison region can flip the sign. [Results and limitations](https://github.com/davidgold00/datacenter-power-prices/blob/final/RESULTS.md) · [Decision memo](https://github.com/davidgold00/datacenter-power-prices/blob/final/reports/memo.md)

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
