PYTHON ?= python3
export PYTHONPATH := $(CURDIR)/src
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: check test-fast perf soak

# Everything that needs no privileges. Tier D (tests/fsmatrix) and perf are separate.
check:
	$(PYTHON) -m pytest -q tests --ignore=tests/fsmatrix --ignore=tests/perf

test-fast:
	$(PYTHON) -m pytest -q tests/unit tests/structural

perf:
	$(PYTHON) -m pytest -q tests/perf

# M5: 30-minute soak of the recovery properties and the kill loop (log in tests/soak/).
soak:
	tests/soak/run.sh 30
