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
	cd examples && python generate_no_variant.py && python generate_variants.py && python generate_mixed.py
