# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import re
import shutil
import subprocess

from pathlib import Path
from tomllib import loads as load_toml

import pytest

from click.testing import CliRunner

from foxy_project.__main__ import cli as main
from foxy_project.modules import workspace
from foxy_project.modules.config import ModuleConfigError
from foxy_project.modules.config import Ref
from foxy_project.modules.config import RefFilter
from foxy_project.modules.config import read_modules
from foxy_project.modules.lock import LOCK_FILE
from foxy_project.modules.lock import Lock
from foxy_project.modules.lock import read_lock
from foxy_project.modules.lock import write_lock
from foxy_project.modules.workspace import WorkspaceError
from foxy_project.modules.workspace import cache_path
from foxy_project.modules.workspace import ensure_cache
from foxy_project.modules.workspace import ensure_ignored
from foxy_project.modules.workspace import ensure_sha
from foxy_project.modules.workspace import has_nested_project
from foxy_project.modules.workspace import has_submodules
from foxy_project.modules.workspace import head_sha
from foxy_project.modules.workspace import is_dirty
from foxy_project.modules.workspace import is_tracked
from foxy_project.modules.workspace import materialize_checkout
from foxy_project.modules.workspace import resolve_ref
from foxy_project.modules.workspace import sync_nested
from foxy_project.modules.workspace import sync_submodules
from foxy_project.modules.workspace import verify_nested
from foxy_project.modules.workspace import verify_submodules


