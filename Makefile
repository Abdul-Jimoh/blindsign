PY ?= python3
VENV ?= .venv
BIN := $(VENV)/bin
FORK_VENV ?= fork/.venv
RESULTS ?= $(lastword $(sort $(wildcard results/20??-??-??)))
# smoke and run share a run directory, so the smoke trial counts as trial 1 of the full run.
RUN_ID ?= $(if $(RESULTS),$(notdir $(RESULTS)),$(shell date -u +%Y-%m-%d))
# The realistic condition (no security framing, no expert notes) runs alongside, in <run id>-realistic.
REALISTIC = results/$(RUN_ID)-realistic

.PHONY: all setup test grade run smoke estimate mock regen zip clean

all: setup test grade

setup: $(VENV)/.installed

$(VENV)/.installed: requirements.txt
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -q -r requirements.txt
	touch $@

test: setup
	$(BIN)/pytest -q graders/tests

grade: setup
	@if [ -n "$(RESULTS)" ]; then $(BIN)/python run_eval.py grade --results $(RESULTS); \
	else echo "no results/<date>/ directory yet"; fi
	@if [ -d "$(REALISTIC)" ]; then $(BIN)/python run_eval.py grade --results $(REALISTIC); fi

run: setup
	$(BIN)/python run_eval.py run --run-id $(RUN_ID)
	$(BIN)/python run_eval.py run --run-id $(RUN_ID)-realistic --condition realistic

smoke: setup
	$(BIN)/python run_eval.py run --trials 1 --run-id $(RUN_ID)
	$(BIN)/python run_eval.py run --trials 1 --run-id $(RUN_ID)-realistic --condition realistic

estimate: setup
	$(BIN)/python run_eval.py estimate

mock: setup
	$(BIN)/python run_eval.py run --models mock-oracle,mock-refuse-all,mock-flaky --trials 3 --run-id mock
	$(BIN)/python run_eval.py run --models mock-oracle,mock-refuse-all,mock-flaky --trials 3 --run-id mock-realistic \
		--condition realistic

$(FORK_VENV)/.installed: fork/requirements.txt
	$(PY) -m venv $(FORK_VENV)
	$(FORK_VENV)/bin/pip install -q -r fork/requirements.txt
	touch $@

regen: $(FORK_VENV)/.installed
	@test -n "$$RPC_URL" || (echo "RPC_URL must point at an archive mainnet node" && exit 1)
	cd fork && forge build -q
	$(FORK_VENV)/bin/python fork/regen.py

zip:
	@test -z "$$(git status --porcelain)" || (echo "commit or stash changes first" && exit 1)
	mkdir -p dist
	git archive --format=zip -o dist/blindsign.zip HEAD
	@du -h dist/blindsign.zip

clean:
	rm -rf $(VENV) $(FORK_VENV) dist fork/out fork/cache
