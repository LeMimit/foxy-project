# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import re
import subprocess

from pathlib import Path
from subprocess import CompletedProcess
from tomllib import loads as load_toml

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


def test_add_writes_config_lock_and_checkout(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--ref",
            "v1.0.0",
        ],
    )
    assert result.exit_code == 0, result.stderr
    config = (project / "foxy-project.toml").read_text(encoding="utf-8")
    data = load_toml(config)
    assert data["modules"]["mod"] == {
        "url": str(bare),
        "path": "vendor/mod",
        "ref": "v1.0.0",
    }
    assert read_lock(project).shas == {"mod": remote["first"]}
    checkout = project / "vendor" / "mod"
    assert head_sha(checkout) == remote["first"]
    assert (project / ".gitignore").read_text(encoding="utf-8") == "vendor/mod/\n"


def test_add_no_sync_writes_config_and_lock_without_checkout(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--sha",
            str(remote["second"]),
            "--no-sync",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert read_lock(project).shas == {"mod": remote["second"]}
    assert not (project / "vendor" / "mod").exists()
    assert not (project / ".gitignore").exists()


def test_add_pyproject_preserves_existing_content_and_comments(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    pyproject = project / "pyproject.toml"
    pyproject.write_text(
        '# leading comment\n[project]\nname = "demo"  # trailing\n'
        "\n[tool.ruff]\nline-length = 100\n",
        encoding="utf-8",
    )
    result = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--ref",
            "v0.2.0",
            "--pyproject",
            "--no-sync",
        ],
    )
    assert result.exit_code == 0, result.stderr
    text = pyproject.read_text(encoding="utf-8")
    assert "# leading comment" in text
    assert 'name = "demo"  # trailing' in text
    assert "line-length = 100" in text
    data = load_toml(text)
    assert data["tool"]["foxy-project"]["modules"]["mod"] == {
        "url": str(bare),
        "path": "vendor/mod",
        "ref": "v0.2.0",
    }
    assert not (project / "foxy-project.toml").exists()


def test_add_existing_name_needs_force_then_updates_partially(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    first = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--ref",
            "v1.0.0",
            "--no-sync",
        ],
    )
    assert first.exit_code == 0, first.stderr
    again = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--ref",
            "v0.2.0",
            "--no-sync",
        ],
    )
    assert again.exit_code == 1
    assert "--force" in again.stderr
    # partial update: --sha overwrites and clears the previous ref
    updated = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--sha",
            str(remote["second"]),
            "--force",
            "--no-sync",
        ],
    )
    assert updated.exit_code == 0, updated.stderr
    data = load_toml((project / "foxy-project.toml").read_text(encoding="utf-8"))
    assert data["modules"]["mod"] == {
        "url": str(bare),
        "path": "vendor/mod",
        "sha": str(remote["second"]),
    }
    assert read_lock(project).shas == {"mod": remote["second"]}


def test_add_rejects_both_ref_and_sha_exiting_1_without_writing(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--ref",
            "v1.0.0",
            "--sha",
            str(remote["second"]),
        ],
    )
    assert result.exit_code == 1
    assert not (project / "foxy-project.toml").exists()
    assert not (project / LOCK_FILE).exists()


@pytest.mark.parametrize(
    "flags",
    [
        ["modules", "add", "mod", "--ref", "v1.0.0"],
        ["modules", "add", "mod", "--url", "https://example.com/x.git"],
        [
            "modules",
            "add",
            "mod",
            "--url",
            "https://example.com/x.git",
            "--path",
            "vendor/mod",
        ],
    ],
)
def test_add_missing_required_flags_exits_1_without_writing(
    runner: CliRunner, project: Path, flags: list[str]
) -> None:
    result = runner.invoke(main, flags)
    assert result.exit_code == 1
    assert not (project / "foxy-project.toml").exists()
    assert not (project / LOCK_FILE).exists()


def test_add_path_collision_exits_1_writing_nothing(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"one": {"url": str(bare), "ref": "v1.0.0", "path": "vendor/one"}},
    )
    before = (project / "pyproject.toml").read_bytes()
    result = runner.invoke(
        main,
        [
            "modules",
            "add",
            "two",
            "--url",
            str(bare),
            "--path",
            "vendor/one",
            "--ref",
            "v0.2.0",
        ],
    )
    assert result.exit_code == 1
    assert "vendor/one" in result.stderr
    assert "one" in result.stderr
    assert (project / "pyproject.toml").read_bytes() == before
    assert not (project / "foxy-project.toml").exists()
    assert not (project / LOCK_FILE).exists()


def test_add_unknown_ref_rolls_back_config_and_lock_byte_identical(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    (project / "foxy-project.toml").write_text(
        '# keep me\n[modules.existing]\nurl = "https://example.com/existing.git"\n'
        'ref = "main"\npath = "vendor/existing"\n',
        encoding="utf-8",
    )
    (project / LOCK_FILE).write_text(
        f'[modules.existing]\nsha = "{remote["first"]}"\n', encoding="utf-8"
    )
    config_before = (project / "foxy-project.toml").read_bytes()
    lock_before = (project / LOCK_FILE).read_bytes()
    result = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--ref",
            "no-such-ref",
        ],
    )
    assert result.exit_code == 1
    assert "no-such-ref" in result.stderr
    assert "check the ref name" in result.stderr
    assert (project / "foxy-project.toml").read_bytes() == config_before
    assert (project / LOCK_FILE).read_bytes() == lock_before


