# Did data centers raise residential electricity prices in PJM?

**The study did not detect a reliable effect on Dominion residential electricity prices through May 2026.** After local data-center load first passed 1 GW in July 2017, residential prices averaged **$2.60/MWh higher** than the study's comparison. That is the point estimate, not a demonstrated increase.

![Dominion's observed residential price and its synthetic comparison before and after July 2017](results/figures/synthetic_control_path.png)

### Why a positive estimate is not enough

| Check | What the study found | How to read it |
| --- | --- | --- |
| **Size of the gap** | **+$2.60/MWh** on average over 107 months, or about **+$2.60/month** at 1,000 kWh | The household figure translates units only. It is not an observed change to a household bill. |
| **Could the same method produce gaps elsewhere?** | **7 of 11** units including Dominion had a post- versus pre-onset fit-error ratio at least as large as Dominion's (placebo p = **0.64**). | Dominion's result was not unusual in this comparison. The test has only 10 distinct comparison price series. |
| **Does the result depend on the comparison regions?** | Dropping one region at a time moved the estimate from **−$5.92 to +$2.88/MWh**. | Even the direction changes. The range is a sensitivity check, not a confidence interval. |

**What this means for a decision:** This study alone does not establish how much data centers have added to residential rates. Capacity-auction costs answer a different question from retail prices, and the sample includes only the first 12 months of the 2025/26 delivery year. A later retail effect is still possible. [One-page decision memo](reports/memo.md) · [Full results and limitations](RESULTS.md)

## How the comparison was built

The primary model uses **synthetic control**: fit a weighted average of other PJM zones to track Dominion's residential price before July 2017, then compare their paths after that date. The inputs are EIA residential prices, blended from states to zones, and data-center load compiled from PJM's published reports. The placebo test applies the same method to comparison regions. Difference-in-differences, double machine learning and the causal forest are supporting analyses, not separate confirmations of the headline. [Model explained](docs/model_explained.md) · [Identification checks](reports/identification.md) · [Data dictionary](docs/data_dictionary.md)

### Explore the evidence

- **See the shape of the result:** [Local figure gallery source](results/index.html) · [Placebo figure](results/figures/synthetic_control_placebos.png)
- **Trace the numbers:** [Main estimates](results/tables/synthetic_control_estimate.csv) · [Donor sensitivity](results/tables/synthetic_control_leave_one_out.csv) · [Claim-to-source ledger](findings_ledger.csv) · [Audit](AUDIT.md)
- **Separate planning tool:** [Tariff Exposure Lab](https://github.com/davidgold00/datacenter-power-prices/tree/tariff-exposure-lab/tariff-lab) compares filed minimum charges and collateral under illustrative load scenarios. It does not change the historical analysis or estimate household savings. A separate [tariff source-review draft](https://github.com/davidgold00/datacenter-power-prices/pull/1) adds source-linked clause review and a deterministic scenario calculator for actual Indiana, Kentucky and Missouri tariff filings. Human approval is required before calculation. A small local CPU-model feasibility run returned no valid packets in three attempts; the planned extraction improvement and reviewer-time gates are not demonstrated. This is research-only and does not replace the calculator or historical study.

## Read the published results or rerun the analysis

**Read the checked-in results first.** [RESULTS.md](RESULTS.md), the decision memo and the figures open without an environment or API keys. The figure gallery is a local HTML page. From the repository root, run `python3 -m http.server 8000 --bind 127.0.0.1` and open [the local gallery](http://127.0.0.1:8000/results/). This serves the saved figures; it does not rerun the model.

**Rerun with the raw inputs.** A fresh clone does not contain `data/raw/`. Set up the locked Python 3.11 environment with `make setup`. If you already have the cached raw layer used for the study, run `make reproduce` to regenerate the analysis offline (about 1.5 hours). Use `make test` to check the code, including the slow estimator tests. Use `make validate` to check that the method recovers a known effect on synthetic data; this is a validation step, not a real-data result.

To pull inputs rather than use an existing cache, copy [`.env.example`](.env.example) to `.env`, fill in the provider keys, and run `make all`. This contacts the providers; current downloads can differ from the inputs used for the checked-in study. See the [data dictionary](docs/data_dictionary.md) for source and cache notes. `make manifests` records provenance for the raw layer. When running an analysis module directly, set `PYTHONHASHSEED=0` to match Make's setting and avoid fourth-digit differences in pyfixest standard errors ([audit](AUDIT.md), S4-5).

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
