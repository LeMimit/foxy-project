#!/usr/bin/env python3
"""Generate changelog with 3 variants, 10 commits each per release, 2 releases."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from foxy_project.changelog.domain_model import Changelog
from foxy_project.changelog.presenter import MarkdownPresenter


changelog = Changelog("Changelog")

# Release 1.0.0
changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 15), "abc123")

# 10 commits for 'api' variant (release 1.0.0)
changelog.add_note("sha1", "feat", "add REST endpoint for users", variant="api")
changelog.add_note("sha2", "feat", "add REST endpoint for products", variant="api")
changelog.add_note("sha3", "fix", "fix pagination bug", variant="api")
changelog.add_note("sha4", "fix", "fix rate limiting", variant="api")
changelog.add_note("sha5", "perf", "optimize query performance", variant="api")
changelog.add_note("sha6", "refactor", "clean up route handlers", variant="api")
changelog.add_note("sha7", "test", "add API integration tests", variant="api")
changelog.add_note("sha8", "docs", "update API docs", variant="api")
changelog.add_note("sha9", "chore", "update API dependencies", variant="api")
changelog.add_note("sha10", "style", "format API code", variant="api")

# 10 commits for 'ui' variant (release 1.0.0)
changelog.add_note("sha11", "feat", "add new dashboard layout", variant="ui")
changelog.add_note("sha12", "feat", "add dark mode support", variant="ui")
changelog.add_note("sha13", "fix", "fix button alignment", variant="ui")
changelog.add_note("sha14", "fix", "fix responsive design", variant="ui")
changelog.add_note("sha15", "perf", "optimize rendering", variant="ui")
changelog.add_note("sha16", "refactor", "clean up component structure", variant="ui")
changelog.add_note("sha17", "test", "add UI component tests", variant="ui")
changelog.add_note("sha18", "docs", "update UI documentation", variant="ui")
changelog.add_note("sha19", "chore", "update UI dependencies", variant="ui")
changelog.add_note("sha20", "style", "format UI code", variant="ui")

# 10 commits for 'cli' variant (release 1.0.0)
changelog.add_note("sha21", "feat", "add new command 'deploy'", variant="cli")
changelog.add_note("sha22", "feat", "add config file support", variant="cli")
changelog.add_note("sha23", "fix", "fix argument parsing", variant="cli")
changelog.add_note("sha24", "fix", "fix output formatting", variant="cli")
changelog.add_note("sha25", "perf", "optimize startup time", variant="cli")
changelog.add_note("sha26", "refactor", "clean up command structure", variant="cli")
changelog.add_note("sha27", "test", "add CLI integration tests", variant="cli")
changelog.add_note("sha28", "docs", "update CLI documentation", variant="cli")
changelog.add_note("sha29", "chore", "update CLI dependencies", variant="cli")
changelog.add_note("sha30", "style", "format CLI code", variant="cli")

# Release 0.9.0
changelog.add_release("0.9.0", "v0.9.0", date(2024, 1, 1), "def456")

# 10 commits for 'api' variant (release 0.9.0)
changelog.add_note("sha31", "feat", "add basic auth endpoint", variant="api")
changelog.add_note("sha32", "feat", "add health check endpoint", variant="api")
changelog.add_note("sha33", "fix", "fix CORS headers", variant="api")
changelog.add_note("sha34", "fix", "fix JSON serialization", variant="api")
changelog.add_note("sha35", "perf", "add response compression", variant="api")
changelog.add_note("sha36", "refactor", "clean up middleware", variant="api")
changelog.add_note("sha37", "test", "add API smoke tests", variant="api")
changelog.add_note("sha38", "docs", "add API quickstart guide", variant="api")
changelog.add_note("sha39", "chore", "setup API project", variant="api")
changelog.add_note("sha40", "style", "format API initial code", variant="api")

# 10 commits for 'ui' variant (release 0.9.0)
changelog.add_note("sha41", "feat", "add login page", variant="ui")
changelog.add_note("sha42", "feat", "add basic layout", variant="ui")
changelog.add_note("sha43", "fix", "fix header positioning", variant="ui")
changelog.add_note("sha44", "fix", "fix footer spacing", variant="ui")
changelog.add_note("sha45", "perf", "optimize initial load", variant="ui")
changelog.add_note("sha46", "refactor", "clean up initial components", variant="ui")
changelog.add_note("sha47", "test", "add UI smoke tests", variant="ui")
changelog.add_note("sha48", "docs", "add UI setup guide", variant="ui")
changelog.add_note("sha49", "chore", "setup UI project", variant="ui")
changelog.add_note("sha50", "style", "format UI initial code", variant="ui")

# 10 commits for 'cli' variant (release 0.9.0)
changelog.add_note("sha51", "feat", "add basic CLI skeleton", variant="cli")
changelog.add_note("sha52", "feat", "add version command", variant="cli")
changelog.add_note("sha53", "fix", "fix help text", variant="cli")
changelog.add_note("sha54", "fix", "fix exit codes", variant="cli")
changelog.add_note("sha55", "perf", "optimize command discovery", variant="cli")
changelog.add_note("sha56", "refactor", "clean up CLI structure", variant="cli")
changelog.add_note("sha57", "test", "add CLI smoke tests", variant="cli")
changelog.add_note("sha58", "docs", "add CLI quickstart", variant="cli")
changelog.add_note("sha59", "chore", "setup CLI project", variant="cli")
changelog.add_note("sha60", "style", "format CLI initial code", variant="cli")

output_path = Path(__file__).parent / "generated"
output_path.mkdir(exist_ok=True)

# Render with compact template (all releases)
presenter_compact = MarkdownPresenter("compact")
output_compact = presenter_compact.present(changelog)
with open(output_path / "output_variants_compact.md", "w", encoding="utf-8") as f:
    f.write(output_compact)
print("Generated output_variants_compact.md with all releases")

# Render with lastrelease template (only latest release)
presenter_last = MarkdownPresenter("lastrelease")
output_last = presenter_last.present(changelog)
with open(output_path / "output_variants_lastrelease.md", "w", encoding="utf-8") as f:
    f.write(output_last)
print("Generated output_variants_lastrelease.md with latest release only")
