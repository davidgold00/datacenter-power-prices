# Data-Center Load and U.S. Electricity Prices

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
make treatment    curated treatment layer: PJM forecast vintages, realized zone peaks, forecast dose
make describe     optional live EIA/PJM schema-drift check
make panel        monthly analysis panel (hourly source data remain cached)
make identify     identification checks on the realized treatment (writes reports/identification.md)
make identify-forecast  the same checks on the anticipatory forecast dose (artifacts suffixed _s4)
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

An assumption that could not be tested is reported as **untested**, never as
satisfied — they are different claims. `make identify` regenerates
[`reports/identification.md`](reports/identification.md), which gives a
GREEN/AMBER/RED verdict per assumption; where an input is missing, the check
writes a `not_estimable` row naming what it needs rather than an empty file or a
substituted zero.

The checks are themselves validated. `make identify-validate` measures the
pre-trends test's false-positive and detection rates on panels whose truth is
known by construction, and `make identify-synthetic` runs every check against the
Phase 1 data-generating process. A check that has never been shown to fail is not
evidence.
