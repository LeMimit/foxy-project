# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import os
import subprocess
import tomllib

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from click.testing import CliRunner

from foxy_project.__main__ import cli as main


if TYPE_CHECKING:
    from typing import Any


def _git(*args: str) -> None:
    result = subprocess.run(["git", *args], check=False)
    assert result.returncode == 0, f"git {args[0]} failed"


@pytest.fixture
def runner():
    return CliRunner(mix_stderr=False)


@pytest.fixture
def repo(tmp_path: Path):
    """A git repository in ``tmp_path``, with the cwd moved into it."""
    cwd = Path.cwd()
    os.chdir(tmp_path)
    try:
        _git("init", "-q")
        _git("config", "user.name", "John Doe")
        _git("config", "user.email", "john.doe@email")
        yield tmp_path
    finally:
        os.chdir(cwd)


def _config(repo: Path) -> dict[str, Any]:
    return tomllib.loads((repo / "foxy-project.toml").read_text(encoding="utf-8"))


def test_help_lists_core_flags(runner):
    result = runner.invoke(main, ["init", "--help"])
    assert result.exit_code == 0, result.stderr
    for flag in (
        "--title",
        "--description",
        "--version-type",
        "--local-scheme",
        "--yes",
        "--force",
    ):
        assert flag in result.output


def test_default_content(repo, runner):
    result = runner.invoke(main, ["init", "--yes"])
    assert result.exit_code == 0, result.stderr
    assert _config(repo) == {
        "changelog": {"title": repo.name, "tag_pattern": "semver"},
        "version": {
            "version_scheme": "semver-conventional-commit-foxy",
            "local_scheme": "node-and-date",
        },
    }
    last_line = result.output.strip().splitlines()[-1]
    assert last_line.startswith("Wrote ")
    assert last_line.endswith("foxy-project.toml")


def test_custom_title(repo, runner):
    result = runner.invoke(main, ["init", "--yes", "--title", "My Project"])
    assert result.exit_code == 0, result.stderr
    assert _config(repo)["changelog"]["title"] == "My Project"


def test_description_written_when_given(repo, runner):
    result = runner.invoke(main, ["init", "--yes", "--description", "A demo"])
    assert result.exit_code == 0, result.stderr
    assert _config(repo)["changelog"]["description"] == "A demo"


def test_description_absent_by_default(repo, runner):
    result = runner.invoke(main, ["init", "--yes"])
    assert result.exit_code == 0, result.stderr
    assert "description" not in _config(repo)["changelog"]


@pytest.mark.parametrize(
    ("version_type", "version_scheme", "tag_pattern"),
    [
        ("semver", "semver-conventional-commit-foxy", "semver"),
        ("calendar", "calendar-conventional-commit-foxy", "calendar"),
        ("pep440", "pep440-conventional-commit-foxy", "semver"),
    ],
)
def test_version_type_mapping(repo, runner, version_type, version_scheme, tag_pattern):
    result = runner.invoke(main, ["init", "--yes", "--version-type", version_type])
    assert result.exit_code == 0, result.stderr
    config = _config(repo)
    assert config["version"]["version_scheme"] == version_scheme
    assert config["changelog"]["tag_pattern"] == tag_pattern


def test_local_scheme(repo, runner):
    result = runner.invoke(
        main, ["init", "--yes", "--local-scheme", "no-local-version"]
    )
    assert result.exit_code == 0, result.stderr
    assert _config(repo)["version"]["local_scheme"] == "no-local-version"


def test_shows_resolved_values(repo, runner):
    result = runner.invoke(main, ["init", "--yes"])
    assert result.exit_code == 0, result.stderr
    for line in (
        "title",
        "tag_pattern",
        "version_scheme",
        "local_scheme",
    ):
        assert line in result.output


def test_refusal_writes_nothing(repo, runner):
    result = runner.invoke(main, ["init"], input="n\n")
    assert result.exit_code == 1
    assert not (repo / "foxy-project.toml").exists()


def test_enter_writes_file(repo, runner):
    result = runner.invoke(main, ["init"], input="\n")
    assert result.exit_code == 0, result.stderr
    assert (repo / "foxy-project.toml").exists()


def test_yes_skips_prompt(repo, runner):
    # No stdin: a prompt would hit EOF and abort, so exit 0 proves it was skipped.
    result = runner.invoke(main, ["init", "--yes"])
    assert result.exit_code == 0, result.stderr
    assert (repo / "foxy-project.toml").exists()


def test_existing_file_errors_without_force(repo, runner):
    target = repo / "foxy-project.toml"
    target.write_text("existing", encoding="utf-8")
    result = runner.invoke(main, ["init", "--yes"])
    assert result.exit_code == 1
    assert "foxy-project.toml" in result.stderr
    assert "--force" in result.stderr
    assert target.read_text(encoding="utf-8") == "existing"


def test_force_overwrites(repo, runner):
    target = repo / "foxy-project.toml"
    target.write_text("existing", encoding="utf-8")
    result = runner.invoke(main, ["init", "--force", "--yes"])
    assert result.exit_code == 0, result.stderr
    assert _config(repo)["changelog"]["title"] == repo.name


