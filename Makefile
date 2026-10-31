PY ?= python3
VENV ?= .venv
BIN := $(VENV)/bin
FORK_VENV ?= fork/.venv
RESULTS ?= $(lastword $(sort $(wildcard results/20*)))

.PHONY: all setup test grade run regen zip clean

all: setup test grade

setup: $(VENV)/.installed

$(VENV)/.installed: requirements.txt
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -q -r requirements.txt
	touch $@

test: setup
	$(BIN)/pytest -q graders/tests

grade: setup
	$(BIN)/python run_eval.py grade --results $(RESULTS)

run: setup
	$(BIN)/python run_eval.py run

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
