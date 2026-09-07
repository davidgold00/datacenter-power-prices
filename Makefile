.PHONY: all reproduce setup validate crosswalk describe data coverage test-live panel identify \
        identify-forecast identify-narrow identify-synthetic identify-validate estimate robustness \
        results report test clean help treatment forecast-vintages auction-calendar forecast-dose \
        dc-levels dc-panel manifests
.DEFAULT_GOAL := help

# Python hash randomization changes iteration order inside pyfixest's saturated event
# study, which moves the analytical standard errors at the 1e-4 level between runs
# (AUDIT.md S4-5). Pinning it makes every artifact `make` writes byte-reproducible.
export PYTHONHASHSEED := 0
PY := uv run python
CONF := conf/config.yaml
export MPLCONFIGDIR := $(CURDIR)/.cache/matplotlib
export XDG_CACHE_HOME := $(CURDIR)/.cache

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

setup:  ## Install the environment (uv sync)
	uv sync --extra dev

# ---------------------------------------------------------------------------
# Phase 1 -- the gate. No real-data estimate is trusted until this passes.
# ---------------------------------------------------------------------------
validate:  ## PHASE 1 -- recover a known effect on synthetic data (gate for all real work)
	$(PY) -m src.validation.synthetic_data_check --config $(CONF)
	$(PY) -m src.validation.dml_calibration --config $(CONF)

# ---------------------------------------------------------------------------
# Phase 2 -- ingestion. `data` needs network access and the API keys in .env;
# everything after it runs from the cached raw layer under data/raw/.
# ---------------------------------------------------------------------------
crosswalk:  ## PHASE 2.0 -- build the zone/BA crosswalk and the zone x county map
	$(PY) -m src.data.crosswalk --config $(CONF) --county-map

describe:  ## PHASE 2.2/2.3 -- print live API metadata and reconcile against config (network)
	-$(PY) -m src.data.eia --config $(CONF) --describe
	-$(PY) -m src.data.pjm --config $(CONF) --describe

data: crosswalk  ## PHASE 2 -- pull + cache every raw source (network; pending sources are flagged, not faked)
	-$(PY) -m src.data.eia       --config $(CONF)
	$(PY)  -m src.data.pjm       --config $(CONF) --capacity
	-$(PY) -m src.data.pjm       --config $(CONF) --lmp
	$(PY)  -m src.data.imm       --config $(CONF)
	-$(PY) -m src.data.noaa      --config $(CONF)
	$(MAKE) treatment
	$(MAKE) manifests
	$(MAKE) coverage

manifests:  ## PHASE 2.8 -- write a provenance manifest beside every hand-fetched raw file
	$(PY) -m src.data.manifests --config $(CONF)

coverage:  ## PHASE 2.7 -- regenerate results/tables/data_coverage.md
	$(PY) -m src.report.coverage --config $(CONF)

test-live:  ## Live API smoke tests (skipped without credentials)
	uv run pytest -o addopts="-q --strict-markers" -m live

# ---------------------------------------------------------------------------
# Treatment curation (Parts B-D). Every target is derived: the CSVs it writes
# are regenerable from source-cited inputs, and `dc-panel` fails rather than
# emit a cell it cannot trace back to a named input row.
# ---------------------------------------------------------------------------
treatment: forecast-vintages auction-calendar forecast-dose dc-levels dc-panel  ## Rebuild the whole treatment layer (from cached raw)
	$(PY) -m src.data.treatment --config $(CONF)

forecast-vintages:  ## PART D1/D2 -- extract PJM Table B-1 across 20 forecast vintages (slow: PDF text, ~7 min)
	$(PY) -m src.data.pjm_forecast --config $(CONF)

auction-calendar:  ## PART D3 -- RPM Base Residual Auction calendar from PJM's own reports
	$(PY) -m src.data.auction_calendar --config $(CONF)

forecast-dose:  ## PART D4 -- forecast-dose treatment panel from vintage-over-vintage revisions
	$(PY) -m src.features.forecast_dose --config $(CONF)

dc-levels:  ## PART C -- census-quality zone-level DC load observations (PJM accuracy report)
	$(PY) -m src.data.dc_levels --config $(CONF)

dc-panel:  ## PARTS B/C -- facility registry + derived zone-month panel (reconciliation gated)
	$(PY) -m src.data.dc_panel --config $(CONF)

