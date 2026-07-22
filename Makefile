.PHONY: all setup validate data panel identify estimate robustness figures report test clean help
.DEFAULT_GOAL := help

PY := uv run python
CONF := conf/config.yaml

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

setup:  ## Install the environment (uv sync)
	uv sync --extra dev

validate:  ## PHASE 1 -- recover a known effect on synthetic data (gate for all real work)
	$(PY) -m src.validation.synthetic_data_check --config $(CONF)

data:  ## PHASE 2 -- pull + cache every raw source
	$(PY) -m src.data.eia   --config $(CONF)
	$(PY) -m src.data.pjm   --config $(CONF)
	$(PY) -m src.data.lbnl  --config $(CONF)
	$(PY) -m src.data.noaa  --config $(CONF)

panel:  ## PHASE 3 -- build zone x month (and hourly) panels
	$(PY) -m src.features.panel_build --config $(CONF)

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

all: setup validate data panel identify estimate robustness figures report  ## Reproduce everything end to end

clean:  ## Remove derived artifacts (keeps cached raw pulls)
	rm -rf data/processed/* results/tables/* results/figures/* reports/memo.md