def _git(args: list[str], cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, f"git {' '.join(args)}: {result.stderr}"
    return result.stdout.strip()


def _git_config(repo: Path, key: str) -> str | None:
    """The value of a git config key in ``repo``, None when the key is unset."""
    result = subprocess.run(
        ["git", "config", "--get", key],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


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


# The url classification from the settled decisions: remote urls are
# ``scheme://`` urls with a two-character minimum scheme or the scp syntax;
# Windows drive paths, UNC paths, relative paths, absolute POSIX paths, and
# Windows paths containing ``@`` are all local.
URL_CLASSIFICATION: list[tuple[str, bool]] = [
    ("https://github.com/org/repo.git", True),
    ("file:///srv/git/repo.git", True),
    ("ssh://git@github.com/org/repo.git", True),
    ("git://github.com/org/repo.git", True),
    ("git@github.com:org/repo.git", True),
    ("deploy@example.com:/srv/git/repo.git", True),
    ("C://Users/x/repo.git", False),
    ("C:/Users/x/repo.git", False),
    ("C:\\Users\\x\\repo.git", False),
    ("c://Users/x/repo.git", False),
    ("\\\\server\\share\\repo.git", False),
    ("./repo.git", False),
    ("/srv/git/repo.git", False),
    ("C:/Users/bilou@work/repo.git", False),
]


@pytest.mark.parametrize("url,expected", URL_CLASSIFICATION)
def test_is_remote_url(url: str, expected: bool) -> None:
    assert workspace._is_remote_url(url) is expected


def test_cache_path_keys_on_the_checkout_path(tmp_path: Path) -> None:
    root = tmp_path / "project"
    cache_root = root / ".git" / "foxy-project" / "cache"
    assert cache_path(root, root / "vendor" / "shared") == (
        cache_root / "vendor" / "shared.git"
    )
    # a nested checkout keys under its parent module path
    assert cache_path(root, root / "vendor" / "shared" / "vendor" / "deep") == (
        cache_root / "vendor" / "shared" / "vendor" / "deep.git"
    )


def test_cache_path_of_an_absolute_path_outside_the_root_flattens_the_key(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    outside = tmp_path / "elsewhere" / "repo"
    cache = cache_path(root, outside)
    cache_root = root / ".git" / "foxy-project" / "cache"
    assert cache.parent == cache_root
    # one flattened segment: no separator survives inside the key
    expected = workspace._flatten_key(outside.resolve().as_posix())
    assert cache.name == f"{expected}.git"
    assert "/" not in cache.name


def test_flatten_key_collapses_separators_and_drive_colons() -> None:
    assert workspace._flatten_key("/srv/git/repo") == "srv-git-repo"
    assert workspace._flatten_key("C:/Users/x/repo") == "C--Users-x-repo"
    assert workspace._flatten_key("//server/share/repo") == "server-share-repo"


def test_ensure_cache_local_clone_has_no_partial_clone_filter(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    cache = tmp_path / "cache" / "mod.git"
    ensure_cache(str(bare), cache)
    assert cache.is_dir()
    assert _git_config(cache, "remote.origin.partialclonefilter") is None
    assert _git_config(cache, "remote.origin.promisor") is None


def test_ensure_cache_file_url_clone_sets_the_blobless_filter(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    cache = tmp_path / "cache" / "mod.git"
    ensure_cache(bare.as_uri(), cache)
    assert _git_config(cache, "remote.origin.partialclonefilter") == "blob:none"
    assert _git_config(cache, "remote.origin.promisor") == "true"


def test_ensure_sha_accepts_every_commit_of_the_clone(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    cache = tmp_path / "cache" / "mod.git"
    ensure_cache(str(bare), cache)
    ensure_sha(cache, str(bare), str(remote["first"]))
    ensure_sha(cache, str(bare), str(remote["second"]))


def test_ensure_sha_does_not_fetch_when_the_sha_is_cached(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    cache = tmp_path / "cache" / "mod.git"
    ensure_cache(str(bare), cache)
    ensure_sha(cache, str(bare), str(remote["second"]))
    # point origin at a dead path: a silent fetch would fail the test
    dead = tmp_path / "dead.git"
    _git(["remote", "set-url", "origin", str(dead)], cache)
    ensure_sha(cache, str(dead), str(remote["second"]))


def test_ensure_sha_fetches_a_sha_pushed_after_the_clone(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    cache = tmp_path / "cache" / "mod.git"
    ensure_cache(str(bare), cache)
    # a divergent branch and a tag on it, pushed after the cache was cloned:
    # the tip is unreachable from the default branch, so only a branch-and-tag
    # fetch brings it in
    work = tmp_path / "work"
    _git(["checkout", "-qb", "feature", str(remote["first"])], work)
    (work / "extra.txt").write_text("feature", encoding="utf-8")
    _git(["add", "extra.txt"], work)
    _git(["commit", "-qm", "feat: side branch"], work)
    feature_sha = _git(["rev-parse", "HEAD"], work)
    _git(["tag", "feature-tag", feature_sha], work)
    _git(["push", str(bare), "feature", "refs/tags/feature-tag"], work)
    ensure_sha(cache, str(bare), feature_sha)


def test_ensure_sha_errors_on_unreachable_sha_naming_the_url(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    cache = tmp_path / "cache" / "mod.git"
    ensure_cache(str(bare), cache)
    bogus = "0" * 40
    with pytest.raises(WorkspaceError, match=re.escape(str(bare))) as exc_info:
        ensure_sha(cache, str(bare), bogus)
    assert bogus in str(exc_info.value)
    assert "unreachable" in str(exc_info.value)


def test_ensure_cache_rejects_a_corrupt_cache_directory(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    project = tmp_path / "project"
    project.mkdir()
    _git(["init", "-q"], project)
    cache = project / ".git" / "foxy-project" / "cache" / "mod.git"
    cache.mkdir(parents=True)
    (cache / "notes.txt").write_text("not a repository", encoding="utf-8")
    with pytest.raises(WorkspaceError, match=re.escape(str(cache))) as exc_info:
        ensure_cache(str(bare), cache)
    assert "delete" in str(exc_info.value)
    # the corrupt directory is left untouched for the user to inspect
    assert (cache / "notes.txt").exists()


def test_ensure_cache_repoints_origin_when_the_url_changed(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    cache = tmp_path / "cache" / "mod.git"
    ensure_cache(str(bare), cache)
    other = tmp_path / "other.git"
    _git(["clone", "--bare", "--quiet", str(bare), str(other)], tmp_path)
    ensure_cache(str(other), cache)
    assert _git_config(cache, "remote.origin.url") == str(other)
    # the same url again is a no-op: origin stays put
    ensure_cache(str(other), cache)
    assert _git_config(cache, "remote.origin.url") == str(other)


def test_materialize_first_checkout_detaches_at_sha(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "vendor" / "mod"
    cache = tmp_path / "cache" / "mod.git"
    materialize_checkout(str(bare), str(remote["first"]), checkout, cache)
    # the cache is a bare repository, the checkout a worktree and not a clone
    assert _git(["rev-parse", "--is-bare-repository"], cache) == "true"
    assert (checkout / ".git").is_file()
    assert head_sha(checkout) == remote["first"]
    assert (checkout / "file.txt").read_text(encoding="utf-8") == "one"
    assert _git(["rev-parse", "--abbrev-ref", "HEAD"], checkout) == "HEAD"


def test_materialize_rerun_is_a_noop_when_aligned(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "checkout"
    cache = tmp_path / "cache" / "mod.git"
    materialize_checkout(str(bare), str(remote["second"]), checkout, cache)
    materialize_checkout(str(bare), str(remote["second"]), checkout, cache)
    assert head_sha(checkout) == remote["second"]
    assert not is_dirty(checkout)


def test_materialize_moves_to_older_locked_sha(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "checkout"
    cache = tmp_path / "cache" / "mod.git"
    materialize_checkout(str(bare), str(remote["second"]), checkout, cache)
    materialize_checkout(str(bare), str(remote["first"]), checkout, cache)
    assert head_sha(checkout) == remote["first"]
    assert (checkout / "file.txt").read_text(encoding="utf-8") == "one"


def test_materialize_reports_a_failed_fetch_naming_the_url(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "checkout"
    cache = tmp_path / "cache" / "mod.git"
    _git(["clone", "--bare", "--quiet", str(bare), str(cache)], tmp_path)
    # origin equals the configured url, so ensure_cache keeps it, and points
    # at a dead path: the fetch must fail and be reported
    dead = tmp_path / "dead.git"
    _git(["remote", "set-url", "origin", str(dead)], cache)
    bogus = "0" * 40
    with pytest.raises(WorkspaceError, match="could not fetch from"):
        materialize_checkout(str(dead), bogus, checkout, cache)


def test_materialize_refuses_dirty_checkout(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "checkout"
    cache = tmp_path / "cache" / "mod.git"
    materialize_checkout(str(bare), str(remote["first"]), checkout, cache)
    (checkout / "file.txt").write_text("local edit", encoding="utf-8")
    with pytest.raises(WorkspaceError, match=re.escape(str(checkout))):
        materialize_checkout(str(bare), str(remote["second"]), checkout, cache)
    assert head_sha(checkout) == remote["first"]


def test_materialize_errors_on_unreachable_sha_naming_the_url(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "checkout"
    cache = tmp_path / "cache" / "mod.git"
    bogus = "0" * 40
    with pytest.raises(WorkspaceError, match=re.escape(str(bare))) as exc_info:
        materialize_checkout(str(bare), bogus, checkout, cache)
    assert bogus in str(exc_info.value)
    # the unreachable sha stops the sync: no checkout is materialized
    assert not checkout.exists()


def test_materialize_refuses_existing_non_repo_path(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "file.txt").write_text("x", encoding="utf-8")
    cache = tmp_path / "cache" / "mod.git"
    with pytest.raises(WorkspaceError, match="not a git repository"):
        materialize_checkout(str(bare), str(remote["first"]), plain, cache)


def test_materialize_refuses_a_legacy_full_clone(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "checkout"
    _git(["clone", "--quiet", str(bare), str(checkout)], tmp_path)
    cache = tmp_path / "cache" / "mod.git"
    with pytest.raises(WorkspaceError) as exc_info:
        materialize_checkout(str(bare), str(remote["first"]), checkout, cache)
    message = str(exc_info.value)
    assert str(checkout) in message
    assert "delete" in message
    assert "re-run foxy-project module sync" in message
    # the legacy clone is left untouched: no auto-deletion
    assert (checkout / ".git").is_dir()


def test_gitdir_target_parses_the_dot_git_file(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    # no .git file, or one that is not a gitdir pointer: no target
    assert workspace._gitdir_target(checkout) is None
    (checkout / ".git").write_text("garbage", encoding="utf-8")
    assert workspace._gitdir_target(checkout) is None
    # an absolute target is kept, a relative one resolves against the checkout
    absolute = tmp_path / "somewhere" / "else"
    (checkout / ".git").write_text(f"gitdir: {absolute}", encoding="utf-8")
    assert workspace._gitdir_target(checkout) == absolute
    (checkout / ".git").write_text("gitdir: rel-target", encoding="utf-8")
    assert workspace._gitdir_target(checkout) == checkout / "rel-target"


def test_is_worktree_of_requires_an_existing_gitdir_inside_the_cache(
    tmp_path: Path,
) -> None:
    cache = tmp_path / "cache.git"
    checkout = tmp_path / "checkout"
    worktrees = cache / "worktrees" / "mod"
    worktrees.mkdir(parents=True)
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {worktrees}", encoding="utf-8")
    assert workspace._is_worktree_of(checkout, cache) is True
    # the gitdir is gone: the pointer dangles, not a worktree anymore
    shutil.rmtree(worktrees)
    assert workspace._is_worktree_of(checkout, cache) is False
    # a pointer outside the cache is not a worktree of it either
    outside = tmp_path / "outside"
    outside.mkdir()
    (checkout / ".git").write_text(f"gitdir: {outside}", encoding="utf-8")
    assert workspace._is_worktree_of(checkout, cache) is False


def test_materialize_refuses_to_overwrite_a_broken_worktree(
    remote: dict[str, object], tmp_path: Path
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    checkout = tmp_path / "checkout"
    cache = tmp_path / "cache" / "mod.git"
    materialize_checkout(str(bare), str(remote["first"]), checkout, cache)
    # the gitdir inside the cache is gone: the .git file dangles, the
    # worktree is broken, but its contents must not be overwritten
    line = (checkout / ".git").read_text(encoding="utf-8")
    shutil.rmtree(Path(line.removeprefix("gitdir:").strip()))
    with pytest.raises(WorkspaceError) as exc_info:
        materialize_checkout(str(bare), str(remote["second"]), checkout, cache)
    message = str(exc_info.value)
    assert str(checkout) in message
    assert "delete" in message
    # git refuses to re-add over the directory: it is left untouched
    assert (checkout / "file.txt").exists()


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


# A ('ref' | 'sha', pin value) pair.
type RefPin = tuple[str, str]

# A module declaration: (url, path, refs by name).
type ModuleSpec = tuple[str, str, dict[str, RefPin]]

# A (module name, ref name) pair to the filter table of that pin.
type ModuleFilters = dict[tuple[str, str], RefFilter]


def _write_modules_config(
    root: Path,
    modules: dict[str, ModuleSpec],
    *,
    groups: dict[str, dict[str, str]] | None = None,
    default_group: str | None = None,
    filters: ModuleFilters | None = None,
) -> None:
    """Write a pyproject.toml with [tool.foxy-project] modules, groups, default-group."""
    lines = ["[tool.foxy-project]"]
    if default_group is not None:
        lines.append(f'default-group = "{default_group}"')
    lines.append("[tool.foxy-project.modules]")
    for name, (url, path, refs) in modules.items():
        lines.append(f"\n[tool.foxy-project.modules.{name}]")
        lines.append(f'url = "{url.replace(chr(92), "/")}"')
        lines.append(f'path = "{path}"')
        lines.append(f"\n[tool.foxy-project.modules.{name}.refs]")
        for ref_name, (kind, value) in refs.items():
            pin = f'{ref_name} = {{ {kind} = "{value}"'
            ref_filter = filters.get((name, ref_name)) if filters is not None else None
            if ref_filter is not None:
                if ref_filter.include is not None:
                    direction, entries = "include", ref_filter.include
                else:
                    direction, entries = "exclude", ref_filter.exclude
                assert entries is not None
                quoted = ", ".join(f'"{entry}"' for entry in entries)
                pin += f", filter = {{ {direction} = [{quoted}] }}"
            lines.append(f"{pin} }}")
    if groups:
        lines.append("\n[tool.foxy-project.groups]")
        for group, mapping in groups.items():
            entries = ", ".join(
                f'{module} = "{ref}"' for module, ref in mapping.items()
            )
            lines.append(f"{group} = {{ {entries} }}")
    (root / "pyproject.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_lock_resolves_ref_and_sha_pins(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "tagged": (str(bare), "vendor/tagged", {"v1": ("ref", "v1.0.0")}),
            "pinned": (
                str(bare),
                "vendor/pinned",
                {"head": ("sha", str(remote["second"]))},
            ),
        },
    )
    result = runner.invoke(main, ["module", "lock"])
    assert result.exit_code == 0, result.stderr
    lock = read_lock(project)
    assert lock.shas == {
        ("tagged", "v1"): remote["first"],
        ("pinned", "head"): remote["second"],
    }
    assert (project / LOCK_FILE).exists()


def test_lock_resolves_every_ref_of_a_module(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "multi": (
                str(bare),
                "vendor/multi",
                {"one": ("ref", "v1.0.0"), "two": ("ref", "v0.2.0")},
            )
        },
    )
    result = runner.invoke(main, ["module", "lock"])
    assert result.exit_code == 0, result.stderr
    assert read_lock(project).shas == {
        ("multi", "one"): remote["first"],
        ("multi", "two"): remote["second"],
    }


def test_lock_name_updates_one_module_and_keeps_the_rest(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "one": (str(bare), "vendor/one", {"v1": ("ref", "v1.0.0")}),
            "two": (str(bare), "vendor/two", {"v1": ("ref", "v0.2.0")}),
        },
    )
    result = runner.invoke(main, ["module", "lock", "one"])
    assert result.exit_code == 0, result.stderr
    assert read_lock(project).shas == {("one", "v1"): remote["first"]}
    result = runner.invoke(main, ["module", "lock", "two"])
    assert result.exit_code == 0, result.stderr
    assert read_lock(project).shas == {
        ("one", "v1"): remote["first"],
        ("two", "v1"): remote["second"],
    }


def test_lock_name_drops_stale_refs_of_the_module_and_keeps_other_modules(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"mod": (str(bare), "vendor/mod", {"one": ("ref", "v1.0.0")})},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    (project / LOCK_FILE).write_text(
        f'[modules.mod.stale]\nsha = "{remote["second"]}"\n\n'
        f'[modules.other.keep]\nsha = "{remote["first"]}"\n',
        encoding="utf-8",
    )
    result = runner.invoke(main, ["module", "lock", "mod"])
    assert result.exit_code == 0, result.stderr
    assert read_lock(project).shas == {
        ("mod", "one"): remote["first"],
        ("other", "keep"): remote["first"],
    }


def test_lock_unknown_name_exits_1(runner: CliRunner, project: Path) -> None:
    _write_modules_config(
        project,
        {"one": ("https://example.com/one.git", "vendor/one", {"v1": ("ref", "v1")})},
    )
    result = runner.invoke(main, ["module", "lock", "nope"])
    assert result.exit_code == 1


def test_add_new_module_writes_config_lock_and_default_group(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v1.0.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
        ],
    )
    assert result.exit_code == 0, result.stderr
    config = read_modules(project)
    assert config.default_group == "default"
    assert config.groups == {"default": {"shared": "v1"}}
    assert config.modules["shared"].refs == {"v1": Ref(ref="v1.0.0")}
    # the default target is foxy-project.toml, never both files
    assert (project / "foxy-project.toml").exists()
    assert not (project / "pyproject.toml").exists()
    assert read_lock(project).shas == {("shared", "v1"): remote["first"]}
    # add never syncs: no checkout, no .gitignore line, no recorded state
    assert not (project / "vendor" / "shared").exists()
    assert not (project / ".gitignore").exists()
    assert not (project / ".git" / "foxy-project" / "state.toml").exists()
    assert "added module shared" in result.output
    assert "created group 'default' with shared = v1" in result.output
    assert "locked shared.v1" in result.output


def _written_ref(root: Path, module: str, ref_name: str) -> dict[str, object]:
    """The written pin of one ref, as parsed from foxy-project.toml."""
    data = load_toml((root / "foxy-project.toml").read_text(encoding="utf-8"))
    refs = data["modules"][module]["refs"]
    assert isinstance(refs, dict)
    written = refs[ref_name]
    assert isinstance(written, dict)
    return written


def test_add_no_nested_writes_the_key(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v1.0.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
            "--no-nested",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert _written_ref(project, "shared", "v1") == {
        "ref": "v1.0.0",
        "nested": False,
    }
    assert read_modules(project).modules["shared"].refs["v1"].nested is False


def test_add_without_the_flag_writes_no_nested_key(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v1.0.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert _written_ref(project, "shared", "v1") == {"ref": "v1.0.0"}
    assert read_modules(project).modules["shared"].refs["v1"].nested is True


def test_re_add_without_the_flag_keeps_the_stored_value(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    first = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v1.0.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
            "--no-nested",
        ],
    )
    assert first.exit_code == 0, first.stderr
    # re-add the same ref name with a new pin and no flag: the value stays
    second = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v0.2.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
        ],
    )
    assert second.exit_code == 0, second.stderr
    assert _written_ref(project, "shared", "v1") == {
        "ref": "v0.2.0",
        "nested": False,
    }


def test_flag_overrides_the_stored_value(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    base = [
        "module",
        "add",
        "shared",
        "--name",
        "v1",
        "--ref",
        "v1.0.0",
        "--url",
        str(bare),
        "--path",
        "vendor/shared",
    ]
    assert runner.invoke(main, [*base, "--no-nested"]).exit_code == 0
    # --nested flips the stored false back to the default: the key is dropped
    result = runner.invoke(main, [*base, "--nested"])
    assert result.exit_code == 0, result.stderr
    assert _written_ref(project, "shared", "v1") == {"ref": "v1.0.0"}
    # --no-nested writes false again
    result = runner.invoke(main, [*base, "--no-nested"])
    assert result.exit_code == 0, result.stderr
    assert _written_ref(project, "shared", "v1") == {
        "ref": "v1.0.0",
        "nested": False,
    }


def test_new_ref_of_an_existing_module_defaults_to_nested_true(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    base = [
        "module",
        "add",
        "shared",
        "--url",
        str(bare),
        "--path",
        "vendor/shared",
    ]
    first = runner.invoke(
        main, [*base, "--name", "v1", "--ref", "v1.0.0", "--no-nested"]
    )
    assert first.exit_code == 0, first.stderr
    second = runner.invoke(main, [*base, "--name", "v2", "--ref", "v0.2.0"])
    assert second.exit_code == 0, second.stderr
    assert _written_ref(project, "shared", "v1") == {
        "ref": "v1.0.0",
        "nested": False,
    }
    assert _written_ref(project, "shared", "v2") == {"ref": "v0.2.0"}


def _add_shared(runner: CliRunner, bare: Path, *extra: str):
    """Add module shared at ref v1.0.0 with the extra flags, and return the result."""
    return runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v1.0.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
            *extra,
        ],
    )


def test_add_filter_include_writes_both_entries(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = _add_shared(
        runner, bare, "--filter-include", "docs", "--filter-include", "README.md"
    )
    assert result.exit_code == 0, result.stderr
    assert _written_ref(project, "shared", "v1") == {
        "ref": "v1.0.0",
        "filter": {"include": ["docs", "README.md"]},
    }
    pin = read_modules(project).modules["shared"].refs["v1"]
    assert pin.filter == RefFilter(include=("docs", "README.md"))


def test_add_filter_exclude_writes_the_exclude_key(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = _add_shared(runner, bare, "--filter-exclude", "tests")
    assert result.exit_code == 0, result.stderr
    assert _written_ref(project, "shared", "v1") == {
        "ref": "v1.0.0",
        "filter": {"exclude": ["tests"]},
    }
    pin = read_modules(project).modules["shared"].refs["v1"]
    assert pin.filter == RefFilter(exclude=("tests",))


def test_re_add_with_a_direction_flag_replaces_the_stored_filter(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    assert (
        _add_shared(
            runner, bare, "--filter-include", "docs", "--filter-include", "README.md"
        ).exit_code
        == 0
    )
    # re-add the same ref name with the other direction: the set is replaced
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v0.2.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
            "--filter-exclude",
            "tests",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert _written_ref(project, "shared", "v1") == {
        "ref": "v0.2.0",
        "filter": {"exclude": ["tests"]},
    }


def test_re_add_without_a_filter_flag_keeps_the_stored_filter(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    assert _add_shared(runner, bare, "--filter-include", "docs").exit_code == 0
    # re-add with a new pin and no filter flag: the stored filter stays
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v0.2.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert _written_ref(project, "shared", "v1") == {
        "ref": "v0.2.0",
        "filter": {"include": ["docs"]},
    }


def test_add_no_filter_clears_the_stored_filter(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    assert _add_shared(runner, bare, "--filter-include", "docs").exit_code == 0
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v0.2.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
            "--no-filter",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert _written_ref(project, "shared", "v1") == {"ref": "v0.2.0"}
    assert read_modules(project).modules["shared"].refs["v1"].filter is None


def test_add_both_filter_directions_in_one_run_fails(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    assert _add_shared(runner, bare).exit_code == 0
    config_before = (project / "foxy-project.toml").read_bytes()
    lock_before = (project / LOCK_FILE).read_bytes()
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v0.2.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
            "--filter-include",
            "docs",
            "--filter-exclude",
            "tests",
        ],
    )
    assert result.exit_code == 1
    assert "not both" in result.stderr
    assert (project / "foxy-project.toml").read_bytes() == config_before
    assert (project / LOCK_FILE).read_bytes() == lock_before


def test_add_no_filter_with_a_direction_flag_fails(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    assert _add_shared(runner, bare).exit_code == 0
    config_before = (project / "foxy-project.toml").read_bytes()
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v0.2.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
            "--no-filter",
            "--filter-include",
            "docs",
        ],
    )
    assert result.exit_code == 1
    assert "--no-filter" in result.stderr
    assert "--filter-include" in result.stderr
    assert (project / "foxy-project.toml").read_bytes() == config_before


@pytest.mark.parametrize("entry", ["", "/docs", "../docs", "C:/docs"])
def test_add_filter_entries_reject_invalid_paths(
    runner: CliRunner, project: Path, remote: dict[str, object], entry: str
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = _add_shared(runner, bare, "--filter-include", entry)
    assert result.exit_code == 1
    assert "relative path" in result.stderr
    assert not (project / "foxy-project.toml").exists()
    assert not (project / LOCK_FILE).exists()


def test_add_re_adds_changed_pin_in_place_and_updates_every_group(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    url = str(bare).replace(chr(92), "/")
    _write_modules_config(
        project,
        {
            "shared": (
                str(bare),
                "vendor/shared",
                {"v1": ("ref", "v0.2.0"), "v2": ("ref", "v1.0.0")},
            )
        },
        groups={"release": {"shared": "v1"}, "dev": {"shared": "v1"}},
        default_group="release",
    )
    # re-adding the existing ref name v1 updates its pin in place
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v1.0.0",
            "--url",
            url,
            "--path",
            "vendor/shared",
        ],
    )
    assert result.exit_code == 0, result.stderr
    config = read_modules(project)
    assert config.modules["shared"].refs["v1"] == Ref(ref="v1.0.0")
    assert config.modules["shared"].refs["v2"] == Ref(ref="v1.0.0")
    assert config.groups == {"release": {"shared": "v1"}, "dev": {"shared": "v1"}}
    # adding a new ref repoints every existing group at it, printing each group
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v3",
            "--ref",
            "v0.2.0",
            "--url",
            url,
            "--path",
            "vendor/shared",
        ],
    )
    assert result.exit_code == 0, result.stderr
    config = read_modules(project)
    assert config.modules["shared"].refs["v3"] == Ref(ref="v0.2.0")
    assert config.groups == {"release": {"shared": "v3"}, "dev": {"shared": "v3"}}
    assert "group 'dev' now pins shared to 'v3'" in result.output
    assert "group 'release' now pins shared to 'v3'" in result.output
    assert read_lock(project).shas == {
        ("shared", "v1"): remote["first"],
        ("shared", "v3"): remote["second"],
    }


def test_add_url_and_path_must_match_the_existing_module(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
    )
    config_before = (project / "pyproject.toml").read_bytes()
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v2",
            "--ref",
            "v0.2.0",
            "--url",
            "https://example.com/other.git",
        ],
    )
    assert result.exit_code == 1
    assert "--url" in result.stderr
    assert "does not match" in result.stderr
    assert (project / "pyproject.toml").read_bytes() == config_before
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v2",
            "--ref",
            "v0.2.0",
            "--path",
            "vendor/other",
        ],
    )
    assert result.exit_code == 1
    assert "--path" in result.stderr
    assert "does not match" in result.stderr
    assert (project / "pyproject.toml").read_bytes() == config_before
    assert not (project / LOCK_FILE).exists()


def test_add_unknown_ref_rolls_back_config_and_lock_byte_identical(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    config_before = (project / "pyproject.toml").read_bytes()
    lock_before = (project / LOCK_FILE).read_bytes()
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v9",
            "--ref",
            "v9.9.9",
            "--url",
            str(bare).replace(chr(92), "/"),
            "--path",
            "vendor/shared",
        ],
    )
    assert result.exit_code == 1
    assert "v9.9.9" in result.stderr
    assert (project / "pyproject.toml").read_bytes() == config_before
    assert (project / LOCK_FILE).read_bytes() == lock_before


def test_add_failure_on_a_new_module_removes_the_created_files(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "fresh",
            "--name",
            "v1",
            "--ref",
            "v9.9.9",
            "--url",
            str(bare),
            "--path",
            "vendor/fresh",
        ],
    )
    assert result.exit_code == 1
    assert not (project / "foxy-project.toml").exists()
    assert not (project / LOCK_FILE).exists()


def test_add_validates_name_and_pin_options(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--ref",
            "v1.0.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
        ],
    )
    assert result.exit_code == 1
    assert "--name REFNAME" in result.stderr
    result = runner.invoke(main, ["module", "add", "shared", "--name", "v1"])
    assert result.exit_code == 1
    assert "exactly one of --ref or --sha" in result.stderr
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v1.0.0",
            "--sha",
            str(remote["first"]),
        ],
    )
    assert result.exit_code == 1
    assert "exactly one of --ref or --sha" in result.stderr
    result = runner.invoke(
        main, ["module", "add", "shared", "--name", "v1", "--ref", "v1.0.0"]
    )
    assert result.exit_code == 1
    assert "--url and --path are required" in result.stderr


def test_add_pyproject_flag_targets_pyproject_and_keeps_one_file(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v1.0.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
            "--pyproject",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert (project / "pyproject.toml").exists()
    assert not (project / "foxy-project.toml").exists()
    assert read_modules(project).default_group == "default"
    # without --pyproject the existing section is updated in place, not split
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v2",
            "--ref",
            "v0.2.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert not (project / "foxy-project.toml").exists()
    config = read_modules(project)
    assert set(config.modules["shared"].refs) == {"v1", "v2"}
    assert config.groups["default"] == {"shared": "v2"}


def test_add_refuses_splitting_the_modules_section_across_files(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    (project / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        f'url = "{str(bare).replace(chr(92), "/")}"\n'
        'path = "vendor/shared"\n'
        "\n"
        "[modules.shared.refs]\n"
        'v1 = { ref = "v1.0.0" }\n',
        encoding="utf-8",
    )
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v2",
            "--ref",
            "v0.2.0",
            "--pyproject",
        ],
    )
    assert result.exit_code == 1
    assert "split it across files" in result.stderr
    assert not (project / "pyproject.toml").exists()


def test_add_group_creates_and_replaces_the_mapping(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")}),
            "other": (str(bare), "vendor/other", {"v1": ("ref", "v0.2.0")}),
        },
    )
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "group",
            "release",
            "--module",
            "shared=v1",
            "--module",
            "other=v1",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert read_modules(project).groups == {"release": {"shared": "v1", "other": "v1"}}
    # re-adding the same group name replaces the mapping wholesale
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "group",
            "release",
            "--module",
            "shared=v1",
            "--module",
            "other=v1",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert "replaced group 'release'" in result.output
    # a partial mapping fails: the group must name every module
    config_before = (project / "pyproject.toml").read_bytes()
    result = runner.invoke(
        main, ["module", "add", "group", "dev", "--module", "shared=v1"]
    )
    assert result.exit_code == 1
    assert "must name every module" in result.stderr
    assert "other" in result.stderr
    assert (project / "pyproject.toml").read_bytes() == config_before
    # unknown module and unknown ref names are rejected
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "group",
            "dev",
            "--module",
            "nope=v1",
            "--module",
            "other=v1",
        ],
    )
    assert result.exit_code == 1
    assert "unknown module 'nope'" in result.stderr
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "group",
            "dev",
            "--module",
            "shared=v9",
            "--module",
            "other=v1",
        ],
    )
    assert result.exit_code == 1
    assert "has no ref 'v9'" in result.stderr
    assert (project / "pyproject.toml").read_bytes() == config_before


def test_edit_group_updates_only_the_named_modules(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (
                str(bare),
                "vendor/shared",
                {"v1": ("ref", "v1.0.0"), "v2": ("ref", "v0.2.0")},
            ),
            "other": (str(bare), "vendor/other", {"v1": ("ref", "v0.2.0")}),
        },
        groups={
            "release": {"shared": "v1", "other": "v1"},
            "dev": {"shared": "v1", "other": "v1"},
        },
        default_group="release",
    )
    result = runner.invoke(
        main, ["module", "edit", "group", "release", "--module", "shared=v2"]
    )
    assert result.exit_code == 0, result.stderr
    config = read_modules(project)
    # only the named module changes; the rest of the mapping and other groups stay
    assert config.groups["release"] == {"shared": "v2", "other": "v1"}
    assert config.groups["dev"] == {"shared": "v1", "other": "v1"}
    assert "edited group 'release': shared = v2" in result.output
    config_before = (project / "pyproject.toml").read_bytes()
    result = runner.invoke(
        main, ["module", "edit", "group", "release", "--module", "nope=v1"]
    )
    assert result.exit_code == 1
    assert "unknown module 'nope'" in result.stderr
    assert (project / "pyproject.toml").read_bytes() == config_before
    result = runner.invoke(
        main, ["module", "edit", "group", "release", "--module", "shared=v9"]
    )
    assert result.exit_code == 1
    assert "has no ref 'v9'" in result.stderr
    assert (project / "pyproject.toml").read_bytes() == config_before
    result = runner.invoke(
        main, ["module", "edit", "group", "nope", "--module", "shared=v1"]
    )
    assert result.exit_code == 1
    assert "no group 'nope'" in result.stderr
    assert "valid groups: dev, release" in result.stderr


def test_edit_group_default_flag_switches_default_group(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (
                str(bare),
                "vendor/shared",
                {"v1": ("ref", "v1.0.0"), "v2": ("ref", "v0.2.0")},
            ),
            "other": (str(bare), "vendor/other", {"v1": ("ref", "v0.2.0")}),
        },
        groups={
            "release": {"shared": "v1", "other": "v1"},
            "dev": {"shared": "v1", "other": "v1"},
        },
        default_group="release",
    )
    config_before = (project / "pyproject.toml").read_bytes()
    # neither flag fails and writes nothing
    result = runner.invoke(main, ["module", "edit", "group", "release"])
    assert result.exit_code == 1
    assert "--module" in result.stderr
    assert "--default" in result.stderr
    assert (project / "pyproject.toml").read_bytes() == config_before
    # --default alone switches the default group and leaves the mapping alone
    result = runner.invoke(main, ["module", "edit", "group", "dev", "--default"])
    assert result.exit_code == 0, result.stderr
    config = read_modules(project)
    assert config.default_group == "dev"
    assert config.groups["dev"] == {"shared": "v1", "other": "v1"}
    assert "set default-group = 'dev'" in result.output
    assert "edited group" not in result.output
    # --default with --module edits the mapping and sets the default together
    result = runner.invoke(
        main,
        ["module", "edit", "group", "release", "--default", "--module", "shared=v2"],
    )
    assert result.exit_code == 0, result.stderr
    config = read_modules(project)
    assert config.default_group == "release"
    assert config.groups["release"] == {"shared": "v2", "other": "v1"}
    assert "edited group 'release': shared = v2" in result.output
    assert "set default-group = 'release'" in result.output
    # an unknown group still fails with the valid-groups hint
    result = runner.invoke(main, ["module", "edit", "group", "nope", "--default"])
    assert result.exit_code == 1
    assert "no group 'nope'" in result.stderr
    assert "valid groups: dev, release" in result.stderr


