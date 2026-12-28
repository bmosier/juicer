.PHONY: demo test lint typecheck emulator-up emulator-down clean

PYTHON ?= python3

demo:
	PYTHONPATH=src $(PYTHON) -m juicer.demo

test:
	PYTHONPATH=src:functions $(PYTHON) -m unittest discover -s tests -v

pytest:
	pytest -v

lint:
	ruff check src functions tests
	ruff format --check src functions tests

typecheck:
	mypy src

emulator-up:
	docker compose -f local/docker-compose.yaml up -d

emulator-down:
	docker compose -f local/docker-compose.yaml down -v

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage dist build *.egg-info
	find . -type d -name __pycache__ -exec rm -rf {} +
