# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""The ``init`` command: write ``foxy-project.toml`` at the repository root."""

from __future__ import annotations

import subprocess

from pathlib import Path
from typing import TYPE_CHECKING

import click

from foxy_project.changelog.changelog import validate_template
from foxy_project.config.pyproject_reading import FOXY_PROJECT_TOML
from foxy_project.init.config_writing import write_config


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence


_VERSION_TYPES = ("semver", "calendar", "pep440")

_LOCAL_SCHEMES = ("node-and-date", "node-and-distance", "no-local-version")

# The changelog tag pattern that fits each version type.
_TAG_PATTERNS = {"semver": "semver", "calendar": "calendar", "pep440": "semver"}


def _run(args: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def _repository_root() -> Path:
    """The repository root, from ``git rev-parse --show-toplevel`` in the cwd."""
    result = _run(["rev-parse", "--show-toplevel"], cwd=Path.cwd())
    if result.returncode != 0:
        raise click.ClickException(
            "No git repository found in the current directory."
            " Run 'git init' to create one."
        )
    return Path(result.stdout.strip())


def _build_section(values: Mapping[str, str | bool | None]) -> dict[str, str | bool]:
    """One TOML table: the keys in reference order, without the unset ones."""
    section: dict[str, str | bool] = {}
    for key, value in values.items():
        if value is not None:
            section[key] = value
    return section


def _print_resolved(values: Mapping[str, str | bool]) -> None:
    """Print the resolved values in aligned columns, one key per row."""
    width = max(len(key) for key in values)
    for key, value in values.items():
        if isinstance(value, bool):
            value = "true" if value else "false"
        click.echo(f"{key:<{width}}  {value}")


@click.command(help="Initialize foxy-project in the current git repository.")
@click.option(
    "--title",
    type=str,
    default=None,
    help="The changelog's title [Default: the repository root folder name]",
)
@click.option(
    "--description",
    type=str,
    default=None,
    help="Your project's description",
)
@click.option(
    "--version-type",
    type=click.Choice(_VERSION_TYPES),
    default="semver",
    show_default=True,
    help="The version type, which picks the version scheme and the tag pattern",
)
@click.option(
    "--local-scheme",
    type=click.Choice(_LOCAL_SCHEMES),
    default="node-and-date",
    show_default=True,
    help="How the local version number is constructed",
)
@click.option(
    "--gitlab",
    is_flag=True,
    default=None,
    help="Use the GitLab link pattern",
)
@click.option(
    "--github",
    is_flag=True,
    default=None,
    help="Use the GitHub link pattern",
)
@click.option(
    "--output",
    type=click.Path(),
    default=None,
    help="The file the changelog is written to [Default: CHANGELOG.md]",
)
@click.option(
    "--remote",
    type=str,
    default=None,
    help="The git remote used to build compare links [Default: origin]",
)
@click.option(
    "--latest-version",
    type=str,
    default=None,
    help="Treat this version as the latest release",
)
@click.option(
    "--unreleased",
    is_flag=True,
    default=None,
    help="Include a section for changes after the last tag",
)
@click.option(
    "--template",
    callback=validate_template,
    type=str,
    default=None,
    help="The changelog template: an embedded name or a .jinja2 path [Default: compact]",
)
@click.option(
    "--diff-url",
    type=str,
    default=None,
    help="Override the compare url, use {current} and {previous} for the tags",
)
@click.option(
    "--issue-url",
    type=str,
    default=None,
    help="Override the issue url, use {id} for the issue id",
)
@click.option(
    "--issue-pattern",
    type=str,
    default=None,
    help="Override the regex that finds issue ids in commit messages",
)
@click.option(
    "--tag-prefix",
    type=str,
    default=None,
    help="The prefix used in version tags [Default: empty]",
)
@click.option(
    "--stdout",
    is_flag=True,
    default=None,
    help="Print the changelog instead of writing it to the output file",
)
@click.option(
    "--starting-commit",
    type=str,
    default=None,
    help="The first commit to include",
)
@click.option(
    "--stopping-commit",
    type=str,
    default=None,
    help="The last commit to include [Default: HEAD]",
)
@click.option(
    "--version-file",
    type=click.Path(exists=True),
    default=None,
    help="A file written with the current version",
)
@click.option(
    "--version-file-template",
    type=str,
    default=None,
    help="A format string for the version file",
)
@click.option(
    "--relative-to",
    type=click.Path(exists=True),
    default=None,
    help="A file or directory from which the repository root is resolved",
)
@click.option(
    "--tag-regex",
    type=str,
    default=None,
    help="A Python regex that extracts the version from any SCM tag",
)
@click.option(
    "--parentdir-prefix-version",
    type=str,
    default=None,
    help="A prefix stripped from the parent directory name when detection fails",
)
@click.option(
    "--fallback-version",
    type=str,
    default=None,
    help="The version to use when no detection method works",
)
@click.option(
    "--yes",
    is_flag=True,
    default=False,
    help="Skip the confirmation prompt and write the file",
)
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="Overwrite an existing foxy-project.toml",
)
def init(
    title: str | None,
    description: str | None,
    version_type: str,
    local_scheme: str,
    gitlab: bool | None,
    github: bool | None,
    output: str | None,
    remote: str | None,
    latest_version: str | None,
    unreleased: bool | None,
    template: str | None,
    diff_url: str | None,
    issue_url: str | None,
    issue_pattern: str | None,
    tag_prefix: str | None,
    stdout: bool | None,
    starting_commit: str | None,
    stopping_commit: str | None,
    version_file: str | None,
    version_file_template: str | None,
    relative_to: str | None,
    tag_regex: str | None,
    parentdir_prefix_version: str | None,
    fallback_version: str | None,
    yes: bool,
    force: bool,
) -> None:
    root = _repository_root()
    target = root / FOXY_PROJECT_TOML
    if target.exists() and not force:
        raise click.ClickException(
            f"{target} already exists. Pass --force to overwrite it."
        )

    # Keys in configuration reference order. Unset flags stay None and drop out,
    # so the file only holds the core keys and the flags the user passed.
    changelog = _build_section(
        {
            "gitlab": gitlab,
            "github": github,
            "title": root.name if title is None else title,
            "description": description,
            "output": output,
            "remote": remote,
            "latest_version": latest_version,
            "unreleased": unreleased,
            "template": template,
            "diff_url": diff_url,
            "issue_url": issue_url,
            "issue_pattern": issue_pattern,
            "tag_pattern": _TAG_PATTERNS[version_type],
            "tag_prefix": tag_prefix,
            "stdout": stdout,
            "starting_commit": starting_commit,
            "stopping_commit": stopping_commit,
        }
    )
    version = _build_section(
        {
            "version_scheme": f"{version_type}-conventional-commit-foxy",
            "local_scheme": local_scheme,
            "version_file": version_file,
            "version_file_template": version_file_template,
            "relative_to": relative_to,
            "tag_regex": tag_regex,
            "parentdir_prefix_version": parentdir_prefix_version,
            "fallback_version": fallback_version,
        }
    )

    _print_resolved({**changelog, **version})
    if not yes and not click.confirm(f"Write {target}?", default=True):
        raise click.exceptions.Abort()

    write_config(root, changelog, version)
    click.echo(f"Wrote {target}")
