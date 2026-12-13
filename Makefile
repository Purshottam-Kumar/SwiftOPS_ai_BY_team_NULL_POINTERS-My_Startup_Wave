SCENARIO ?= A
SEED ?= 42
ENGINE ?= baseline

.PHONY: run test

run:
	cd backend && .\.venv\Scripts\python.exe -m app.simulation --scenario $(SCENARIO) --seed $(SEED) --engine $(ENGINE)

test:
	cd backend && .\.venv\Scripts\python.exe -m pytest -q