def test_remove_deletes_config_and_lock_entries_and_keeps_checkout(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    added = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--ref",
            "v1.0.0",
        ],
    )
    assert added.exit_code == 0, added.stderr
    result = runner.invoke(main, ["modules", "remove", "mod"])
    assert result.exit_code == 0, result.stderr
    data = load_toml((project / "foxy-project.toml").read_text(encoding="utf-8"))
    assert "mod" not in data.get("modules", {})
    assert read_lock(project).shas == {}
    # the checkout and its .gitignore line stay on disk
    checkout = project / "vendor" / "mod"
    assert head_sha(checkout) == remote["first"]
    assert (project / ".gitignore").read_text(encoding="utf-8") == "vendor/mod/\n"
    assert "checkout kept" in result.output


def test_remove_entry_declared_in_pyproject(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    pyproject = project / "pyproject.toml"
    pyproject.write_text(
        '# leading comment\n[project]\nname = "demo"\n', encoding="utf-8"
    )
    added = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--sha",
            str(remote["second"]),
            "--pyproject",
            "--no-sync",
        ],
    )
    assert added.exit_code == 0, added.stderr
    result = runner.invoke(main, ["modules", "remove", "mod"])
    assert result.exit_code == 0, result.stderr
    text = pyproject.read_text(encoding="utf-8")
    assert "# leading comment" in text
    assert 'name = "demo"' in text
    assert "mod" not in (
        load_toml(text).get("tool", {}).get("foxy-project", {}).get("modules", {})
    )
    assert read_lock(project).shas == {}


def test_remove_unknown_name_exits_1(runner: CliRunner, project: Path) -> None:
    result = runner.invoke(main, ["modules", "remove", "nope"])
    assert result.exit_code == 1
    assert "no module 'nope' in the project configuration" in result.stderr


def test_remove_delete_checkout_removes_directory_and_gitignore_line(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    # a similar path must not be over-removed
    (project / ".gitignore").write_text("target/\nvendor/modx/\n", encoding="utf-8")
    added = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--ref",
            "v1.0.0",
        ],
    )
    assert added.exit_code == 0, added.stderr
    result = runner.invoke(main, ["modules", "remove", "mod", "--delete-checkout"])
    assert result.exit_code == 0, result.stderr
    assert not (project / "vendor" / "mod").exists()
    assert (project / ".gitignore").read_text(
        encoding="utf-8"
    ) == "target/\nvendor/modx/\n"
    data = load_toml((project / "foxy-project.toml").read_text(encoding="utf-8"))
    assert "mod" not in data.get("modules", {})
    assert read_lock(project).shas == {}


def test_remove_delete_checkout_refuses_dirty_then_force_deletes(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    added = runner.invoke(
        main,
        [
            "modules",
            "add",
            "mod",
            "--url",
            str(bare),
            "--path",
            "vendor/mod",
            "--ref",
            "v1.0.0",
        ],
    )
    assert added.exit_code == 0, added.stderr
    checkout = project / "vendor" / "mod"
    (checkout / "file.txt").write_text("local edit", encoding="utf-8")
    config_before = (project / "foxy-project.toml").read_bytes()
    lock_before = (project / LOCK_FILE).read_bytes()
    refused = runner.invoke(main, ["modules", "remove", "mod", "--delete-checkout"])
    assert refused.exit_code == 1
    assert "--force" in refused.stderr
    # nothing was touched: the refusal happens before any removal
    assert checkout.exists()
    assert (project / "foxy-project.toml").read_bytes() == config_before
    assert (project / LOCK_FILE).read_bytes() == lock_before
    forced = runner.invoke(
        main, ["modules", "remove", "mod", "--delete-checkout", "--force"]
    )
    assert forced.exit_code == 0, forced.stderr
    assert not checkout.exists()


def test_remove_one_module_keeps_the_other(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    for name, ref, path in (
        ("one", "v1.0.0", "vendor/one"),
        ("two", "v0.2.0", "vendor/two"),
    ):
        result = runner.invoke(
            main,
            [
                "modules",
                "add",
                name,
                "--url",
                str(bare),
                "--path",
                path,
                "--ref",
                ref,
                "--no-sync",
            ],
        )
        assert result.exit_code == 0, result.stderr
    result = runner.invoke(main, ["modules", "remove", "one"])
    assert result.exit_code == 0, result.stderr
    data = load_toml((project / "foxy-project.toml").read_text(encoding="utf-8"))
    assert "one" not in data["modules"]
    assert data["modules"]["two"] == {
        "url": str(bare),
        "path": "vendor/two",
        "ref": "v0.2.0",
    }
    assert read_lock(project).shas == {"two": remote["second"]}
