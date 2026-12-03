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
	uv run pre-commit install
	uv run pre-commit run --all-files

build:
	uv build

run:
	uv run foxy-project --version