# ---------------------------------------------------------------------------
# Phase 3 -- the analysis panel
# ---------------------------------------------------------------------------
panel:  ## PHASE 3 -- build the zone x month + hourly panels, then profile them
	$(PY) -m src.features.panel_build --config $(CONF)
	$(PY) -m src.report.panel_profile --config $(CONF)

# ---------------------------------------------------------------------------
# Phase 4 -- identification. `identify` is the run of record; the other two
# real-panel runs are the pre-registered alternatives (anticipatory dose,
# narrowed comparison set) and write suffixed artifacts.
# ---------------------------------------------------------------------------
IDENTIFY_MODULES := pretrends balance overlap coef_stability bacon anticipation inference \
                    nuisance_diag placebo_harness

define run_identify
	$(foreach m,$(IDENTIFY_MODULES),$(PY) -m src.identification.$(m) --config $(CONF) $(1);)
	$(PY) -m src.report.identification --config $(CONF) $(1)
endef

identify:  ## PHASE 4 -- identification checks on the realized treatment (writes reports/identification.md)
	$(call run_identify,)

# S4 = forecast dose as a share of the fixed 2014 zone peak; onset = +5% (the
# S4-binary specification in docs/phase5_readiness.md).
S4_ARGS ?= --treatment forecast_dose_share_from2015 --threshold 0.05 --tag s4
identify-forecast:  ## PHASE 4 -- the same checks on the anticipatory forecast dose (artifacts suffixed _s4)
	$(call run_identify,$(S4_ARGS))

NARROW_ARGS ?= --exclude-zones AEP,COMED,PSEG,DAY --tag s2narrow
identify-narrow:  ## PHASE 4 -- realized encoding with exposed zones dropped from the comparison set (_s2narrow)
	$(call run_identify,$(NARROW_ARGS))

identify-synthetic:  ## PHASE 4 -- every check against the Phase 1 DGP (demonstrates the checks work)
	$(foreach m,$(IDENTIFY_MODULES),$(PY) -m src.identification.$(m) --config $(CONF) --source synthetic;)

identify-validate:  ## PHASE 4 -- size/power of the pre-trends tests and of the three inference methods (slow, ~1 h)
	$(PY) -m src.identification.pretrends --config $(CONF) --validate
	$(PY) -m src.identification.inference --config $(CONF) --validate

# ---------------------------------------------------------------------------
# Phase 5/6 -- estimation and robustness. The synthetic control is the primary
# arm; the panel arms write underpowered / not-estimable rows with reasons.
# ---------------------------------------------------------------------------
estimate:  ## PHASE 5 -- synthetic control (primary), DiD (diagnostic), DML and causal forest (not estimable, with reasons)
	$(PY) -m src.models.synth         --config $(CONF)
	$(PY) -m src.models.did           --config $(CONF)
	$(PY) -m src.models.dml           --config $(CONF)
	$(PY) -m src.models.causal_forest --config $(CONF)

robustness:  ## PHASE 6 -- null-world placebos, sensitivities, external validation
	$(PY) -m src.identification.placebo_harness --config $(CONF) --phases 4,6
	$(PY) -m src.validation.external_validation --config $(CONF)

# ---------------------------------------------------------------------------
# Results surfaces -- everything a reader looks at is generated here.
# ---------------------------------------------------------------------------
results:  ## RESULTS -- figures, RESULTS.md, results/index.html, results/predictions.csv, findings ledger, memo
	$(PY) -m src.viz.figures        --config $(CONF)
	$(PY) -m src.report.nuisance_importance --config $(CONF)
	$(PY) -m src.report.build_results --config $(CONF)
	$(PY) -m src.report.build_memo  --config $(CONF)

report: results  ## Alias kept for older instructions

test:  ## Run the test suite (slow estimator-recovery tests included)
	uv run pytest

# ---------------------------------------------------------------------------
# Reproduction. `reproduce` regenerates every committed artifact from the cached
# raw layer with no network access; `all` additionally re-pulls the raw data.
# ---------------------------------------------------------------------------
reproduce: validate treatment manifests coverage panel identify identify-forecast identify-narrow \
           identify-synthetic identify-validate estimate robustness results  ## Regenerate every committed artifact from cached raw (no network; ~1.5 h)

all: setup data reproduce  ## Re-pull raw data (network, keys), then reproduce everything

clean:  ## Remove derived artifacts that `reproduce` regenerates (keeps cached raw pulls)
	rm -rf data/processed/* results/tables/* results/figures/* results/index.html results/predictions.csv \
	       reports/memo.md reports/identification*.md reports/panel_profile.md RESULTS.md findings_ledger.csv
