PYTHON ?= .venv/bin/python
RUFF ?= .venv/bin/ruff
PYTEST ?= .venv/bin/pytest

.PHONY: lint test check

lint:
	$(RUFF) check .
	$(RUFF) format --check .

test:
	$(PYTEST)

check: lint test