def test_remove_ref_refusals_force_and_last_ref(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "multi": (
                str(bare),
                "vendor/multi",
                {"v1": ("ref", "v1.0.0"), "v2": ("ref", "v0.2.0")},
            ),
            "single": (str(bare), "vendor/single", {"only": ("ref", "v1.0.0")}),
        },
        groups={"release": {"multi": "v1", "single": "only"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    config_before = (project / "pyproject.toml").read_bytes()
    # a ref still named by a group is refused
    result = runner.invoke(main, ["module", "remove", "multi", "--name", "v1"])
    assert result.exit_code == 1
    assert "still name multi.v1" in result.stderr
    assert "--force" in result.stderr
    assert (project / "pyproject.toml").read_bytes() == config_before
    # --delete-checkout does not apply to a single ref
    result = runner.invoke(
        main, ["module", "remove", "multi", "--name", "v1", "--delete-checkout"]
    )
    assert result.exit_code == 1
    assert "single ref" in result.stderr
    # an unknown ref is refused, naming the valid ones
    result = runner.invoke(main, ["module", "remove", "multi", "--name", "v9"])
    assert result.exit_code == 1
    assert "has no ref 'v9'" in result.stderr
    # the last ref is refused with a hint to remove the whole module
    result = runner.invoke(main, ["module", "remove", "single", "--name", "only"])
    assert result.exit_code == 1
    assert "last ref" in result.stderr
    assert "module remove single" in result.stderr
    # --force rewrites the groups naming the ref and drops its lock entry
    result = runner.invoke(
        main, ["module", "remove", "multi", "--name", "v1", "--force"]
    )
    assert result.exit_code == 0, result.stderr
    config = read_modules(project)
    assert set(config.modules["multi"].refs) == {"v2"}
    assert config.groups["release"] == {"multi": "v2", "single": "only"}
    assert "rewritten from 'v1' to 'v2'" in result.output
    assert read_lock(project).shas == {
        ("multi", "v2"): remote["second"],
        ("single", "only"): remote["first"],
    }


def test_remove_module_drops_it_from_every_group_and_keeps_the_checkout(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")}),
            "other": (str(bare), "vendor/other", {"v1": ("ref", "v0.2.0")}),
        },
        groups={
            "release": {"shared": "v1", "other": "v1"},
            "dev": {"shared": "v1", "other": "v1"},
        },
        default_group="release",
    )
    checkout = project / "vendor" / "shared"
    checkout.mkdir(parents=True)
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "remove", "shared"])
    assert result.exit_code == 0, result.stderr
    config = read_modules(project)
    assert "shared" not in config.modules
    assert config.groups == {"release": {"other": "v1"}, "dev": {"other": "v1"}}
    assert "removed shared from groups dev, release" in result.output
    assert read_lock(project).shas == {("other", "v1"): remote["second"]}
    assert checkout.exists()
    assert "checkout kept" in result.output


