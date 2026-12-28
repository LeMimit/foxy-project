# justfile for foxy-project

set positional-arguments

# Install dependencies and git hooks. Needs uv and pre-commit on PATH.
[script('bash')]
install:
	set -euo pipefail
	if ! command -v pre-commit > /dev/null 2>&1; then
		echo "pre-commit not found on PATH. Install it with: uv tool install pre-commit" >&2
		exit 1
	fi
	uv sync --all-extras
	pre-commit install

# Run all tests, or only the named paths. Extra arguments pass through to pytest.
[script('bash')]
test *TARGETS:
	set -euo pipefail
	if [ "$#" -eq 0 ]; then
		exec uv run pytest tests/
	fi
	exec uv run pytest "$@"

# Lint every file, or only the named files, with pre-commit.
[script('bash')]
lint *FILES:
	set -uo pipefail
	if [ "$#" -eq 0 ]; then
		tree=$(git write-tree) || exit 1
		trap 'git read-tree "$tree" 2>/dev/null; exit 130' INT TERM
		git add -A
		SKIP=no-commit-to-branch pre-commit run --all-files
		rc=$?
		git read-tree "$tree"
		exit "$rc"
	fi
	SKIP=no-commit-to-branch pre-commit run --files "$@"

build:
	uv build

run:
	uv run foxy-project --version

examples:
	@echo "Running all examples..."
	@for f in examples/generate_*.py; do echo "Running: $f"; uv run "$f"; if [ $? -ne 0 ]; then echo "Error running $f"; exit 1; fi; echo ""; done
	@echo "All examples completed successfully."
