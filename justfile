# justfile for foxy-project

install:
	uv sync --all-extras
	pre-commit install

test:
	uv run pytest tests/

test-cov:
	uv run coverage run -m pytest tests/
	uv run coverage report

lint:
	uv run ruff check .

lint-fix:
	uv run ruff check --fix .

type-check:
	uv run ty check src/foxy_project tests/

precommit:
	pre-commit run --all-files

build:
	uv build

run:
	uv run foxy-project --version

examples:
	@echo "Running all examples..."
	@for f in examples/generate_*.py; do echo "Running: $f"; uv run "$f"; if [ $? -ne 0 ]; then echo "Error running $f"; exit 1; fi; echo ""; done
	@echo "All examples completed successfully."
