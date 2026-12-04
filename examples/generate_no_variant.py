#!/usr/bin/env python3
"""Generate changelog with no variants (10 commits per release, 3 releases)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from foxy_project.changelog.domain_model import Changelog
from foxy_project.changelog.presenter import MarkdownPresenter


changelog = Changelog("Changelog")

# Release 1.0.0
changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 15), "abc123")
changelog.add_note("sha1", "feat", "add user authentication")
changelog.add_note("sha2", "feat", "add password reset flow")
changelog.add_note("sha3", "fix", "fix login redirect issue")
changelog.add_note("sha4", "fix", "fix session timeout bug")
changelog.add_note("sha5", "perf", "optimize database queries")
changelog.add_note("sha6", "refactor", "clean up auth middleware")
changelog.add_note("sha7", "test", "add integration tests for auth")
changelog.add_note("sha8", "docs", "update API documentation")
changelog.add_note("sha9", "chore", "update dependencies")
changelog.add_note("sha10", "style", "format code with black")

# Release 0.9.0
changelog.add_release("0.9.0", "v0.9.0", date(2024, 1, 1), "def456")
changelog.add_note("sha11", "feat", "add user profile page")
changelog.add_note("sha12", "feat", "add email notifications")
changelog.add_note("sha13", "fix", "fix image upload bug")
changelog.add_note("sha14", "fix", "fix search filtering")
changelog.add_note("sha15", "perf", "optimize list rendering")
changelog.add_note("sha16", "refactor", "clean up service layer")
changelog.add_note("sha17", "test", "add unit tests for services")
changelog.add_note("sha18", "docs", "add user guide")
changelog.add_note("sha19", "chore", "setup CI pipeline")
changelog.add_note("sha20", "style", "format all source files")

# Release 0.8.0
changelog.add_release("0.8.0", "v0.8.0", date(2023, 12, 1), "ghi789")
changelog.add_note("sha21", "feat", "initial database schema")
changelog.add_note("sha22", "feat", "add basic CRUD operations")
changelog.add_note("sha23", "fix", "fix connection pooling")
changelog.add_note("sha24", "fix", "fix error handling")
changelog.add_note("sha25", "perf", "add query caching")
changelog.add_note("sha26", "refactor", "clean up initial codebase")
changelog.add_note("sha27", "test", "add basic test suite")
changelog.add_note("sha28", "docs", "add initial documentation")
changelog.add_note("sha29", "chore", "initialize project")
changelog.add_note("sha30", "style", "setup code style tools")

output_path = Path(__file__).parent / "generated"
output_path.mkdir(exist_ok=True)

# Render with compact template (all releases)
presenter_compact = MarkdownPresenter("compact")
output_compact = presenter_compact.present(changelog)
with open(output_path / "output_no_variant_compact.md", "w", encoding="utf-8") as f:
    f.write(output_compact)
print("Generated output_no_variant_compact.md with all releases")

# Render with lastrelease template (only latest release)
presenter_last = MarkdownPresenter("lastrelease")
output_last = presenter_last.present(changelog)
with open(output_path / "output_no_variant_lastrelease.md", "w", encoding="utf-8") as f:
    f.write(output_last)
print("Generated output_no_variant_lastrelease.md with latest release only")
