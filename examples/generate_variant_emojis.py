#!/usr/bin/env python3
"""Generate changelog with variant emojis configured via TOML."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from foxy_project.changelog._config import Configuration
from foxy_project.changelog.presenter import MarkdownPresenter
from foxy_project.config.pyproject_reading import get_args_for_pyproject
from foxy_project.config.pyproject_reading import read_changelog_config


# Read configuration from example TOML file
config_path = Path(__file__).parent / "foxy-project-emoji.toml"
pyproject_data = read_changelog_config(
    setion_name="changelog",
    path=config_path,
    use_tool_name=True,
    require_section=True,
)
args = get_args_for_pyproject(pyproject_data, None, {})
config = Configuration.from_data(args)

print(f"Loaded variant emojis: {list(config.variant_emojis.keys())}")

# Create a mock changelog with variants
from foxy_project.changelog.domain_model import Changelog


changelog = Changelog(config.title or "Changelog")
changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 15), "abc123")

# Add notes for each variant
changelog.add_note("sha1", "feat", "add REST endpoint", variant="api")
changelog.add_note("sha2", "feat", "add CLI command", variant="cli")
changelog.add_note("sha3", "feat", "add dashboard", variant="ui")
changelog.add_note("sha4", "docs", "update API docs", variant="docs")
changelog.add_note("sha5", "chore", "setup CI pipeline", variant="infra")

output_path = Path(__file__).parent / "generated"
output_path.mkdir(exist_ok=True)

# Render with compact template (all releases)
presenter_compact = MarkdownPresenter(
    template="compact",
    variant_emojis=config.variant_emojis,
)
output_compact = presenter_compact.present(changelog)
with open(output_path / "output_variant_emojis_compact.md", "w", encoding="utf-8") as f:
    f.write(output_compact)
print(
    f"Generated changelog with variant emojis (compact): {output_path / 'output_variant_emojis_compact.md'}"
)

# Render with lastrelease template (only latest release)
presenter_last = MarkdownPresenter(
    template="lastrelease",
    variant_emojis=config.variant_emojis,
)
output_last = presenter_last.present(changelog)
with open(
    output_path / "output_variant_emojis_lastrelease.md", "w", encoding="utf-8"
) as f:
    f.write(output_last)
print(
    f"Generated changelog with variant emojis (lastrelease): {output_path / 'output_variant_emojis_lastrelease.md'}"
)
