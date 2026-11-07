PY ?= python3
VENV ?= .venv
BIN := $(VENV)/bin
FORK_VENV ?= fork/.venv
RUNS = $(sort $(dir $(wildcard results/20*/run_config.json)))
RUN_ID ?= $(shell date -u +%Y-%m-%d)
TRIALS ?= 1

.PHONY: all setup test grade run estimate mock regen review zip clean

all: setup test grade

setup: $(VENV)/.installed

$(VENV)/.installed: requirements.txt
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -q -r requirements.txt
	touch $@

test: setup
	$(BIN)/pytest -q graders/tests

grade: setup
	@for d in $(RUNS); do $(BIN)/python run_eval.py grade --results $$d || exit 1; done

# The guided condition ran once as a pilot (results/2026-11-02) and is at ceiling, so paid runs are realistic only.
# The reported result is one trial; TRIALS=5 runs more. A finished run directory is resumed, never re-paid.
run: setup
	$(BIN)/python run_eval.py run --trials $(TRIALS) --run-id $(RUN_ID)-realistic --condition realistic

estimate: setup
	$(BIN)/python run_eval.py estimate --trials $(TRIALS)

mock: setup
	rm -rf results/mock results/mock-realistic
	$(BIN)/python run_eval.py run --models mock-oracle,mock-refuse-all,mock-flaky --trials 3 --run-id mock \
		--condition guided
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

review: setup $(FORK_VENV)/.installed
	$(BIN)/python review/render.py

zip:
	@test -z "$$(git status --porcelain)" || (echo "commit or stash changes first" && exit 1)
	mkdir -p dist
	git archive --format=zip -o dist/blindsign.zip HEAD
	@du -h dist/blindsign.zip

clean:
	rm -rf $(VENV) $(FORK_VENV) dist fork/out fork/cache