def test_remove_module_delete_checkout_and_dirty_refusal(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    checkout = project / "vendor" / "shared"
    materialize_checkout(
        str(bare), str(remote["first"]), checkout, cache_path(project, checkout)
    )
    (checkout / "file.txt").write_text("local edit", encoding="utf-8")
    result = runner.invoke(main, ["module", "remove", "shared", "--delete-checkout"])
    assert result.exit_code == 1
    assert "dirty" in result.stderr
    assert "--force" in result.stderr
    assert checkout.exists()
    result = runner.invoke(
        main, ["module", "remove", "shared", "--delete-checkout", "--force"]
    )
    assert result.exit_code == 0, result.stderr
    assert not checkout.exists()
    assert "deleted checkout vendor/shared" in result.output
    assert "shared" not in read_modules(project).modules


def test_remove_delete_checkout_deletes_the_worktree_and_the_cache(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")}),
            "other": (str(bare), "vendor/other", {"v1": ("ref", "v0.2.0")}),
        },
        groups={"release": {"shared": "v1", "other": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0, "stderr missing"
    checkout = project / "vendor" / "shared"
    cache = cache_path(project, checkout)
    assert checkout.is_dir()
    assert cache.is_dir()
    result = runner.invoke(main, ["module", "remove", "shared", "--delete-checkout"])
    assert result.exit_code == 0, result.stderr
    # both the worktree and the bare cache are gone
    assert not checkout.exists()
    assert not cache.exists()
    assert "deleted checkout vendor/shared" in result.output
    assert "deleted cache" in result.output
    # the .gitignore line goes with the module, the other one stays
    gitignore = (project / ".gitignore").read_text(encoding="utf-8")
    assert "vendor/shared/" not in gitignore
    assert "vendor/other/" in gitignore
    # the module no longer shows in list, and the lock lost its entries
    result = runner.invoke(main, ["module", "list"])
    assert result.exit_code == 0, result.stderr
    assert "shared" not in result.output
    assert "other" in result.output
    assert read_lock(project).shas == {("other", "v1"): remote["second"]}


def test_remove_plain_keeps_the_checkout_and_the_cache(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0, "stderr missing"
    checkout = project / "vendor" / "shared"
    cache = cache_path(project, checkout)
    result = runner.invoke(main, ["module", "remove", "shared"])
    assert result.exit_code == 0, result.stderr
    # both the worktree and the cache stay on disk
    assert checkout.is_dir()
    assert cache.is_dir()
    assert "checkout kept at vendor/shared" in result.output


def test_readd_after_delete_checkout_syncs_with_a_fresh_cache_clone(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0, "stderr missing"
    assert (
        runner.invoke(
            main, ["module", "remove", "shared", "--delete-checkout"]
        ).exit_code
        == 0
    )
    checkout = project / "vendor" / "shared"
    cache = cache_path(project, checkout)
    assert not checkout.exists()
    assert not cache.exists()
    # re-adding the module and syncing clones a fresh cache
    result = runner.invoke(
        main,
        [
            "module",
            "add",
            "shared",
            "--name",
            "v1",
            "--ref",
            "v1.0.0",
            "--url",
            str(bare),
            "--path",
            "vendor/shared",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    assert _git(["rev-parse", "--is-bare-repository"], cache) == "true"
    assert head_sha(checkout) == remote["first"]
    assert (checkout / ".git").is_file()
    assert "vendor/shared/" in (project / ".gitignore").read_text(encoding="utf-8")


def test_remove_group_transfers_or_clears_the_default_group(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}, "dev": {"shared": "v1"}},
        default_group="release",
    )
    result = runner.invoke(main, ["module", "remove", "group", "release"])
    assert result.exit_code == 0, result.stderr
    config = read_modules(project)
    assert config.groups == {"dev": {"shared": "v1"}}
    assert config.default_group == "dev"
    assert "default-group transferred to 'dev'" in result.output
    # removing the last group clears default-group
    result = runner.invoke(main, ["module", "remove", "group", "dev"])
    assert result.exit_code == 0, result.stderr
    config = read_modules(project)
    assert config.groups == {}
    assert config.default_group is None
    assert "cleared default-group" in result.output
    result = runner.invoke(main, ["module", "remove", "group", "nope"])
    assert result.exit_code == 1
    assert "no group 'nope'" in result.stderr


def test_sync_bare_uses_state_then_default_group(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (
                str(bare),
                "vendor/shared",
                {"v1": ("ref", "v1.0.0"), "v2": ("ref", "v0.2.0")},
            )
        },
        groups={"release": {"shared": "v1"}, "dev": {"shared": "v2"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    checkout = project / "vendor" / "shared"
    # bare sync uses default-group and records no state
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(checkout) == remote["first"]
    assert not (project / ".git" / "foxy-project" / "state.toml").exists()
    assert "vendor/shared/" in (project / ".gitignore").read_text(encoding="utf-8")
    # sync GROUP records the group and moves the checkout in place
    result = runner.invoke(main, ["module", "sync", "dev"])
    assert result.exit_code == 0, result.stderr
    state_file = project / ".git" / "foxy-project" / "state.toml"
    assert 'group = "dev"' in state_file.read_text(encoding="utf-8")
    assert head_sha(checkout) == remote["second"]
    # drift: the recorded state wins over default-group on a bare sync
    materialize_checkout(
        str(bare), str(remote["first"]), checkout, cache_path(project, checkout)
    )
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(checkout) == remote["second"]
    # stale state names valid groups
    state_file.write_text('[modules]\ngroup = "gone"\n', encoding="utf-8")
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 1
    assert "no longer exists" in result.stderr
    assert "valid groups: dev, release" in result.stderr
    # no state and no default-group fails with a hint
    state_file.unlink()
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
    )
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 1
    assert "default-group" in result.stderr


def test_sync_dirty_checkout_refuses_after_recording_the_group(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (
                str(bare),
                "vendor/shared",
                {"v1": ("ref", "v1.0.0"), "v2": ("ref", "v0.2.0")},
            )
        },
        groups={"release": {"shared": "v1"}, "dev": {"shared": "v2"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    checkout = project / "vendor" / "shared"
    assert runner.invoke(main, ["module", "sync", "release"]).exit_code == 0
    (checkout / "file.txt").write_text("local edit", encoding="utf-8")
    result = runner.invoke(main, ["module", "sync", "dev"])
    assert result.exit_code == 1
    # the failure detail prints in the end summary on stdout
    assert "dirty" in result.output
    # the group is recorded first, the checkout is untouched
    assert 'group = "dev"' in (
        project / ".git" / "foxy-project" / "state.toml"
    ).read_text(encoding="utf-8")
    assert head_sha(checkout) == remote["first"]


def test_sync_creates_the_cache_and_a_worktree_not_a_clone(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    checkout = project / "vendor" / "shared"
    cache = cache_path(project, checkout)
    # the cache is a bare repository, the checkout a worktree and not a clone
    assert _git(["rev-parse", "--is-bare-repository"], cache) == "true"
    assert (checkout / ".git").is_file()
    assert head_sha(checkout) == remote["first"]
    # the parent sees the path as untracked and ignores it
    assert is_tracked(project, checkout) is False
    assert "vendor/shared/" in (project / ".gitignore").read_text(encoding="utf-8")


def test_sync_resync_is_a_noop_with_an_unreachable_remote(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    spec = {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})}
    groups = {"release": {"shared": "v1"}}
    _write_modules_config(project, spec, groups=groups, default_group="release")
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0, "stderr missing"
    checkout = project / "vendor" / "shared"
    # the remote becomes unreachable: the sha is cached, so the aligned
    # resync must succeed without a fetch — a silent fetch would fail
    dead = str(project / "dead.git")
    _write_modules_config(
        project,
        {"shared": (dead, "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups=groups,
        default_group="release",
    )
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(checkout) == remote["first"]


def test_sync_switches_group_offline_to_an_older_locked_sha(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    refs = {"v1": ("ref", "v1.0.0"), "v2": ("ref", "v0.2.0")}
    groups = {"release": {"shared": "v1"}, "dev": {"shared": "v2"}}
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", refs)},
        groups=groups,
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0, "stderr missing"
    checkout = project / "vendor" / "shared"
    assert runner.invoke(main, ["module", "sync", "dev"]).exit_code == 0
    assert head_sha(checkout) == remote["second"]
    # the remote becomes unreachable: both shas are cached, so switching
    # back to the older sha detaches offline — a fetch would fail
    dead = str(project / "dead.git")
    _write_modules_config(
        project,
        {"shared": (dead, "vendor/shared", refs)},
        groups=groups,
        default_group="release",
    )
    result = runner.invoke(main, ["module", "sync", "release"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(checkout) == remote["first"]


def test_sync_prunes_and_readds_a_deleted_worktree_directory(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0, "stderr missing"
    checkout = project / "vendor" / "shared"
    shutil.rmtree(checkout)
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    # the stale registration is pruned and the worktree re-added at the sha
    assert head_sha(checkout) == remote["first"]
    assert (checkout / ".git").is_file()


def test_sync_refuses_a_legacy_clone_at_the_module_path(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    checkout = project / "vendor" / "shared"
    _git(["clone", "--quiet", str(bare), str(checkout)], project)
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 1
    # the failure detail prints in the end summary on stdout; the long path
    # wraps, so assert the stable parts instead of the whole path
    assert "delete" in result.output
    assert "shared" in result.output
    assert "module sync" in result.output
    # the legacy clone is left untouched: no auto-deletion
    assert (checkout / ".git").is_dir()


def test_sync_refuses_to_overwrite_a_broken_worktree(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0, "stderr missing"
    checkout = project / "vendor" / "shared"
    # the gitdir inside the cache is gone: the .git file dangles, the
    # worktree is broken, but its contents must not be overwritten
    line = (checkout / ".git").read_text(encoding="utf-8")
    shutil.rmtree(Path(line.removeprefix("gitdir:").strip()))
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 1
    # the failure detail prints in the end summary on stdout; the long path
    # wraps, so assert the stable parts instead of the whole path
    assert "delete" in result.output
    assert "shared" in result.output
    assert "module sync" in result.output
    # git refuses to re-add over the directory: it is left untouched
    assert (checkout / "file.txt").exists()


def test_sync_without_a_lock_entry_fails_before_materializing(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    (project / LOCK_FILE).write_text(
        f'[modules.other.keep]\nsha = "{remote["first"]}"\n', encoding="utf-8"
    )
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 1
    assert "has no entry for ref 'v1'" in result.stderr
    assert "module lock" in result.stderr
    assert not (project / "vendor" / "shared").exists()


def test_sync_without_a_git_dir_errors_with_a_fix_hint(
    runner: CliRunner,
    tmp_path: Path,
    remote: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    project = tmp_path / "nogit"
    project.mkdir()
    monkeypatch.chdir(project)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync", "release"])
    assert result.exit_code == 1
    assert "not a git repository" in result.stderr
    assert "git init" in result.stderr


@pytest.fixture
def filter_remote(tmp_path: Path) -> dict[str, object]:
    """A bare remote with a docs tree, source, tests, and a root README."""
    work = tmp_path / "filter_work"
    work.mkdir()
    _git(["init", "-q"], work)
    _git(["config", "user.name", "John Doe"], work)
    _git(["config", "user.email", "john.doe@email"], work)
    _git(["config", "commit.gpgsign", "false"], work)
    for path in (
        "docs/guide.md",
        "docs/ext/deep.md",
        "src/main.py",
        "tests/test_filter.py",
    ):
        target = work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path, encoding="utf-8")
    (work / "README.md").write_text("readme one", encoding="utf-8")
    _git(["add", "-A"], work)
    _git(["commit", "-qm", "feat: first"], work)
    first = _git(["rev-parse", "HEAD"], work)
    _git(["tag", "-a", "v1.0.0", "-m", "release one"], work)
    (work / "README.md").write_text("readme two", encoding="utf-8")
    (work / "docs" / "guide.md").write_text("docs guide two", encoding="utf-8")
    _git(["commit", "-qam", "fix: second"], work)
    second = _git(["rev-parse", "HEAD"], work)
    _git(["tag", "v0.2.0"], work)
    bare = tmp_path / "filter_remote.git"
    _git(["clone", "--bare", "--quiet", str(work), str(bare)], tmp_path)
    return {"bare": bare, "first": first, "second": second}


def _applied_sparse_patterns(checkout: Path) -> tuple[str, ...] | None:
    """The sparse patterns git reports, None when the worktree is full."""
    result = subprocess.run(
        ["git", "sparse-checkout", "list"],
        cwd=checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        return tuple(result.stdout.splitlines())
    assert result.returncode == 128
    assert "not sparse" in result.stderr
    return None


def test_sync_include_filter_lands_only_listed_entries(
    runner: CliRunner, project: Path, filter_remote: dict[str, object]
) -> None:
    bare = filter_remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
        filters={("shared", "v1"): RefFilter(include=("docs", "README.md"))},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    checkout = project / "vendor" / "shared"
    assert (checkout / "docs" / "guide.md").is_file()
    assert (checkout / "docs" / "ext" / "deep.md").is_file()
    assert (checkout / "README.md").is_file()
    assert not (checkout / "src").exists()
    assert not (checkout / "tests").exists()
    assert _applied_sparse_patterns(checkout) == ("/docs", "/README.md")
    # a second sync leaves the filtered worktree aligned and clean
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    assert (checkout / "docs" / "guide.md").is_file()
    assert not (checkout / "src").exists()
    assert _git(["status", "--porcelain"], checkout) == ""


def test_sync_exclude_filter_lands_everything_except_entries(
    runner: CliRunner, project: Path, filter_remote: dict[str, object]
) -> None:
    bare = filter_remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
        filters={("shared", "v1"): RefFilter(exclude=("tests", "src"))},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    checkout = project / "vendor" / "shared"
    assert (checkout / "README.md").is_file()
    assert (checkout / "docs" / "guide.md").is_file()
    assert not (checkout / "src").exists()
    assert not (checkout / "tests").exists()
    assert _applied_sparse_patterns(checkout) == ("/*", "!/tests", "!/src")


def test_sync_missing_filter_entry_fails_and_other_modules_sync(
    runner: CliRunner, project: Path, filter_remote: dict[str, object]
) -> None:
    bare = filter_remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "bad": (str(bare), "vendor/bad", {"v1": ("ref", "v1.0.0")}),
            "good": (str(bare), "vendor/good", {"v1": ("ref", "v1.0.0")}),
        },
        groups={"release": {"bad": "v1", "good": "v1"}},
        default_group="release",
        filters={("bad", "v1"): RefFilter(include=("MISSING.md",))},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 1
    # the failure detail prints in the end summary on stdout
    assert "filter entry 'MISSING.md'" in result.output
    assert "synced good" in result.output
    assert (project / "vendor" / "good" / "README.md").is_file()
    # the missing entry fails before the worktree lands
    assert not (project / "vendor" / "bad").exists()


def test_sync_group_switch_applies_and_restores_the_filter(
    runner: CliRunner, project: Path, filter_remote: dict[str, object]
) -> None:
    bare = filter_remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (
                str(bare),
                "vendor/shared",
                {"v1": ("ref", "v1.0.0"), "v2": ("ref", "v0.2.0")},
            )
        },
        groups={"release": {"shared": "v1"}, "dev": {"shared": "v2"}},
        default_group="release",
        filters={("shared", "v1"): RefFilter(include=("docs", "README.md"))},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    checkout = project / "vendor" / "shared"
    assert runner.invoke(main, ["module", "sync", "release"]).exit_code == 0
    assert head_sha(checkout) == filter_remote["first"]
    assert _applied_sparse_patterns(checkout) == ("/docs", "/README.md")
    assert not (checkout / "src").exists()
    # the unfiltered group restores the full checkout at the other sha
    result = runner.invoke(main, ["module", "sync", "dev"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(checkout) == filter_remote["second"]
    assert (checkout / "src" / "main.py").is_file()
    assert (checkout / "tests" / "test_filter.py").is_file()
    assert _applied_sparse_patterns(checkout) is None
    assert _git(["status", "--porcelain"], checkout) == ""


def test_check_verifies_the_active_selection_only(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (
                str(bare),
                "vendor/shared",
                {"v1": ("ref", "v1.0.0"), "v2": ("ref", "v0.2.0")},
            )
        },
        groups={"release": {"shared": "v1"}, "dev": {"shared": "v2"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    checkout = project / "vendor" / "shared"
    # bare sync uses default-group; the aligned selection then passes check
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0, "stderr missing"
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 0, result.stderr
    assert "group 'release'" in result.output
    assert "aligned" in result.output
    # an unused ref without a lock entry is not checked
    lock_text = (project / LOCK_FILE).read_text(encoding="utf-8")
    (project / LOCK_FILE).write_text(
        lock_text.split("[modules.shared.v2]")[0], encoding="utf-8"
    )
    assert runner.invoke(main, ["module", "check"]).exit_code == 0
    # a drifted checkout of the selected ref fails
    materialize_checkout(
        str(bare), str(remote["second"]), checkout, cache_path(project, checkout)
    )
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert "the selection expects" in result.stderr
    assert "module sync" in result.stderr
    # --sync repairs the selected ref without touching the lock
    lock_before = (project / LOCK_FILE).read_bytes()
    result = runner.invoke(main, ["module", "check", "--sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(checkout) == remote["first"]
    assert (project / LOCK_FILE).read_bytes() == lock_before


def test_use_records_the_active_group_without_syncing(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (
                str(bare),
                "vendor/shared",
                {"v1": ("ref", "v1.0.0"), "v2": ("ref", "v0.2.0")},
            )
        },
        groups={"release": {"shared": "v1"}, "dev": {"shared": "v2"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    checkout = project / "vendor" / "shared"
    assert runner.invoke(main, ["module", "sync", "release"]).exit_code == 0
    state_file = project / ".git" / "foxy-project" / "state.toml"
    # use records the group and leaves the checkout on the old group's sha
    result = runner.invoke(main, ["module", "use", "dev"])
    assert result.exit_code == 0, result.stderr
    assert "active group = 'dev'" in result.output
    assert 'group = "dev"' in state_file.read_text(encoding="utf-8")
    assert head_sha(checkout) == remote["first"]
    # a bare check now acts on the recorded group and fails on the drift
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert "the selection expects" in result.stderr
    # a bare sync materializes the recorded group
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(checkout) == remote["second"]
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 0, result.stderr
    assert "group 'dev'" in result.output
    # an unknown group fails with the valid-groups hint and records nothing
    result = runner.invoke(main, ["module", "use", "nope"])
    assert result.exit_code == 1
    assert "no group 'nope'" in result.stderr
    assert "valid groups: dev, release" in result.stderr
    assert 'group = "dev"' in state_file.read_text(encoding="utf-8")


def test_check_fails_when_the_selection_has_no_lock_entry(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert "has no entry for ref 'v1'" in result.stderr
    assert "module lock" in result.stderr


def test_list_marks_the_selected_ref_and_names_the_group(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (
                str(bare),
                "vendor/shared",
                {"v1": ("ref", "v1.0.0"), "pinned": ("sha", str(remote["second"]))},
            )
        },
        groups={"release": {"shared": "v1"}, "dev": {"shared": "pinned"}},
        default_group="release",
    )
    result = runner.invoke(main, ["module", "list"])
    assert result.exit_code == 0, result.stderr
    # one row per ref: the selected ref carries the '*', the pin and status show
    assert "*v1" in result.output
    assert "*pinned" not in result.output
    assert "ref v1.0.0" in result.output
    assert f"sha {remote['second']}" in result.output
    assert "unlocked" in result.output
    assert "selected group: release" in result.output
    # with the lock in place both refs read as locked; the recorded state wins
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "list"])
    assert "locked" in result.output
    assert runner.invoke(main, ["module", "sync", "dev"]).exit_code == 0
    result = runner.invoke(main, ["module", "list"])
    assert "*pinned" in result.output
    assert "*v1" not in result.output
    assert "selected group: dev" in result.output


def test_list_without_a_selection_still_lists(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
    )
    result = runner.invoke(main, ["module", "list"])
    assert result.exit_code == 0, result.stderr
    assert "*v1" not in result.output
    assert "no group selected" in result.output


def test_list_groups_prints_mappings_and_marks_the_selected_group(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (
                str(bare),
                "vendor/shared",
                {"v1": ("ref", "v1.0.0"), "pinned": ("sha", str(remote["second"]))},
            )
        },
        groups={"release": {"shared": "v1"}, "dev": {"shared": "pinned"}},
        default_group="release",
    )
    result = runner.invoke(main, ["module", "list", "--groups"])
    assert result.exit_code == 0, result.stderr
    assert "group 'release' (selected): shared = v1" in result.output
    assert "group 'dev': shared = pinned" in result.output
    # the recorded state moves the marker
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync", "dev"]).exit_code == 0
    result = runner.invoke(main, ["module", "list", "--groups"])
    assert "group 'dev' (selected): shared = pinned" in result.output
    assert "group 'release': shared = v1" in result.output


def test_group_help_exists(runner: CliRunner, project: Path) -> None:
    result = runner.invoke(main, ["module", "add", "group", "--help"])
    assert result.exit_code == 0, result.stderr
    assert "--module" in result.output
    result = runner.invoke(main, ["module", "edit", "group", "--help"])
    assert result.exit_code == 0, result.stderr
    assert "--module" in result.output


def test_modules_help_still_loads(runner: CliRunner, project: Path) -> None:
    result = runner.invoke(main, ["module", "--help"])
    assert result.exit_code == 0, result.stderr
    for command in ("add", "remove", "lock", "sync", "check", "list", "edit"):
        assert command in result.output


def test_sync_migrates_a_legacy_name_keyed_cache(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    # the old layout: the cache sits at cache/<name>.git with the worktree on it
    legacy = project / ".git" / "foxy-project" / "cache" / "shared.git"
    checkout = project / "vendor" / "shared"
    materialize_checkout(str(bare), str(remote["first"]), checkout, legacy)
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    cache = cache_path(project, checkout)
    assert cache.is_dir()
    assert not legacy.exists()
    assert head_sha(checkout) == remote["first"]
    # the worktree links were repaired onto the new cache
    assert workspace._is_worktree_of(checkout, cache) is True


def test_migration_deletes_the_legacy_cache_when_the_new_key_exists(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    cache_root = project / ".git" / "foxy-project" / "cache"
    legacy = cache_root / "shared.git"
    ensure_cache(str(bare), legacy)
    cache = cache_path(project, project / "vendor" / "shared")
    ensure_cache(str(bare), cache)
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    # the disposable legacy copy is gone; the path-keyed cache serves the sync
    assert not legacy.exists()
    assert cache.is_dir()
    assert head_sha(project / "vendor" / "shared") == remote["first"]


def test_migration_keeps_the_cache_when_the_key_is_already_the_legacy_key(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    # a module named like its checkout path: the legacy key and the path key
    # name the same directory, which migration must not delete
    bare = remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"mod": (str(bare), "mod", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"mod": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0, "stderr missing"
    cache = cache_path(project, project / "mod")
    assert cache == project / ".git" / "foxy-project" / "cache" / "mod.git"
    assert cache.is_dir()
    # the second sync runs the migration guard and keeps the cache
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    assert cache.is_dir()
    assert head_sha(project / "mod") == remote["first"]


def _init_repo(path: Path) -> None:
    """Init a git repository with a local identity."""
    path.mkdir(parents=True)
    _git(["init", "-q"], path)
    _git(["config", "user.name", "John Doe"], path)
    _git(["config", "user.email", "john.doe@email"], path)
    _git(["config", "commit.gpgsign", "false"], path)


def _add_submodule(repo: Path, url: Path, name: str, path: str, sha: str) -> None:
    """Declare one submodule by hand: a ``.gitmodules`` entry plus the gitlink.

    ``git submodule add`` is not used: git blocks local-path submodule
    clones by default, and these fixtures populate the submodule directories
    with plain clones instead. The url is posix style because backslashes
    are config escapes.
    """
    entry = f'[submodule "{name}"]\n\tpath = {path}\n\turl = {url.as_posix()}\n'
    gitmodules = repo / ".gitmodules"
    with gitmodules.open("a", encoding="utf-8") as stream:
        stream.write(entry)
    _git(["add", ".gitmodules"], repo)
    _git(["update-index", "--add", "--cacheinfo", f"160000,{sha},{path}"], repo)
    _git(["commit", "-qm", f"feat: add {name} submodule"], repo)


@pytest.fixture
def submodule_chain(tmp_path: Path) -> dict[str, object]:
    """
    Two nested repositories: ``outer`` vendors ``mid`` as the submodule
    ``mid_dir``, and ``mid`` vendors ``leaf`` as ``deep_dir``. The leaf has
    two commits, so a pointer move is observable.
    """
    leaf = tmp_path / "leaf"
    _init_repo(leaf)
    (leaf / "file.txt").write_text("leaf one", encoding="utf-8")
    _git(["add", "file.txt"], leaf)
    _git(["commit", "-qm", "feat: leaf one"], leaf)
    leaf_first = _git(["rev-parse", "HEAD"], leaf)
    (leaf / "file.txt").write_text("leaf two", encoding="utf-8")
    _git(["commit", "-qam", "fix: leaf two"], leaf)
    leaf_second = _git(["rev-parse", "HEAD"], leaf)

    mid = tmp_path / "mid"
    _init_repo(mid)
    (mid / "file.txt").write_text("mid", encoding="utf-8")
    _git(["add", "file.txt"], mid)
    _git(["commit", "-qm", "feat: mid"], mid)
    _add_submodule(mid, leaf, "deep_dir", "deep_dir", leaf_first)

    outer = tmp_path / "outer"
    _init_repo(outer)
    (outer / "file.txt").write_text("outer", encoding="utf-8")
    _git(["add", "file.txt"], outer)
    _git(["commit", "-qm", "feat: outer"], outer)
    mid_sha = _git(["rev-parse", "HEAD"], mid)
    _add_submodule(outer, mid, "mid_dir", "mid_dir", mid_sha)
    return {
        "outer": outer,
        "mid": mid,
        "leaf": leaf,
        "leaf_first": leaf_first,
        "leaf_second": leaf_second,
        "mid_sha": mid_sha,
    }


def _write_nested_config(
    repo: Path,
    alpha_url: str,
    beta_url: str,
    alpha_sha: str,
    beta_sha: str,
    *,
    with_group: bool = True,
) -> None:
    """Write the foxy-project.toml of a nested Foxy project: modules alpha and
    beta at vendor paths, each pinned by sha, selected by the release group."""
    lines: list[str] = []
    if with_group:
        lines.append('default-group = "release"')
        lines.append("")
    for name, url, sha in (
        ("alpha", alpha_url, alpha_sha),
        ("beta", beta_url, beta_sha),
    ):
        lines.append(f"[modules.{name}]")
        lines.append(f'url = "{url}"')
        lines.append(f'path = "vendor/{name}"')
        lines.append("")
        lines.append(f"[modules.{name}.refs]")
        lines.append(f'v1 = {{ sha = "{sha}" }}')
        lines.append("")
    lines.append("[groups]")
    lines.append('release = { alpha = "v1", beta = "v1" }')
    (repo / "foxy-project.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _build_foxy_module(
    tmp_path: Path, *, with_lock: bool = True, with_group: bool = True
) -> dict[str, object]:
    """
    A module repo that is itself a Foxy project, and the repos it vendors.

    ``alpha`` carries two commits. The nested project declares ``alpha`` and
    ``beta`` at vendor paths, pins them by sha in a committed lock, and
    selects them through the ``release`` default group. ``nested_sha`` is the
    first commit of the module repo, holding the configuration and the lock.
    Set ``with_lock`` or ``with_group`` to False to leave out a precondition.
    """
    alpha = tmp_path / "alpha"
    _init_repo(alpha)
    (alpha / "file.txt").write_text("alpha one", encoding="utf-8")
    _git(["add", "file.txt"], alpha)
    _git(["commit", "-qm", "feat: alpha one"], alpha)
    alpha_first = _git(["rev-parse", "HEAD"], alpha)
    (alpha / "file.txt").write_text("alpha two", encoding="utf-8")
    _git(["commit", "-qam", "fix: alpha two"], alpha)
    alpha_second = _git(["rev-parse", "HEAD"], alpha)

    beta = tmp_path / "beta"
    _init_repo(beta)
    (beta / "file.txt").write_text("beta", encoding="utf-8")
    _git(["add", "file.txt"], beta)
    _git(["commit", "-qm", "feat: beta"], beta)
    beta_sha = _git(["rev-parse", "HEAD"], beta)

    nested = tmp_path / "nested"
    _init_repo(nested)
    _write_nested_config(
        nested,
        alpha.as_posix(),
        beta.as_posix(),
        alpha_first,
        beta_sha,
        with_group=with_group,
    )
    if with_lock:
        write_lock(
            Lock(shas={("alpha", "v1"): alpha_first, ("beta", "v1"): beta_sha}),
            nested,
        )
        _git(["add", "foxy-project.toml", LOCK_FILE], nested)
    else:
        _git(["add", "foxy-project.toml"], nested)
    _git(["commit", "-qm", "feat: nested foxy project"], nested)
    return {
        "nested": nested,
        "alpha": alpha,
        "beta": beta,
        "alpha_first": alpha_first,
        "alpha_second": alpha_second,
        "beta_sha": beta_sha,
        "nested_sha": _git(["rev-parse", "HEAD"], nested),
    }


def test_sync_submodules_is_a_noop_without_gitmodules(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    _init_repo(plain)
    (plain / "file.txt").write_text("x", encoding="utf-8")
    _git(["add", "file.txt"], plain)
    _git(["commit", "-qm", "feat: first"], plain)
    sync_submodules(plain)  # returns None: no .gitmodules to process


def test_has_submodules_reads_gitmodules_and_the_filter(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "file.txt").write_text("x", encoding="utf-8")
    _git(["add", "file.txt"], repo)
    _git(["commit", "-qm", "feat: first"], repo)
    # no .gitmodules: no submodule work
    assert has_submodules(repo) is False
    # a .gitmodules entry: submodule work
    (repo / ".gitmodules").write_text(
        '[submodule "dep"]\n\tpath = dep\n\turl = ../dep.git\n', encoding="utf-8"
    )
    assert has_submodules(repo) is True
    # a filter that excludes the only path: no submodule work
    assert has_submodules(repo, RefFilter(exclude=("dep",))) is False
    # a filter that keeps the path: submodule work
    assert has_submodules(repo, RefFilter(exclude=("other",))) is True


def test_has_nested_project_detects_the_modules_section(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    # no modules section: no nested project
    assert has_nested_project(repo) is False
    # a modules section: nested project
    (repo / "foxy-project.toml").write_text(
        '[modules.alpha]\nurl = "../alpha.git"\npath = "vendor/alpha"\n'
        "[modules.alpha.refs]\n"
        'v1 = { sha = "0000000000000000000000000000000000000000" }\n',
        encoding="utf-8",
    )
    assert has_nested_project(repo) is True
    # an invalid configuration: True, so sync_nested runs and raises the real error
    (repo / "foxy-project.toml").write_text("[modules.alpha]\n", encoding="utf-8")
    assert has_nested_project(repo) is True


def test_sync_submodules_moves_a_nested_pointer_to_the_recorded_sha(
    submodule_chain: dict[str, object], tmp_path: Path
) -> None:
    outer = submodule_chain["outer"]
    mid = submodule_chain["mid"]
    leaf = submodule_chain["leaf"]
    assert isinstance(outer, Path)
    assert isinstance(mid, Path)
    assert isinstance(leaf, Path)
    checkout = tmp_path / "checkout"
    _git(["clone", "-q", str(outer), str(checkout)], tmp_path)
    mid_dir = checkout / "mid_dir"
    _git(["clone", "-q", str(mid), str(mid_dir)], tmp_path)
    deep_dir = mid_dir / "deep_dir"
    _git(["clone", "-q", str(leaf), str(deep_dir)], tmp_path)
    # the leaf clone sits at its tip; the recorded pointer is the first commit
    assert head_sha(deep_dir) == submodule_chain["leaf_second"]
    sync_submodules(checkout)
    # the recursive update detached the leaf on the recorded sha, offline
    assert head_sha(deep_dir) == submodule_chain["leaf_first"]
    assert head_sha(mid_dir) == submodule_chain["mid_sha"]
    assert not is_dirty(checkout)


def test_sync_submodules_refuses_a_dirty_submodule_naming_the_path(
    submodule_chain: dict[str, object], tmp_path: Path
) -> None:
    outer = submodule_chain["outer"]
    mid = submodule_chain["mid"]
    leaf = submodule_chain["leaf"]
    assert isinstance(outer, Path)
    assert isinstance(mid, Path)
    assert isinstance(leaf, Path)
    checkout = tmp_path / "checkout"
    _git(["clone", "-q", str(outer), str(checkout)], tmp_path)
    mid_dir = checkout / "mid_dir"
    _git(["clone", "-q", str(mid), str(mid_dir)], tmp_path)
    deep_dir = mid_dir / "deep_dir"
    _git(["clone", "-q", str(leaf), str(deep_dir)], tmp_path)
    (deep_dir / "local.txt").write_text("uncommitted", encoding="utf-8")
    with pytest.raises(WorkspaceError) as exc_info:
        sync_submodules(checkout)
    message = str(exc_info.value)
    # the refusal names the dirty submodule path and leaves the tree alone
    assert str(deep_dir) in message
    assert "uncommitted changes" in message
    assert head_sha(deep_dir) == submodule_chain["leaf_second"]


def test_sync_folds_a_submodule_failure_into_the_module_error(
    runner: CliRunner, project: Path, remote: dict[str, object]
) -> None:
    """A module whose submodule cannot be cloned fails at the submodule step.

    The error folds into the module entry, the remaining modules still sync,
    and sync exits 1. The fixture points the submodule at a url that does not
    exist: git blocks local-path submodule clones by default, and the update
    fails under any protocol setting.
    """
    bare = remote["bare"]
    assert isinstance(bare, Path)
    # the module repo carries a .gitmodules entry whose url does not exist
    module_repo = project / "modrepo"
    _init_repo(module_repo)
    (module_repo / "file.txt").write_text("module", encoding="utf-8")
    _git(["add", "file.txt"], module_repo)
    _git(["commit", "-qm", "feat: module"], module_repo)
    missing = (project / "missing.git").as_posix()
    (module_repo / ".gitmodules").write_text(
        f'[submodule "dep"]\n\tpath = dep\n\turl = {missing}\n', encoding="utf-8"
    )
    _git(["add", ".gitmodules"], module_repo)
    # the gitlink points at a sha of the unrelated remote fixture: gitlink
    # entries are not validated, and the clone fails on the missing url
    _git(
        ["update-index", "--add", "--cacheinfo", f"160000,{remote['first']},dep"],
        module_repo,
    )
    _git(["commit", "-qm", "feat: add dep"], module_repo)
    module_sha = _git(["rev-parse", "HEAD"], module_repo)
    _write_modules_config(
        project,
        {
            "broken": (str(module_repo), "vendor/broken", {"v1": ("sha", module_sha)}),
            "healthy": (str(bare), "vendor/healthy", {"v1": ("ref", "v1.0.0")}),
        },
        groups={"release": {"broken": "v1", "healthy": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 1
    # the failure detail prints in the end summary on stdout
    assert "broken" in result.output
    assert "submodule" in result.output
    # the remaining modules still sync
    assert "synced healthy" in result.output
    assert head_sha(project / "vendor" / "healthy") == remote["first"]


def test_sync_materializes_a_nested_foxy_project(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    world = _build_foxy_module(tmp_path / "fixtures")
    nested = world["nested"]
    assert isinstance(nested, Path)
    _write_modules_config(
        project,
        {
            "nested": (
                str(nested),
                "vendor/nested",
                {"v1": ("sha", str(world["nested_sha"]))},
            )
        },
        groups={"release": {"nested": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    assert "synced nested" in result.output
    checkout = project / "vendor" / "nested"
    assert head_sha(checkout) == world["nested_sha"]
    alpha_checkout = checkout / "vendor" / "alpha"
    beta_checkout = checkout / "vendor" / "beta"
    assert head_sha(alpha_checkout) == world["alpha_first"]
    assert head_sha(beta_checkout) == world["beta_sha"]
    # the nested checkouts cache under their own path keys
    cache_root = project / ".git" / "foxy-project" / "cache"
    assert (cache_root / "vendor" / "nested.git").is_dir()
    assert (cache_root / "vendor" / "nested" / "vendor" / "alpha.git").is_dir()
    assert (cache_root / "vendor" / "nested" / "vendor" / "beta.git").is_dir()
    # the .gitignore entry stays top-level: the nested paths sit inside the
    # ignored directory, and writing them would dirty the module checkout
    assert (project / ".gitignore").read_text(encoding="utf-8") == "vendor/nested/\n"
    # a second sync is a no-op: the nested content does not read as dirty
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(alpha_checkout) == world["alpha_first"]
    assert head_sha(beta_checkout) == world["beta_sha"]
    # and check passes on the whole nested tree
    assert runner.invoke(main, ["module", "check"]).exit_code == 0


def test_sync_moves_the_nested_checkouts_with_a_group_switch(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    world = _build_foxy_module(tmp_path / "fixtures")
    nested = world["nested"]
    alpha = world["alpha"]
    assert isinstance(nested, Path)
    assert isinstance(alpha, Path)
    # a second nested commit whose lock pins alpha at its second commit
    write_lock(
        Lock(
            shas={
                ("alpha", "v1"): str(world["alpha_second"]),
                ("beta", "v1"): str(world["beta_sha"]),
            }
        ),
        nested,
    )
    _git(["commit", "-qam", "fix: relock alpha"], nested)
    nested_second = _git(["rev-parse", "HEAD"], nested)
    _write_modules_config(
        project,
        {
            "nested": (
                str(nested),
                "vendor/nested",
                {
                    "v1": ("sha", str(world["nested_sha"])),
                    "v2": ("sha", nested_second),
                },
            )
        },
        groups={"release": {"nested": "v1"}, "dev": {"nested": "v2"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0
    checkout = project / "vendor" / "nested"
    alpha_checkout = checkout / "vendor" / "alpha"
    assert head_sha(checkout) == world["nested_sha"]
    assert head_sha(alpha_checkout) == world["alpha_first"]
    # the parent group switch moves the nested checkout and its tree
    result = runner.invoke(main, ["module", "sync", "dev"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(checkout) == nested_second
    assert head_sha(alpha_checkout) == world["alpha_second"]
    assert head_sha(checkout / "vendor" / "beta") == world["beta_sha"]
    # switching back moves them again
    assert runner.invoke(main, ["module", "sync", "release"]).exit_code == 0
    assert head_sha(checkout) == world["nested_sha"]
    assert head_sha(alpha_checkout) == world["alpha_first"]


def test_sync_fails_on_a_missing_nested_lock_with_the_fix_hint(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    world = _build_foxy_module(tmp_path / "fixtures", with_lock=False)
    nested = world["nested"]
    assert isinstance(nested, Path)
    _write_modules_config(
        project,
        {
            "nested": (
                str(nested),
                "vendor/nested",
                {"v1": ("sha", str(world["nested_sha"]))},
            )
        },
        groups={"release": {"nested": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 1
    # the error names the nested checkout and the fix, on stdout; the long
    # path wraps, so assert the stable parts
    assert "nested" in result.output
    assert "module lock" in result.output
    assert "commit" in result.output
    # check reports the same precondition failure
    assert runner.invoke(main, ["module", "check"]).exit_code == 1


def test_sync_fails_on_a_missing_nested_default_group_with_the_fix_hint(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    world = _build_foxy_module(tmp_path / "fixtures", with_group=False)
    nested = world["nested"]
    assert isinstance(nested, Path)
    _write_modules_config(
        project,
        {
            "nested": (
                str(nested),
                "vendor/nested",
                {"v1": ("sha", str(world["nested_sha"]))},
            )
        },
        groups={"release": {"nested": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 1
    # the error names the nested checkout and the fix, on stdout; the long
    # path wraps, so assert the stable parts
    assert "nested" in result.output
    assert "default-group" in result.output


def test_check_verifies_nested_drift_and_repairs_it(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    world = _build_foxy_module(tmp_path / "fixtures")
    nested = world["nested"]
    alpha = world["alpha"]
    assert isinstance(nested, Path)
    assert isinstance(alpha, Path)
    _write_modules_config(
        project,
        {
            "nested": (
                str(nested),
                "vendor/nested",
                {"v1": ("sha", str(world["nested_sha"]))},
            )
        },
        groups={"release": {"nested": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0
    checkout = project / "vendor" / "nested"
    alpha_checkout = checkout / "vendor" / "alpha"
    beta_checkout = checkout / "vendor" / "beta"
    assert runner.invoke(main, ["module", "check"]).exit_code == 0
    # drift: a nested checkout moves off the sha its nested lock pins
    materialize_checkout(
        str(alpha),
        str(world["alpha_second"]),
        alpha_checkout,
        cache_path(project, alpha_checkout),
    )
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert str(alpha_checkout) in result.stderr
    assert "module sync" in result.stderr
    # --sync repairs it through the same recursion
    result = runner.invoke(main, ["module", "check", "--sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(alpha_checkout) == world["alpha_first"]
    # a missing nested checkout fails too, and --sync recreates it
    shutil.rmtree(beta_checkout)
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert "missing" in result.stderr
    assert str(beta_checkout) in result.stderr
    result = runner.invoke(main, ["module", "check", "--sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(beta_checkout) == world["beta_sha"]


def test_check_verifies_submodule_gitlinks(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    """A module checkout carrying a submodule: check fails when the submodule
    sits off the gitlink recorded in the checkout's commit, without the
    top-level dirty warning, and check --sync moves it back onto the gitlink.

    The submodule directory is a plain clone: git blocks local-path submodule
    clones by default, so the fixture cannot rely on ``submodule update
    --init`` to clone it, and the materialize step runs without the CLI sync
    for the same reason.
    """
    leaf = tmp_path / "fixtures" / "leaf"
    _init_repo(leaf)
    (leaf / "file.txt").write_text("leaf one", encoding="utf-8")
    _git(["add", "file.txt"], leaf)
    _git(["commit", "-qm", "feat: leaf one"], leaf)
    leaf_first = _git(["rev-parse", "HEAD"], leaf)
    (leaf / "file.txt").write_text("leaf two", encoding="utf-8")
    _git(["commit", "-qam", "fix: leaf two"], leaf)
    leaf_second = _git(["rev-parse", "HEAD"], leaf)

    module_repo = tmp_path / "fixtures" / "modrepo"
    _init_repo(module_repo)
    (module_repo / "file.txt").write_text("module", encoding="utf-8")
    _git(["add", "file.txt"], module_repo)
    _git(["commit", "-qm", "feat: module"], module_repo)
    _add_submodule(module_repo, leaf, "dep", "dep", leaf_first)
    module_sha = _git(["rev-parse", "HEAD"], module_repo)

    _write_modules_config(
        project,
        {"mod": (str(module_repo), "vendor/mod", {"v1": ("sha", module_sha)})},
        groups={"release": {"mod": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    checkout = project / "vendor" / "mod"
    materialize_checkout(
        str(module_repo), module_sha, checkout, cache_path(project, checkout)
    )
    dep = checkout / "dep"
    _git(["clone", "-q", str(leaf), str(dep)], project)
    _git(["checkout", "-q", "--detach", leaf_first], dep)
    # aligned: check passes
    assert runner.invoke(main, ["module", "check"]).exit_code == 0
    # drift: the submodule moves off the recorded gitlink
    _git(["checkout", "-q", "--detach", leaf_second], dep)
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert str(dep) in result.stderr
    assert "module sync" in result.stderr
    # the off-gitlink submodule does not trigger the dirty warning
    assert "uncommitted changes" not in result.stderr
    # --sync moves it back onto the gitlink
    result = runner.invoke(main, ["module", "check", "--sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(dep) == leaf_first
    # an uninitialized submodule is a failure too
    workspace.remove_tree(dep)
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert "not initialized" in result.stderr


def test_sync_skips_nested_content_for_a_ref_with_nested_false(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    world = _build_foxy_module(tmp_path / "fixtures")
    nested = world["nested"]
    assert isinstance(nested, Path)
    nested_sha = str(world["nested_sha"])
    (project / "pyproject.toml").write_text(
        "[tool.foxy-project]\n"
        'default-group = "release"\n'
        "\n"
        "[tool.foxy-project.modules.nested]\n"
        f'url = "{str(nested).replace(chr(92), "/")}"\n'
        'path = "vendor/nested"\n'
        "\n"
        "[tool.foxy-project.modules.nested.refs]\n"
        f'v1 = {{ sha = "{nested_sha}", nested = false }}\n'
        "\n"
        "[tool.foxy-project.groups]\n"
        'release = { nested = "v1" }\n',
        encoding="utf-8",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    checkout = project / "vendor" / "nested"
    assert head_sha(checkout) == world["nested_sha"]
    # the nested flag disables both recursions: no nested checkouts
    assert not (checkout / "vendor" / "alpha").exists()
    assert not (checkout / "vendor" / "beta").exists()
    # check skips the nested content of the ref too
    assert runner.invoke(main, ["module", "check"]).exit_code == 0


def test_sync_nested_without_a_modules_section_is_a_noop(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    _init_repo(checkout)
    (checkout / "file.txt").write_text("x", encoding="utf-8")
    _git(["add", "file.txt"], checkout)
    _git(["commit", "-qm", "feat: first"], checkout)
    # no config file at all
    sync_nested(tmp_path, checkout)
    # a config file without a modules section
    (checkout / "foxy-project.toml").write_text("[other]\nkey = 1\n", encoding="utf-8")
    sync_nested(tmp_path, checkout)
    # and verify reports nothing
    assert verify_nested(checkout) == []


def test_sync_nested_rejects_an_escaping_module_path(tmp_path: Path) -> None:
    nested = tmp_path / "nested"
    _init_repo(nested)
    sha = "a" * 40
    (nested / "foxy-project.toml").write_text(
        'default-group = "release"\n'
        "\n"
        "[modules.out]\n"
        f'url = "{(tmp_path / "out").as_posix()}"\n'
        'path = "../out"\n'
        "\n"
        "[modules.out.refs]\n"
        f'v1 = {{ sha = "{sha}" }}\n'
        "\n"
        "[groups]\n"
        'release = { out = "v1" }\n',
        encoding="utf-8",
    )
    write_lock(Lock(shas={("out", "v1"): sha}), nested)
    _git(["add", "foxy-project.toml", LOCK_FILE], nested)
    _git(["commit", "-qm", "feat: nested project"], nested)
    with pytest.raises(ModuleConfigError) as exc_info:
        sync_nested(tmp_path, nested)
    message = str(exc_info.value)
    assert "module 'out'" in message
    assert "escapes the nested checkout root" in message
    # verify reports the same configuration error
    problems = verify_nested(nested)
    assert len(problems) == 1
    assert "escapes the nested checkout root" in problems[0]


def test_nested_cycle_guards_name_the_cycle(tmp_path: Path) -> None:
    nested = tmp_path / "nested"
    nested.mkdir()
    resolved = nested.resolve()
    with pytest.raises(WorkspaceError) as exc_info:
        sync_nested(tmp_path, nested, chain=(resolved,))
    message = str(exc_info.value)
    assert "cycle" in message
    assert str(resolved) in message
    problems = verify_nested(nested, chain=(resolved,))
    assert len(problems) == 1
    assert "cycle" in problems[0]
    assert str(resolved) in problems[0]


def test_remove_delete_checkout_removes_the_nested_caches(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    world = _build_foxy_module(tmp_path / "fixtures")
    nested = world["nested"]
    assert isinstance(nested, Path)
    _write_modules_config(
        project,
        {
            "nested": (
                str(nested),
                "vendor/nested",
                {"v1": ("sha", str(world["nested_sha"]))},
            )
        },
        groups={"release": {"nested": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0
    checkout = project / "vendor" / "nested"
    cache_root = project / ".git" / "foxy-project" / "cache"
    assert (cache_root / "vendor" / "nested.git").is_dir()
    assert (cache_root / "vendor" / "nested" / "vendor" / "alpha.git").is_dir()
    # git reports the nested checkouts as untracked, so the checkout reads
    # as dirty and the removal refuses without --force, naming the untracked
    # content as the reason
    result = runner.invoke(main, ["module", "remove", "nested", "--delete-checkout"])
    assert result.exit_code == 1
    assert "dirty" in result.stderr
    assert "untracked content" in result.stderr
    assert "--force" in result.stderr
    result = runner.invoke(
        main, ["module", "remove", "nested", "--delete-checkout", "--force"]
    )
    assert result.exit_code == 0, result.stderr
    assert not checkout.exists()
    assert not (cache_root / "vendor" / "nested.git").exists()
    # every cache entry under the module path prefix is gone
    assert not (cache_root / "vendor" / "nested").exists()
    assert (
        "deleted nested caches under .git/foxy-project/cache/vendor/nested"
        in result.output
    )


# Phase 3: the ref filter selects nested content. Local-path submodule
# clones are unsupported per the git default, so the submodule fixtures
# hand-declare gitlinks and the tests populate the submodule directories
# with plain clones, the pattern the nested module tests follow.


def test_path_matches_filter_uses_segment_boundaries() -> None:
    include = RefFilter(include=("docs", "README.md"))
    assert workspace._path_matches_filter(include, "docs")
    assert workspace._path_matches_filter(include, "docs/ext/deep.md")
    assert not workspace._path_matches_filter(include, "docsx")
    assert workspace._path_matches_filter(include, "README.md")
    assert not workspace._path_matches_filter(include, "src/main.py")
    exclude = RefFilter(exclude=("src",))
    assert workspace._path_matches_filter(exclude, "src")
    assert workspace._path_matches_filter(exclude, "src/main.py")
    assert not workspace._path_matches_filter(exclude, "srcx")
    # without a filter every path matches
    assert workspace._path_matches_filter(None, "anything")


def test_nested_selected_mirrors_the_sparse_worktree() -> None:
    # an include filter keeps the paths it matches
    include = RefFilter(include=("docs",))
    assert workspace._nested_selected(include, "docs")
    assert workspace._nested_selected(include, "docs/ext/deep.md")
    assert not workspace._nested_selected(include, "docsx")
    assert not workspace._nested_selected(include, "src/main.py")
    # an exclude filter keeps every path it does not match
    exclude = RefFilter(exclude=("src",))
    assert workspace._nested_selected(exclude, "src") is False
    assert workspace._nested_selected(exclude, "src/main.py") is False
    assert workspace._nested_selected(exclude, "docs/guide.md")
    # without a filter every path is kept
    assert workspace._nested_selected(None, "anything")


@pytest.fixture
def filter_submodule_remote(tmp_path: Path) -> dict[str, object]:
    """
    A module repo with docs/, src/, a root README, and one submodule under
    docs/ and one under src/, plus the two leaf repos it vendors.

    Each leaf carries two commits, so a pointer move is observable. The
    submodule urls are local paths: git blocks local-path submodule clones
    by default, so the tests never let git clone them.
    """
    docs_sub = tmp_path / "docs_sub"
    _init_repo(docs_sub)
    (docs_sub / "file.txt").write_text("docs sub one", encoding="utf-8")
    _git(["add", "file.txt"], docs_sub)
    _git(["commit", "-qm", "feat: docs sub one"], docs_sub)
    docs_first = _git(["rev-parse", "HEAD"], docs_sub)
    (docs_sub / "file.txt").write_text("docs sub two", encoding="utf-8")
    _git(["commit", "-qam", "fix: docs sub two"], docs_sub)
    docs_second = _git(["rev-parse", "HEAD"], docs_sub)

    src_sub = tmp_path / "src_sub"
    _init_repo(src_sub)
    (src_sub / "file.txt").write_text("src sub one", encoding="utf-8")
    _git(["add", "file.txt"], src_sub)
    _git(["commit", "-qm", "feat: src sub one"], src_sub)
    src_first = _git(["rev-parse", "HEAD"], src_sub)
    (src_sub / "file.txt").write_text("src sub two", encoding="utf-8")
    _git(["commit", "-qam", "fix: src sub two"], src_sub)
    src_second = _git(["rev-parse", "HEAD"], src_sub)

    modrepo = tmp_path / "filter_sub_modrepo"
    _init_repo(modrepo)
    for path in ("docs/guide.md", "src/main.py"):
        target = modrepo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path, encoding="utf-8")
    (modrepo / "README.md").write_text("readme", encoding="utf-8")
    _git(["add", "-A"], modrepo)
    _git(["commit", "-qm", "feat: first"], modrepo)
    _add_submodule(modrepo, docs_sub, "docs_sub", "docs/sub", docs_first)
    _add_submodule(modrepo, src_sub, "src_sub", "src/sub", src_first)
    return {
        "modrepo": modrepo,
        "docs_sub": docs_sub,
        "src_sub": src_sub,
        "docs_first": docs_first,
        "docs_second": docs_second,
        "src_first": src_first,
        "src_second": src_second,
        "sha": _git(["rev-parse", "HEAD"], modrepo),
    }


def _clone_with_submodules(
    tmp_path: Path, filter_submodule_remote: dict[str, object]
) -> tuple[Path, Path, Path]:
    """Clone the module repo and populate both submodule directories."""
    modrepo = filter_submodule_remote["modrepo"]
    docs_sub = filter_submodule_remote["docs_sub"]
    src_sub = filter_submodule_remote["src_sub"]
    assert isinstance(modrepo, Path)
    assert isinstance(docs_sub, Path)
    assert isinstance(src_sub, Path)
    checkout = tmp_path / "checkout"
    _git(["clone", "-q", str(modrepo), str(checkout)], tmp_path)
    docs_dir = checkout / "docs" / "sub"
    src_dir = checkout / "src" / "sub"
    _git(["clone", "-q", str(docs_sub), str(docs_dir)], tmp_path)
    _git(["clone", "-q", str(src_sub), str(src_dir)], tmp_path)
    return checkout, docs_dir, src_dir


def test_sync_submodules_filter_updates_only_matching_submodule_paths(
    tmp_path: Path, filter_submodule_remote: dict[str, object]
) -> None:
    docs_second = filter_submodule_remote["docs_second"]
    src_second = filter_submodule_remote["src_second"]
    docs_first = filter_submodule_remote["docs_first"]
    checkout, docs_dir, src_dir = _clone_with_submodules(
        tmp_path, filter_submodule_remote
    )
    # both submodules sit off their recorded gitlinks
    _git(["checkout", "-q", "--detach", str(docs_second)], docs_dir)
    _git(["checkout", "-q", "--detach", str(src_second)], src_dir)
    sync_submodules(checkout, RefFilter(include=("docs",)))
    # only the matching submodule moves back onto its gitlink
    assert head_sha(docs_dir) == docs_first
    assert head_sha(src_dir) == src_second


def test_sync_submodules_exclude_filter_updates_the_non_matching_submodules(
    tmp_path: Path, filter_submodule_remote: dict[str, object]
) -> None:
    docs_first = filter_submodule_remote["docs_first"]
    docs_second = filter_submodule_remote["docs_second"]
    src_second = filter_submodule_remote["src_second"]
    checkout, docs_dir, src_dir = _clone_with_submodules(
        tmp_path, filter_submodule_remote
    )
    # both submodules sit off their recorded gitlinks
    _git(["checkout", "-q", "--detach", str(docs_second)], docs_dir)
    _git(["checkout", "-q", "--detach", str(src_second)], src_dir)
    sync_submodules(checkout, RefFilter(exclude=("src",)))
    # the excluded submodule stays put, the kept one moves back
    assert head_sha(docs_dir) == docs_first
    assert head_sha(src_dir) == src_second


def test_sync_submodules_filter_scopes_the_dirty_refusal(
    tmp_path: Path, filter_submodule_remote: dict[str, object]
) -> None:
    checkout, docs_dir, src_dir = _clone_with_submodules(
        tmp_path, filter_submodule_remote
    )
    # a dirty non-selected submodule does not refuse
    (src_dir / "local.txt").write_text("uncommitted", encoding="utf-8")
    sync_submodules(checkout, RefFilter(include=("docs",)))
    assert (src_dir / "local.txt").is_file()
    # a dirty selected submodule refuses, naming the path
    (docs_dir / "local.txt").write_text("uncommitted", encoding="utf-8")
    with pytest.raises(WorkspaceError) as exc_info:
        sync_submodules(checkout, RefFilter(include=("docs",)))
    message = str(exc_info.value)
    assert str(docs_dir) in message
    assert "uncommitted changes" in message


def test_sync_submodules_filter_with_no_match_leaves_every_submodule_alone(
    tmp_path: Path, filter_submodule_remote: dict[str, object]
) -> None:
    docs_second = filter_submodule_remote["docs_second"]
    src_second = filter_submodule_remote["src_second"]
    checkout, docs_dir, src_dir = _clone_with_submodules(
        tmp_path, filter_submodule_remote
    )
    _git(["checkout", "-q", "--detach", str(docs_second)], docs_dir)
    _git(["checkout", "-q", "--detach", str(src_second)], src_dir)
    sync_submodules(checkout, RefFilter(include=("README.md",)))
    # no submodule path is kept: both drifted submodules stay put
    assert head_sha(docs_dir) == docs_second
    assert head_sha(src_dir) == src_second


def test_verify_submodules_filter_ignores_non_matching_submodules(
    tmp_path: Path, filter_submodule_remote: dict[str, object]
) -> None:
    modrepo = filter_submodule_remote["modrepo"]
    assert isinstance(modrepo, Path)
    checkout = tmp_path / "checkout"
    _git(["clone", "-q", str(modrepo), str(checkout)], tmp_path)
    # both submodules are uninitialized: the full verification reports both
    assert len(verify_submodules(checkout)) == 2
    # an include filter keeps only the docs path: the kept submodule is a
    # problem, the excluded one is not
    problems = verify_submodules(checkout, RefFilter(include=("docs",)))
    assert len(problems) == 1
    assert str(checkout / "docs" / "sub") in problems[0]
    # an exclude filter on src keeps the docs submodule and ignores src
    problems = verify_submodules(checkout, RefFilter(exclude=("src",)))
    assert len(problems) == 1
    assert str(checkout / "docs" / "sub") in problems[0]
    # a filter keeping no submodule path reports nothing
    assert verify_submodules(checkout, RefFilter(include=("README.md",))) == []


def test_check_filter_scopes_submodule_verification(
    runner: CliRunner, project: Path, filter_submodule_remote: dict[str, object]
) -> None:
    """A filtered module checkout carrying two submodules: check verifies
    the matching submodule only.

    The filter keeps ``.gitmodules`` so the checkout declares its
    submodules on disk; a configuration the filter excludes reads as absent.
    The submodule directory is a plain clone: git blocks local-path
    submodule clones by default, so the test materializes the checkout
    without the CLI sync and populates the submodule by hand.
    """
    modrepo = filter_submodule_remote["modrepo"]
    docs_sub = filter_submodule_remote["docs_sub"]
    docs_first = filter_submodule_remote["docs_first"]
    docs_second = filter_submodule_remote["docs_second"]
    assert isinstance(modrepo, Path)
    assert isinstance(docs_sub, Path)
    sha = str(filter_submodule_remote["sha"])
    _write_modules_config(
        project,
        {"mod": (str(modrepo), "vendor/mod", {"v1": ("sha", sha)})},
        groups={"release": {"mod": "v1"}},
        default_group="release",
        filters={("mod", "v1"): RefFilter(include=("docs", ".gitmodules"))},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    checkout = project / "vendor" / "mod"
    materialize_checkout(
        str(modrepo),
        sha,
        checkout,
        cache_path(project, checkout),
        RefFilter(include=("docs", ".gitmodules")),
    )
    docs_dir = checkout / "docs" / "sub"
    _git(["clone", "-q", str(docs_sub), str(docs_dir)], project)
    _git(["checkout", "-q", "--detach", str(docs_first)], docs_dir)
    # the non-matching src submodule stays uninitialized: check passes
    assert runner.invoke(main, ["module", "check"]).exit_code == 0
    # a matching submodule off its gitlink fails check, and --sync repairs it
    _git(["checkout", "-q", "--detach", str(docs_second)], docs_dir)
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert str(docs_dir) in result.stderr
    result = runner.invoke(main, ["module", "check", "--sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(docs_dir) == docs_first
    # a matching uninitialized submodule is a failure too
    workspace.remove_tree(docs_dir)
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert "not initialized" in result.stderr


def test_sync_include_filter_selects_only_matching_submodule_paths(
    runner: CliRunner, project: Path, filter_submodule_remote: dict[str, object]
) -> None:
    """A filtered sync updates only the submodule paths the worktree keeps.

    The docs/ submodule is populated by hand before the sync: git blocks
    local-path submodule clones by default, so the test materializes the
    checkout first. If sync passed no paths, git would try to clone the
    src/ submodule and the sync would fail.
    """
    modrepo = filter_submodule_remote["modrepo"]
    docs_sub = filter_submodule_remote["docs_sub"]
    docs_first = filter_submodule_remote["docs_first"]
    assert isinstance(modrepo, Path)
    assert isinstance(docs_sub, Path)
    sha = str(filter_submodule_remote["sha"])
    _write_modules_config(
        project,
        {"mod": (str(modrepo), "vendor/mod", {"v1": ("sha", sha)})},
        groups={"release": {"mod": "v1"}},
        default_group="release",
        filters={("mod", "v1"): RefFilter(include=("docs", ".gitmodules"))},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    checkout = project / "vendor" / "mod"
    materialize_checkout(
        str(modrepo),
        sha,
        checkout,
        cache_path(project, checkout),
        RefFilter(include=("docs", ".gitmodules")),
    )
    docs_dir = checkout / "docs" / "sub"
    _git(["clone", "-q", str(docs_sub), str(docs_dir)], project)
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    # the kept submodule moved onto its gitlink, the src one stayed absent
    assert head_sha(docs_dir) == docs_first
    assert not (checkout / "src" / "sub" / ".git").exists()
    assert runner.invoke(main, ["module", "check"]).exit_code == 0


def _build_filtered_nested_world(tmp_path: Path) -> dict[str, object]:
    """
    A module repo that is itself a Foxy project: it declares a nested
    module at docs/dep and one at src/dep, pins both by sha in a committed
    lock, and selects them through the release default group. The repo also
    carries docs/ and src/ content for the parent filter to act on.
    """
    docs_dep = tmp_path / "docs_dep"
    _init_repo(docs_dep)
    (docs_dep / "file.txt").write_text("docs dep", encoding="utf-8")
    _git(["add", "file.txt"], docs_dep)
    _git(["commit", "-qm", "feat: docs dep"], docs_dep)
    docs_first = _git(["rev-parse", "HEAD"], docs_dep)

    src_dep = tmp_path / "src_dep"
    _init_repo(src_dep)
    (src_dep / "file.txt").write_text("src dep", encoding="utf-8")
    _git(["add", "file.txt"], src_dep)
    _git(["commit", "-qm", "feat: src dep"], src_dep)
    src_sha = _git(["rev-parse", "HEAD"], src_dep)

    nested = tmp_path / "filtered_nested"
    _init_repo(nested)
    (nested / "docs").mkdir()
    (nested / "docs" / "readme.md").write_text("docs", encoding="utf-8")
    (nested / "src").mkdir()
    (nested / "src" / "main.py").write_text("src", encoding="utf-8")
    (nested / "foxy-project.toml").write_text(
        'default-group = "release"'
        "\n"
        "\n"
        "[modules.docs_mod]\n"
        f'url = "{docs_dep.as_posix()}"\n'
        'path = "docs/dep"\n'
        "\n"
        "[modules.docs_mod.refs]\n"
        f'v1 = {{ sha = "{docs_first}" }}\n'
        "\n"
        "[modules.src_mod]\n"
        f'url = "{src_dep.as_posix()}"\n'
        'path = "src/dep"\n'
        "\n"
        "[modules.src_mod.refs]\n"
        f'v1 = {{ sha = "{src_sha}" }}\n'
        "\n"
        "[groups]\n"
        'release = { docs_mod = "v1", src_mod = "v1" }\n',
        encoding="utf-8",
    )
    write_lock(
        Lock(shas={("docs_mod", "v1"): docs_first, ("src_mod", "v1"): src_sha}),
        nested,
    )
    _git(["add", "-A"], nested)
    _git(["commit", "-qm", "feat: nested foxy project"], nested)
    return {
        "nested": nested,
        "docs_first": docs_first,
        "src_sha": src_sha,
        "nested_sha": _git(["rev-parse", "HEAD"], nested),
    }


def test_sync_include_filter_selects_only_matching_nested_modules(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    """An include filter selects the nested modules of a nested Foxy
    project: only the docs/dep module materializes, and check passes.

    The nested project's root configuration must sit inside the filter: a
    configuration the filter excludes reads as absent, and nested detection
    is a no-op.
    """
    world = _build_filtered_nested_world(tmp_path / "fixtures")
    nested = world["nested"]
    assert isinstance(nested, Path)
    _write_modules_config(
        project,
        {
            "nested": (
                str(nested),
                "vendor/nested",
                {"v1": ("sha", str(world["nested_sha"]))},
            )
        },
        groups={"release": {"nested": "v1"}},
        default_group="release",
        filters={
            ("nested", "v1"): RefFilter(
                include=("docs", "foxy-project.toml", "foxy-project.lock")
            )
        },
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    checkout = project / "vendor" / "nested"
    assert head_sha(checkout) == world["nested_sha"]
    docs_checkout = checkout / "docs" / "dep"
    assert head_sha(docs_checkout) == world["docs_first"]
    assert not (checkout / "src" / "dep").exists()
    assert not (checkout / "src").exists()
    # check verifies the matching nested module only
    assert runner.invoke(main, ["module", "check"]).exit_code == 0


def test_sync_exclude_filter_leaves_the_excluded_nested_module_absent(
    runner: CliRunner, project: Path, tmp_path: Path
) -> None:
    world = _build_filtered_nested_world(tmp_path / "fixtures")
    nested = world["nested"]
    assert isinstance(nested, Path)
    _write_modules_config(
        project,
        {
            "nested": (
                str(nested),
                "vendor/nested",
                {"v1": ("sha", str(world["nested_sha"]))},
            )
        },
        groups={"release": {"nested": "v1"}},
        default_group="release",
        filters={("nested", "v1"): RefFilter(exclude=("src",))},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    result = runner.invoke(main, ["module", "sync"])
    assert result.exit_code == 0, result.stderr
    checkout = project / "vendor" / "nested"
    assert head_sha(checkout / "docs" / "dep") == world["docs_first"]
    assert not (checkout / "src").exists()
    assert not (checkout / "src" / "dep").exists()
    assert runner.invoke(main, ["module", "check"]).exit_code == 0


# Phase 4: check reports filter drift, check --sync repairs it, and
# list --filters shows every configured filter.


def test_check_fails_on_sparse_drift_and_sync_reapplies_the_filter(
    runner: CliRunner, project: Path, filter_remote: dict[str, object]
) -> None:
    bare = filter_remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
        filters={("shared", "v1"): RefFilter(include=("docs", "README.md"))},
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0
    checkout = project / "vendor" / "shared"
    assert runner.invoke(main, ["module", "check"]).exit_code == 0
    # drift: the sparse state is disabled by hand, HEAD stays on the locked sha
    _git(["sparse-checkout", "disable"], checkout)
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert str(checkout) in result.stderr
    assert "module sync" in result.stderr
    # --sync re-applies the filter without moving HEAD
    result = runner.invoke(main, ["module", "check", "--sync"])
    assert result.exit_code == 0, result.stderr
    assert head_sha(checkout) == filter_remote["first"]
    assert _applied_sparse_patterns(checkout) == ("/docs", "/README.md")
    # drift to other patterns fails too, and --sync repairs it
    _git(["sparse-checkout", "set", "/src"], checkout)
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert str(checkout) in result.stderr
    result = runner.invoke(main, ["module", "check", "--sync"])
    assert result.exit_code == 0, result.stderr
    assert _applied_sparse_patterns(checkout) == ("/docs", "/README.md")
    assert (checkout / "docs" / "guide.md").is_file()
    assert not (checkout / "src").exists()


def test_check_fails_on_an_unfiltered_ref_with_a_sparse_worktree(
    runner: CliRunner, project: Path, filter_remote: dict[str, object]
) -> None:
    bare = filter_remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    assert runner.invoke(main, ["module", "lock"]).exit_code == 0
    assert runner.invoke(main, ["module", "sync"]).exit_code == 0
    checkout = project / "vendor" / "shared"
    assert _applied_sparse_patterns(checkout) is None
    assert runner.invoke(main, ["module", "check"]).exit_code == 0
    # drift: the worktree goes sparse by hand on a ref without a filter
    _git(["sparse-checkout", "init", "--no-cone"], checkout)
    _git(["sparse-checkout", "set", "/docs"], checkout)
    result = runner.invoke(main, ["module", "check"])
    assert result.exit_code == 1
    assert str(checkout) in result.stderr
    assert "module sync" in result.stderr
    # --sync disables the sparse state again
    result = runner.invoke(main, ["module", "check", "--sync"])
    assert result.exit_code == 0, result.stderr
    assert _applied_sparse_patterns(checkout) is None
    assert (checkout / "src" / "main.py").is_file()


def test_list_filters_prints_one_line_per_filtered_ref(
    runner: CliRunner, project: Path, filter_remote: dict[str, object]
) -> None:
    bare = filter_remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {
            "shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")}),
            "other": (str(bare), "vendor/other", {"v1": ("ref", "v0.2.0")}),
        },
        groups={"release": {"shared": "v1", "other": "v1"}},
        default_group="release",
        filters={
            ("shared", "v1"): RefFilter(include=("docs", "README.md")),
            ("other", "v1"): RefFilter(exclude=("src",)),
        },
    )
    result = runner.invoke(main, ["module", "list", "--filters"])
    assert result.exit_code == 0, result.stderr
    lines = result.output.splitlines()
    # the table stays unchanged and the filter lines come after it
    assert lines[0].startswith("name")
    assert "shared.v1: include docs, README.md" in lines
    assert "other.v1: exclude src" in lines
    # modules are sorted by name: the other module prints first
    assert lines.index("other.v1: exclude src") < lines.index(
        "shared.v1: include docs, README.md"
    )
    assert "selected group: release" in result.output


def test_list_filters_without_a_filter_says_so(
    runner: CliRunner, project: Path, filter_remote: dict[str, object]
) -> None:
    bare = filter_remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
    )
    result = runner.invoke(main, ["module", "list", "--filters"])
    assert result.exit_code == 0, result.stderr
    assert "no filters configured" in result.output
    assert result.output.splitlines()[-1] == "no filters configured"


def test_list_filters_composes_with_groups(
    runner: CliRunner, project: Path, filter_remote: dict[str, object]
) -> None:
    bare = filter_remote["bare"]
    assert isinstance(bare, Path)
    _write_modules_config(
        project,
        {"shared": (str(bare), "vendor/shared", {"v1": ("ref", "v1.0.0")})},
        groups={"release": {"shared": "v1"}},
        default_group="release",
        filters={("shared", "v1"): RefFilter(include=("docs",))},
    )
    result = runner.invoke(main, ["module", "list", "--groups", "--filters"])
    assert result.exit_code == 0, result.stderr
    # the group mapping prints instead of the table, then the filter line
    assert result.output.splitlines() == [
        "group 'release' (selected): shared = v1",
        "shared.v1: include docs",
    ]
