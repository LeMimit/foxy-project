# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Integration smoke tests for ``foxy-project module sync``.

The runs go through CliRunner, whose stdout is not a terminal, so they
cover the off-terminal path: the plain ``synced <name> (<ref>)`` echo,
the end summary, and the exit codes. The local fixture repos need no
network.
"""

from __future__ import annotations

import subprocess

from pathlib import Path
from typing import Any

import pytest

from click.testing import CliRunner

from foxy_project.__main__ import cli as main
from foxy_project.modules import commands as commands_module
from foxy_project.modules.workspace import cache_path
from foxy_project.modules.workspace import head_sha


def _git(args: list[str], cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, f"git {' '.join(args)}: {result.stderr}"
    return result.stdout.strip()


@pytest.fixture
def remote(tmp_path: Path) -> dict[str, object]:
    """
    A bare remote repository with two commits: the first tagged with an
    annotated tag ``v1.0.0``, the second with a lightweight tag ``v0.2.0``.
    """
    work = tmp_path / "work"
    work.mkdir()
    _git(["init", "-q"], work)
    _git(["config", "user.name", "John Doe"], work)
    _git(["config", "user.email", "john.doe@email"], work)
    _git(["config", "commit.gpgsign", "false"], work)
    (work / "file.txt").write_text("one", encoding="utf-8")
    _git(["add", "file.txt"], work)
    _git(["commit", "-qm", "feat: first"], work)
    first = _git(["rev-parse", "HEAD"], work)
    _git(["tag", "-a", "v1.0.0", "-m", "release one"], work)
    (work / "file.txt").write_text("two", encoding="utf-8")
    _git(["commit", "-qam", "fix: second"], work)
    second = _git(["rev-parse", "HEAD"], work)
    _git(["tag", "v0.2.0"], work)
    bare = tmp_path / "remote.git"
    _git(["clone", "--bare", "--quiet", str(work), str(bare)], tmp_path)
    return {"bare": bare, "first": first, "second": second}


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner(mix_stderr=False)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project root, also a git repository, as the working directory."""
    monkeypatch.chdir(tmp_path)
    _git(["init", "-q"], tmp_path)
    _git(["config", "user.name", "John Doe"], tmp_path)
    _git(["config", "user.email", "john.doe@email"], tmp_path)
    _git(["config", "commit.gpgsign", "false"], tmp_path)
    return tmp_path


def _write_modules_config(
    root: Path,
    modules: dict[str, tuple[str, str, dict[str, tuple[str, str]]]],
) -> None:
    """Write pyproject.toml with the modules and a default group naming them."""
    lines = [
        "[tool.foxy-project]",
        'default-group = "default"',
        "[tool.foxy-project.modules]",
    ]
    for name, (url, path, refs) in modules.items():
        lines.append(f"\n[tool.foxy-project.modules.{name}]")
        lines.append(f'url = "{url.replace(chr(92), "/")}"')
        lines.append(f'path = "{path}"')
        lines.append(f"\n[tool.foxy-project.modules.{name}.refs]")
        for ref_name, (kind, value) in refs.items():
            lines.append(f'{ref_name} = {{ {kind} = "{value}" }}')
    entries = ", ".join(
        f'{name} = "{next(iter(refs))}"' for name, (_, _, refs) in modules.items()
    )
    lines.append("\n[tool.foxy-project.groups]")
    lines.append(f"default = {{ {entries} }}")
    (root / "pyproject.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_sync_materializes_the_locked_checkout_and_exits_zero(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    checkout = project / "vendor" / "shared"
    assert head_sha(checkout) == remote["first"]
    assert (checkout / ".git").is_file()
    assert cache_path(project, checkout).is_dir()
    assert "vendor/shared/" in (project / ".gitignore").read_text(encoding="utf-8")
    # off a terminal the sync keeps the plain per-module echo and adds the summary
    assert "synced shared (v1)" in result.output
    assert "sync done: 1 synced, 0 failed," in result.output
    # the per-module summary line is present, but the step detail is not
    assert "ok" in result.output
    assert "cache" not in result.output
    assert "worktree" not in result.output


def test_sync_with_an_unreachable_url_exits_one_naming_the_module(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    missing = tmp_path / "missing.git"
    _write_modules_config(
        project,
        {"shared": (str(missing), "vendor/shared", {"v1": ("sha", "0" * 40)})},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 1
    # the failure detail prints in the end summary on stdout
    assert "sync done: 0 synced, 1 failed," in result.output
    assert "shared: could not clone" in result.output
    assert "missing.git" in result.output
    assert not (project / "vendor" / "shared").exists()


def test_sync_interrupt_exits_130_and_prints_the_partial_summary(
    runner: CliRunner,
    project: Path,
    remote: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "first": (str(bare), "vendor/first", {"v1": ("ref", "v1.0.0")}),
            "second": (str(bare), "vendor/second", {"v1": ("ref", "v0.2.0")}),
        },
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0

    real_materialize = commands_module.materialize_checkout

    def interrupt_on_second(*args: Any, **kwargs: Any) -> None:
        # the third positional argument is the checkout path
        if str(args[2]).replace("\\", "/").endswith("vendor/second"):
            raise KeyboardInterrupt
        real_materialize(*args, **kwargs)

    monkeypatch.setattr(commands_module, "materialize_checkout", interrupt_on_second)
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 130
    assert "sync interrupted after 1 of 2 modules" in result.output
    assert "first" in result.output
    assert "ok" in result.output
    assert "second" in result.output
    assert "interrupted" in result.output
    assert "sync done" not in result.output
    # the partial summary drops the per-step breakdown
    assert "cache" not in result.output
    assert "worktree" not in result.output


def test_sync_empty_config_prints_no_modules_and_exits_zero(
    runner: CliRunner, project: Path
) -> None:
    (project / "pyproject.toml").write_text("[tool.foxy-project]\n", encoding="utf-8")
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    assert "no modules configured" in result.output
