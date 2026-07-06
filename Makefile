.PHONY: help install test lint fmt run

help:
	@echo "install   - install python deps"
	@echo "test      - run pytest with coverage"
	@echo "lint      - ruff check (PEP 8) + format check"
	@echo "fmt       - auto-format with ruff"
	@echo "run       - start the API (uvicorn, reload)"

install:
	pip install -r requirements.txt

test:
	pytest -q --cov=app --cov-report=term-missing

lint:
	ruff check . && ruff format --check .

fmt:
	ruff format . && ruff check --fix .

run:
	uvicorn app.main:app --reload
