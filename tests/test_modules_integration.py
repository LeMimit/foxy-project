# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import re
import subprocess

from pathlib import Path
from subprocess import CompletedProcess

import pytest

from click.testing import CliRunner

from foxy_project.__main__ import cli as main
from foxy_project.modules import workspace
from foxy_project.modules.lock import LOCK_FILE
from foxy_project.modules.lock import read_lock
from foxy_project.modules.workspace import WorkspaceError
from foxy_project.modules.workspace import ensure_ignored
from foxy_project.modules.workspace import head_sha
from foxy_project.modules.workspace import is_dirty
from foxy_project.modules.workspace import is_tracked
from foxy_project.modules.workspace import materialize_checkout
from foxy_project.modules.workspace import resolve_ref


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


def test_resolve_ref_peels_annotated_tag(remote: dict[str, object]) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    # the annotated tag object and the peeled commit differ; resolve to the commit
    assert resolve_ref(str(bare), "v1.0.0") == remote["first"]


def test_resolve_ref_lightweight_tag_and_local_path(remote: dict[str, object]) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    assert resolve_ref(str(bare), "v0.2.0") == remote["second"]
    with pytest.raises(WorkspaceError, match="not found"):
        resolve_ref(str(bare), "v9.9.9")


def test_materialize_first_checkout_detaches_at_sha(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "vendor" / "mod"
    materialize_checkout(str(bare), str(remote["first"]), checkout)
    assert head_sha(checkout) == remote["first"]
    assert (checkout / "file.txt").read_text(encoding="utf-8") == "one"
    assert _git(["rev-parse", "--abbrev-ref", "HEAD"], checkout) == "HEAD"


def test_materialize_rerun_is_a_noop_when_aligned(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "checkout"
    materialize_checkout(str(bare), str(remote["second"]), checkout)
    materialize_checkout(str(bare), str(remote["second"]), checkout)
    assert head_sha(checkout) == remote["second"]
    assert not is_dirty(checkout)


def test_materialize_moves_to_older_locked_sha(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "checkout"
    materialize_checkout(str(bare), str(remote["second"]), checkout)
    materialize_checkout(str(bare), str(remote["first"]), checkout)
    assert head_sha(checkout) == remote["first"]
    assert (checkout / "file.txt").read_text(encoding="utf-8") == "one"


def test_materialize_falls_back_to_full_fetch(
    remote: dict[str, object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    real_run = workspace._run

    def refuse_shallow(args: list[str], cwd: Path) -> CompletedProcess[str]:
        result = real_run(args, cwd)
        if "fetch" in args and "--depth" in args:
            return CompletedProcess(
                args=args,
                returncode=128,
                stdout="",
                stderr="fatal: server does not allow fetching that sha",
            )
        return result

    monkeypatch.setattr(workspace, "_run", refuse_shallow)
    checkout = tmp_path / "checkout"
    # an ancestor sha: only a full fetch guarantees it is present
    materialize_checkout(str(bare), str(remote["first"]), checkout)
    assert head_sha(checkout) == remote["first"]


def test_materialize_refuses_dirty_checkout(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "checkout"
    materialize_checkout(str(bare), str(remote["first"]), checkout)
    (checkout / "file.txt").write_text("local edit", encoding="utf-8")
    with pytest.raises(WorkspaceError, match=re.escape(str(checkout))):
        materialize_checkout(str(bare), str(remote["second"]), checkout)
    assert head_sha(checkout) == remote["first"]


def test_materialize_errors_on_unreachable_sha_naming_the_url(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    bogus = "0" * 40
    with pytest.raises(WorkspaceError, match=re.escape(str(bare))) as exc_info:
        materialize_checkout(str(bare), bogus, tmp_path / "checkout")
    assert bogus in str(exc_info.value)


def test_materialize_refuses_existing_non_repo_path(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "file.txt").write_text("x", encoding="utf-8")
    with pytest.raises(WorkspaceError, match="not a git repository"):
        materialize_checkout("https://example.com/x.git", "0" * 40, plain)


def test_ensure_ignored_appends_once_and_creates_file(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    module_path = root / "vendor" / "mod"
    assert ensure_ignored(root, module_path) is True
    gitignore = root / ".gitignore"
    assert gitignore.read_text(encoding="utf-8") == "vendor/mod/\n"
    assert ensure_ignored(root, module_path) is False
    assert gitignore.read_text(encoding="utf-8") == "vendor/mod/\n"


def test_ensure_ignored_appends_to_existing_file(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    gitignore = root / ".gitignore"
    gitignore.write_text("target/\nno-newline", encoding="utf-8")
    assert ensure_ignored(root, root / "vendor" / "mod") is True
    assert gitignore.read_text(encoding="utf-8") == "target/\nno-newline\nvendor/mod/\n"


def test_is_tracked_detects_files_gitlinks_and_ignores(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    _git(["init", "-q"], root)
    _git(["config", "user.name", "John Doe"], root)
    _git(["config", "user.email", "john.doe@email"], root)
    _git(["config", "commit.gpgsign", "false"], root)
    (root / ".gitignore").write_text("vendor/mod/\n", encoding="utf-8")
    # untracked and ignored module directory
    ignored = root / "vendor" / "mod"
    ignored.mkdir(parents=True)
    (ignored / "file.txt").write_text("x", encoding="utf-8")
    assert is_tracked(root, ignored) is False
    # tracked regular file
    tracked = root / "vendor" / "other"
    tracked.mkdir(parents=True)
    (tracked / "file.txt").write_text("x", encoding="utf-8")
    assert is_tracked(root, tracked) is False
    _git(["add", ".gitignore", "vendor/other/file.txt"], root)
    _git(["commit", "-qm", "feat: track a file"], root)
    assert is_tracked(root, tracked) is True
    # leftover submodule gitlink
    gitlink = root / "vendor" / "link"
    gitlink.mkdir(parents=True)
    _git(["init", "-q"], gitlink)
    # the nested repo does not inherit the outer repo's local config, and CI
    # runners have no global identity, so configure it here as well
    _git(["config", "user.name", "John Doe"], gitlink)
    _git(["config", "user.email", "john.doe@email"], gitlink)
    _git(["config", "commit.gpgsign", "false"], gitlink)
    (gitlink / "file.txt").write_text("x", encoding="utf-8")
    _git(["add", "file.txt"], gitlink)
    _git(["commit", "-qm", "feat: first"], gitlink)
    assert is_tracked(root, gitlink) is False
    _git(["add", "vendor/link"], root)
    _git(["commit", "-qm", "feat: leftover gitlink"], root)
    assert is_tracked(root, gitlink) is True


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


def _write_modules_config(root: Path, modules: dict[str, dict[str, str]]) -> None:
    lines = ["[tool.foxy-project.modules]"]
    for name, entry in modules.items():
        lines.append(f"\n[tool.foxy-project.modules.{name}]")
        for key, value in entry.items():
            lines.append(f'{key} = "{value.replace(chr(92), "/")}"')
    (root / "pyproject.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_lock_writes_lock_from_ref_and_sha_configs(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "tagged": {"url": str(bare), "ref": "v1.0.0", "path": "vendor/tagged"},
            "pinned": {
                "url": str(bare),
                "sha": str(remote["second"]),
                "path": "vendor/pinned",
            },
        },
    )
    result = runner.invoke(main, ["modules", "lock"])
    assert result.exit_code == 0, result.stderr
    lock = read_lock(project)
    assert lock.shas == {"tagged": remote["first"], "pinned": remote["second"]}
    assert (project / LOCK_FILE).exists()


def test_lock_name_updates_one_entry_and_keeps_the_rest(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "one": {"url": str(bare), "ref": "v1.0.0", "path": "vendor/one"},
            "two": {"url": str(bare), "ref": "v0.2.0", "path": "vendor/two"},
        },
    )
    result = runner.invoke(main, ["modules", "lock", "one"])
    assert result.exit_code == 0, result.stderr
    assert read_lock(project).shas == {"one": remote["first"]}
    result = runner.invoke(main, ["modules", "lock", "two"])
    assert result.exit_code == 0, result.stderr
    assert read_lock(project).shas == {"one": remote["first"], "two": remote["second"]}


def test_lock_unknown_name_exits_1(runner: CliRunner, project: Path) -> None:
    _write_modules_config(
        project,
        {
            "one": {
                "url": "https://example.com/one.git",
                "ref": "v1",
                "path": "vendor/one",
            }
        },
    )
    result = runner.invoke(main, ["modules", "lock", "nope"])
    assert result.exit_code == 1


def test_sync_creates_checkout_and_appends_gitignore(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"mod": {"url": str(bare), "ref": "v1.0.0", "path": "vendor/mod"}},
    )
    assert runner.invoke(main, ["modules", "lock"]).exit_code == 0
    result = runner.invoke(main, ["modules", "sync"])
    assert result.exit_code == 0, result.stderr
    checkout = project / "vendor" / "mod"
    assert head_sha(checkout) == remote["first"]
    assert (project / ".gitignore").read_text(encoding="utf-8") == "vendor/mod/\n"


def test_sync_missing_lock_exits_1_with_lock_first_message(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"mod": {"url": str(bare), "ref": "v1.0.0", "path": "vendor/mod"}},
    )
    result = runner.invoke(main, ["modules", "sync"])
    assert result.exit_code == 1
    assert "run foxy-project modules lock first" in result.stderr


def test_sync_stale_lock_exits_1_naming_the_module(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"mod": {"url": str(bare), "sha": str(remote["second"]), "path": "vendor/mod"}},
    )
    # the lock still pins the older sha
    (project / LOCK_FILE).write_text(
        f'[modules.mod]\nsha = "{remote["first"]}"\n', encoding="utf-8"
    )
    result = runner.invoke(main, ["modules", "sync"])
    assert result.exit_code == 1
    assert "mod" in result.stderr
    assert "modules lock" in result.stderr


def test_check_aligned_exits_0(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"mod": {"url": str(bare), "ref": "v1.0.0", "path": "vendor/mod"}},
    )
    assert runner.invoke(main, ["modules", "lock"]).exit_code == 0
    assert runner.invoke(main, ["modules", "sync"]).exit_code == 0
    result = runner.invoke(main, ["modules", "check"])
    assert result.exit_code == 0, result.stderr


def test_check_detects_drift_and_sync_flag_restores_without_touching_lock(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"mod": {"url": str(bare), "ref": "v1.0.0", "path": "vendor/mod"}},
    )
    assert runner.invoke(main, ["modules", "lock"]).exit_code == 0
    assert runner.invoke(main, ["modules", "sync"]).exit_code == 0
    checkout = project / "vendor" / "mod"
    # the checkout is shallow at the locked sha; fetch history so the drift
    # target is present, then move it by hand
    _git(["fetch", "origin"], checkout)
    _git(["checkout", "--detach", str(remote["second"])], checkout)
    result = runner.invoke(main, ["modules", "check"])
    assert result.exit_code == 1
    lock_before = (project / LOCK_FILE).read_bytes()
    result = runner.invoke(main, ["modules", "check", "--sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(checkout) == remote["first"]
    assert (project / LOCK_FILE).read_bytes() == lock_before


def test_check_dirty_checkout_warns_and_exits_0(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"mod": {"url": str(bare), "ref": "v1.0.0", "path": "vendor/mod"}},
    )
    assert runner.invoke(main, ["modules", "lock"]).exit_code == 0
    assert runner.invoke(main, ["modules", "sync"]).exit_code == 0
    (project / "vendor" / "mod" / "file.txt").write_text("local edit", encoding="utf-8")
    result = runner.invoke(main, ["modules", "check"])
    assert result.exit_code == 0, result.stderr
    assert "warning" in result.stderr


def test_check_tracked_module_path_exits_1(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"mod": {"url": str(bare), "ref": "v1.0.0", "path": "vendor/mod"}},
    )
    assert runner.invoke(main, ["modules", "lock"]).exit_code == 0
    assert runner.invoke(main, ["modules", "sync"]).exit_code == 0
    _git(["add", "-f", "vendor/mod"], project)
    result = runner.invoke(main, ["modules", "check"])
    assert result.exit_code == 1
    assert "tracked" in result.stderr


def test_list_shows_aligned_drifted_and_missing_statuses(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "aligned": {"url": str(bare), "ref": "v1.0.0", "path": "vendor/aligned"},
            "absent": {"url": str(bare), "ref": "v0.2.0", "path": "vendor/absent"},
        },
    )
    assert runner.invoke(main, ["modules", "lock"]).exit_code == 0
    assert runner.invoke(main, ["modules", "sync", "aligned"]).exit_code == 0
    result = runner.invoke(main, ["modules", "list"])
    assert result.exit_code == 0, result.stderr
    assert "aligned" in result.output
    assert "missing" in result.output
    # now drift the second checkout instead of leaving it missing
    assert runner.invoke(main, ["modules", "sync", "absent"]).exit_code == 0
    _git(
        ["fetch", "--depth", "1", "origin", str(remote["first"])],
        project / "vendor" / "absent",
    )
    _git(
        ["checkout", "--detach", str(remote["first"])],
        project / "vendor" / "absent",
    )
    result = runner.invoke(main, ["modules", "list"])
    assert "drifted" in result.output
