.PHONY: all setup validate crosswalk describe data coverage test-live panel identify estimate robustness figures report test clean help
.DEFAULT_GOAL := help

PY := uv run python
CONF := conf/config.yaml
export MPLCONFIGDIR := $(CURDIR)/.cache/matplotlib
export XDG_CACHE_HOME := $(CURDIR)/.cache

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

setup:  ## Install the environment (uv sync)
	uv sync --extra dev

validate:  ## PHASE 1 -- recover a known effect on synthetic data (gate for all real work)
	$(PY) -m src.validation.synthetic_data_check --config $(CONF)

crosswalk:  ## PHASE 2.0 -- build the zone/BA crosswalk and the zone x county map
	$(PY) -m src.data.crosswalk --config $(CONF) --county-map

describe:  ## PHASE 2.2/2.3 -- print live API metadata and reconcile against config
	-$(PY) -m src.data.eia --config $(CONF) --describe
	-$(PY) -m src.data.pjm --config $(CONF) --describe

data: crosswalk  ## PHASE 2 -- pull + cache every raw source (pending sources are flagged, not faked)
	-$(PY) -m src.data.eia       --config $(CONF)
	$(PY)  -m src.data.pjm       --config $(CONF) --capacity
	-$(PY) -m src.data.pjm       --config $(CONF) --lmp
	$(PY)  -m src.data.treatment --config $(CONF)
	$(PY)  -m src.data.imm       --config $(CONF)
	-$(PY) -m src.data.noaa      --config $(CONF)
	$(PY)  -m src.report.coverage --config $(CONF)

coverage:  ## PHASE 2.7 -- regenerate results/tables/data_coverage.md
	$(PY) -m src.report.coverage --config $(CONF)

test-live:  ## Live API smoke tests (skipped without credentials)
	uv run pytest -o addopts="-q --strict-markers" -m live

panel:  ## PHASE 3 -- build the zone x month + hourly panels, then profile them
	$(PY) -m src.features.panel_build --config $(CONF)
	$(PY) -m src.report.panel_profile --config $(CONF)

identify:  ## PHASE 4 -- pre-trends, coefficient stability, placebo scaffolding
	$(PY) -m src.identification.pretrends     --config $(CONF)
	$(PY) -m src.identification.coef_stability --config $(CONF)

estimate:  ## PHASE 5 -- DML headline, dose-response, DiD, synthetic control, causal forest
	$(PY) -m src.models.dml           --config $(CONF)
	$(PY) -m src.models.did           --config $(CONF)
	$(PY) -m src.models.synth         --config $(CONF)
	$(PY) -m src.models.causal_forest --config $(CONF)

robustness:  ## PHASE 6 -- placebo suite, leave-one-out, external validation
	$(PY) -m src.identification.placebo          --config $(CONF)
	$(PY) -m src.validation.external_validation  --config $(CONF)

figures:  ## PHASE 7 -- all figures
	$(PY) -m src.viz.figures --config $(CONF)

report:  ## PHASE 7 -- the one-page memo
	$(PY) -m src.report.build_memo --config $(CONF)

test:  ## Run the test suite
	uv run pytest

all: setup validate data panel identify estimate robustness figures report  ## Reproduce everything; unavailable inputs are reported, not fabricated

clean:  ## Remove derived artifacts (keeps cached raw pulls)
	rm -rf data/processed/* results/tables/* results/figures/* reports/memo.md
