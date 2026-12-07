# Data-center load and residential electricity prices in PJM

**Question.** If a region's data centers draw one more gigawatt, how much does its
residential electricity price move, in dollars per megawatt-hour, and how sure can we be?

**Finding.** After Dominion's data-center load passed 1 GW in July 2017, its residential
price ran about **+2.6 $/MWh** (2%) above a synthetic counterfactual built from untreated
PJM zones, or **+1.25 $/MWh per GW** of added load. **That gap is not distinguishable
from zero:** untreated zones produce gaps from −16 to +5 $/MWh when fitted the same way
(placebo p = 0.64), the sign flips when one donor is removed, and the gap did not grow
as the load quintupled. Scaled PJM-wide, the point estimate lands at 1.2× the market
monitor's independent $6.3 billion-a-year figure; that agreement is reported and then
discounted for the same reason. The honest headline is *no detectable retail-price
effect through May 2026*, with the first data-center-driven capacity auction only one
year into the bills.

**Method in a line.** Synthetic control on Dominion against a screened donor pool with
in-space placebo inference, inside a pipeline that also carries two-way fixed-effects
double machine learning, staggered difference-in-differences and a causal forest, each
of which reports either an estimate or the reason it cannot produce one.

| Start here | What it is |
|---|---|
| [Tariff Exposure Lab](tariff-lab/README.md) | Separate planning calculator for filed large-load contract terms, with worked scenarios |
| [`RESULTS.md`](RESULTS.md) | The number, its uncertainty, the validation and the caveats, generated from the tables |
| [`results/index.html`](results/index.html) | The figures, each with a one-paragraph reading |
| [`docs/explainer.md`](docs/explainer.md) | The story for a non-technical reader |
| [`docs/model_explained.md`](docs/model_explained.md) | The model in plain terms, what was controlled for and what was deliberately not |
| [`reports/memo.md`](reports/memo.md) | One-page decision memo |
| [`reports/identification.md`](reports/identification.md) | Assumption-by-assumption verdict |
| [`docs/glossary.md`](docs/glossary.md) | One sentence per technical term |
| [`AUDIT.md`](AUDIT.md) | What was audited, found and fixed, with severities |
| [`findings_ledger.csv`](findings_ledger.csv) | Every claim mapped to the artifact that produces it |

## Reproduce

```bash
uv sync --extra dev          # environment (Python 3.11, locked)
make validate                # Phase 1 gate: recover a known effect on synthetic data
make test                    # the suite (about 25 minutes with the slow estimator tests)
make reproduce               # regenerate every committed artifact from the cached raw layer (~1.5 h, no network)
make results                 # figures, RESULTS.md, results/index.html, results/predictions.csv, memo
```

`make reproduce` runs the treatment layer, the panel, the identification checks (three
runs), the calibration of the checks, the estimators, the robustness pass and the
results surfaces, deterministically from `data/raw/`. `make all` additionally re-pulls
the raw sources, which needs network access and the API keys in `.env` (copy
`.env.example`). The raw layer is git-ignored; every raw file carries a provenance
manifest (`make manifests`). `make` exports `PYTHONHASHSEED=0` for every step; if you run a
module directly with `uv run python -m ...`, set it yourself, or pyfixest's analytical
standard errors will differ at the fourth digit between runs (`AUDIT.md` S4-5).

## What the data are

- **Outcome:** residential retail price (EIA-861M, state × month, blended to PJM zones by
  residential-customer share). State-level, which matters: several zones share a price series.
- **Treatment:** PJM's own zonal data-center load at the July peak (four zones: AEP, COMED,
  DOM, PSEG), placed in July only and never interpolated; plus PJM's forecast revisions for
  all 20 zones as an anticipatory dose. How each was curated, and what was rejected, is in
  `docs/decisions.md`, `docs/qa_report.md` and `data/reference/evidence_log.md`.
- **Controls:** exactly the `confounder` rows of `data/reference/causal_roles.csv`; mediators
  (system load, wholesale and capacity prices, realized generation) are excluded by a test.

## Pipeline

```text
make validate           known-effect synthetic recovery (must pass first)
make treatment          curated treatment layer from PJM's published reports
make panel              zone x month analysis panel
make identify           identification checks on the realized treatment
make identify-forecast  the same on the anticipatory dose (suffix _s4)
make identify-narrow    realized encoding with exposed zones dropped (suffix _s2narrow)
make identify-validate  size and power of the checks on panels with known truth (~1 h)
make estimate           synthetic control (primary), DiD, DML, causal forest
make robustness         null-world placebos, sensitivities, external validation
make results            figures, RESULTS.md, index.html, predictions.csv, memo
```

## Honest-inference standard

Every estimate carries its uncertainty and the assumptions a causal reading needs. An
assumption that could not be tested is reported as untested, never as satisfied. Two
findings from the 2026-09 audit are kept visible because they changed the report: the
original pre-trends test fired on every true-null panel with one treated zone, so the
verdicts now come from randomization across zones; and an earlier claim that the wild
bootstrap has a hard floor of 2^−G was false and is retracted (`AUDIT.md`).

## Repository layout

```text
conf/                  single source of configuration
data/reference/        curated, cited inputs and the causal-roles registry
data/raw/              cached source data with manifests (git-ignored)
data/processed/        constructed panels (git-ignored)
docs/                  methodology, DAG, decisions, QA report, explainers, glossary
src/data/              ingestion and curation
src/features/          treatment and panel construction
src/identification/    assumption checks and their validation
src/models/            estimators
src/validation/        synthetic gate and external validation
src/viz/, src/report/  figures and generated documents
tests/                 schema, integrity, recovery and calibration tests
results/               tables, figures, index.html, predictions.csv
reports/               identification verdicts, panel profile, memo
```
