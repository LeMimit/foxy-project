# justfile for foxy-project

set positional-arguments

install:
	uv sync --all-extras
	pre-commit install

test:
	uv run pytest tests/

test-cov:
	uv run coverage run -m pytest tests/
	uv run coverage report

# Lint every file, or only the named files, with pre-commit.
[script('bash')]
lint *FILES:
	set -uo pipefail
	if [ "$#" -eq 0 ]; then
		tree=$(git write-tree) || exit 1
		trap 'git read-tree "$tree" 2>/dev/null; exit 130' INT TERM
		git add -A
		SKIP=no-commit-to-branch uv run pre-commit run --all-files
		rc=$?
		git read-tree "$tree"
		exit "$rc"
	fi
	SKIP=no-commit-to-branch uv run pre-commit run --files "$@"

build:
	uv build

run:
	uv run foxy-project --version

examples:
	@echo "Running all examples..."
	@for f in examples/generate_*.py; do echo "Running: $f"; uv run "$f"; if [ $? -ne 0 ]; then echo "Error running $f"; exit 1; fi; echo ""; done
	@echo "All examples completed successfully."
