.PHONY: all setup validate crosswalk describe data events coverage test-live panel identify \
        identify-synthetic identify-validate estimate robustness figures report test clean help \
        treatment forecast-vintages auction-calendar forecast-dose dc-levels dc-panel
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
	$(PY)  -m src.data.dc_levels --config $(CONF)
	$(PY)  -m src.data.treatment --config $(CONF)
	$(PY)  -m src.data.imm       --config $(CONF)
	-$(PY) -m src.data.noaa      --config $(CONF)
	$(PY)  -m src.report.coverage --config $(CONF)

events:  ## RETIRED -- superseded by `make dc-levels` + `make dc-panel`
	@echo "RETIRED. src/data/dc_events.py rebuilt dc_load_events.csv by spreading Dominion's"
	@echo "annual levels into twelve equal monthly increments. That is interpolation (forbidden"
	@echo "by decision A7), and the series it interpolated measures the Dominion Energy EDC,"
	@echo "not the DOM PJM zone (see docs/qa_report.md 5.2). Running it would overwrite the"
	@echo "curated facility events with invented monthly timing."
	@echo ""
	@echo "Use:  make dc-levels   (PJM zone-level realized DC peaks, 4 zones)"
	@echo "      make dc-panel    (derived zone-month panel, reconciliation gated)"
	@exit 1

# ---------------------------------------------------------------------------
# Treatment curation (Parts B-D). Every target below is derived: the CSVs it
# writes are regenerable from source-cited inputs, and `dc-panel` fails rather
# than emit a cell it cannot trace back to a named input row.
# ---------------------------------------------------------------------------
treatment: forecast-vintages auction-calendar forecast-dose dc-levels dc-panel  ## Rebuild the whole treatment layer

forecast-vintages:  ## PART D1/D2 -- extract PJM Table B-1 across 20 forecast vintages (slow: PDF text)
	$(PY) -m src.data.pjm_forecast --config $(CONF)

auction-calendar:  ## PART D3 -- RPM Base Residual Auction calendar from PJM's own reports
	$(PY) -m src.data.auction_calendar --config $(CONF)

forecast-dose:  ## PART D4 -- forecast-dose treatment panel from vintage-over-vintage revisions
	$(PY) -m src.features.forecast_dose --config $(CONF)

dc-levels:  ## PART C -- census-quality zone-level DC load observations (PJM accuracy report)
	$(PY) -m src.data.dc_levels --config $(CONF)

dc-panel:  ## PARTS B/C -- facility registry + derived zone-month panel (reconciliation gated)
	$(PY) -m src.data.dc_panel --config $(CONF)

coverage:  ## PHASE 2.7 -- regenerate results/tables/data_coverage.md
	$(PY) -m src.report.coverage --config $(CONF)

test-live:  ## Live API smoke tests (skipped without credentials)
	uv run pytest -o addopts="-q --strict-markers" -m live

panel:  ## PHASE 3 -- build the zone x month + hourly panels, then profile them
	$(PY) -m src.features.panel_build --config $(CONF)
	$(PY) -m src.report.panel_profile --config $(CONF)

identify:  ## PHASE 4 -- identification checks against the real panel
	$(PY) -m src.identification.pretrends       --config $(CONF)
	$(PY) -m src.identification.balance         --config $(CONF)
	$(PY) -m src.identification.overlap         --config $(CONF)
	$(PY) -m src.identification.coef_stability  --config $(CONF)
	$(PY) -m src.identification.bacon           --config $(CONF)
	$(PY) -m src.identification.anticipation    --config $(CONF)
	$(PY) -m src.identification.inference       --config $(CONF)
	$(PY) -m src.identification.nuisance_diag   --config $(CONF)
	$(PY) -m src.identification.placebo_harness --config $(CONF)
	$(PY) -m src.report.identification          --config $(CONF)

identify-forecast:  ## PHASE 4 -- same checks against the anticipatory forecast dose (S4), artifacts suffixed _s4
	$(PY) -m src.identification.pretrends       --config $(CONF) $(S4_ARGS)
	$(PY) -m src.identification.balance         --config $(CONF) $(S4_ARGS)
	$(PY) -m src.identification.overlap         --config $(CONF) $(S4_ARGS)
	$(PY) -m src.identification.coef_stability  --config $(CONF) $(S4_ARGS)
	$(PY) -m src.identification.bacon           --config $(CONF) $(S4_ARGS)
	$(PY) -m src.identification.anticipation    --config $(CONF) $(S4_ARGS)
	$(PY) -m src.identification.inference       --config $(CONF) $(S4_ARGS)
	$(PY) -m src.identification.nuisance_diag   --config $(CONF) $(S4_ARGS)
	$(PY) -m src.identification.placebo_harness --config $(CONF) $(S4_ARGS)
	$(PY) -m src.report.identification          --config $(CONF) $(S4_ARGS)

# S4 = forecast dose as a share of the fixed 2014 zone peak; onset = +5% (the
# S4-binary specification in docs/phase5_readiness.md). Override on the command
# line, e.g. `make identify-forecast S4_ARGS="--treatment forecast_dose_gw --threshold 1.0 --tag s4gw"`.
S4_ARGS ?= --treatment forecast_dose_share_from2015 --threshold 0.05 --tag s4

identify-synthetic:  ## PHASE 4 -- same checks against the Phase 1 DGP (demonstrates they work)
	$(PY) -m src.identification.pretrends       --config $(CONF) --source synthetic
	$(PY) -m src.identification.balance         --config $(CONF) --source synthetic
	$(PY) -m src.identification.overlap         --config $(CONF) --source synthetic
	$(PY) -m src.identification.coef_stability  --config $(CONF) --source synthetic
	$(PY) -m src.identification.bacon           --config $(CONF) --source synthetic
	$(PY) -m src.identification.anticipation    --config $(CONF) --source synthetic
	$(PY) -m src.identification.inference       --config $(CONF) --source synthetic
	$(PY) -m src.identification.nuisance_diag   --config $(CONF) --source synthetic
	$(PY) -m src.identification.placebo_harness --config $(CONF) --source synthetic

identify-validate:  ## PHASE 4 -- size/power evidence that the pre-trends check works
	$(PY) -m src.identification.pretrends --config $(CONF) --validate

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