def test_force_still_prompts(repo, runner):
    target = repo / "foxy-project.toml"
    target.write_text("existing", encoding="utf-8")
    result = runner.invoke(main, ["init", "--force"], input="n\n")
    assert result.exit_code == 1
    assert target.read_text(encoding="utf-8") == "existing"


def test_directory_without_git(tmp_path, runner, monkeypatch):
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    result = runner.invoke(main, ["init"])
    assert result.exit_code == 1
    assert "git init" in result.stderr


CHANGELOG_STRING_FLAGS = (
    ("--output", "CHANGES.md"),
    ("--remote", "upstream"),
    ("--latest-version", "1.2.3"),
    ("--template", "lastrelease"),
    ("--diff-url", "https://example.com/compare/{previous}...{current}"),
    ("--issue-url", "https://example.com/issues/{id}"),
    ("--issue-pattern", r"issues #([\w-]+)"),
    ("--tag-prefix", "v"),
    ("--starting-commit", "abc1234"),
    ("--stopping-commit", "def5678"),
)

VERSION_STRING_FLAGS = (
    ("--version-file-template", "{version}"),
    ("--tag-regex", r"(?P<version>\d+\.\d+)"),
    ("--parentdir-prefix-version", "proj-"),
    ("--fallback-version", "0.1.0"),
)


@pytest.mark.parametrize(("flag", "value"), CHANGELOG_STRING_FLAGS)
def test_changelog_string_flags_write_their_key(repo, runner, flag, value):
    result = runner.invoke(main, ["init", "--yes", flag, value])
    assert result.exit_code == 0, result.stderr
    key = flag.removeprefix("--").replace("-", "_")
    assert _config(repo)["changelog"][key] == value


@pytest.mark.parametrize(("flag", "value"), VERSION_STRING_FLAGS)
def test_version_string_flags_write_their_key(repo, runner, flag, value):
    result = runner.invoke(main, ["init", "--yes", flag, value])
    assert result.exit_code == 0, result.stderr
    key = flag.removeprefix("--").replace("-", "_")
    assert _config(repo)["version"][key] == value


def test_existing_path_flags_write_their_key(repo, runner):
    (repo / "VERSION").write_text("0.1.0\n", encoding="utf-8")
    result = runner.invoke(
        main,
        ["init", "--yes", "--version-file", "VERSION", "--relative-to", "."],
    )
    assert result.exit_code == 0, result.stderr
    version = _config(repo)["version"]
    assert version["version_file"] == "VERSION"
    assert version["relative_to"] == "."


@pytest.mark.parametrize("flag", ("--gitlab", "--github", "--unreleased", "--stdout"))
def test_boolean_flags_write_true(repo, runner, flag):
    result = runner.invoke(main, ["init", "--yes", flag])
    assert result.exit_code == 0, result.stderr
    key = flag.removeprefix("--").replace("-", "_")
    assert _config(repo)["changelog"][key] is True


def test_unset_flags_stay_out_of_the_file(repo, runner):
    result = runner.invoke(main, ["init", "--yes", "--title", "Demo"])
    assert result.exit_code == 0, result.stderr
    config = _config(repo)
    assert set(config["changelog"]) == {"title", "tag_pattern"}
    assert set(config["version"]) == {"version_scheme", "local_scheme"}


def test_template_rejects_unknown_names(repo, runner):
    result = runner.invoke(main, ["init", "--yes", "--template", "custom-name"])
    assert result.exit_code == 2
    assert "Need to pass an embedded template name or a .jinja2 file" in result.stderr


@pytest.mark.parametrize(
    "template", ("compact", "lastrelease", "templates/custom.jinja2")
)
def test_template_accepts_embedded_names_and_jinja2_paths(repo, runner, template):
    result = runner.invoke(main, ["init", "--yes", "--template", template])
    assert result.exit_code == 0, result.stderr
    assert _config(repo)["changelog"]["template"] == template


def test_confirmation_lists_passed_keys(repo, runner):
    result = runner.invoke(main, ["init", "--tag-prefix", "v"], input="n\n")
    assert result.exit_code == 1
    assert "tag_prefix" in result.output
    assert not (repo / "foxy-project.toml").exists()


def test_help_lists_every_flag(runner):
    result = runner.invoke(main, ["init", "--help"])
    assert result.exit_code == 0, result.stderr
    # Split into tokens so --version-file does not match --version-file-template.
    tokens = result.output.split()
    for flag in (
        "--gitlab",
        "--github",
        "--output",
        "--remote",
        "--latest-version",
        "--unreleased",
        "--template",
        "--diff-url",
        "--issue-url",
        "--issue-pattern",
        "--tag-prefix",
        "--stdout",
        "--starting-commit",
        "--stopping-commit",
        "--version-file",
        "--version-file-template",
        "--relative-to",
        "--tag-regex",
        "--parentdir-prefix-version",
        "--fallback-version",
    ):
        assert flag in tokens
