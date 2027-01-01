# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Git workspace operations for module checkouts.

Each module materializes from a bare cache under ``.git/foxy-project/``
keyed by the checkout path: ``ensure_cache`` creates and repairs the
cache, ``ensure_sha`` guarantees a locked commit is present, fetching
only on a miss, and ``materialize_checkout`` drives the checkout at the
configured path. ``migrate_cache`` moves a cache stored under the old
name-keyed layout to the path key, ``sync_submodules`` initializes and
updates the git submodules a checkout carries, and ``sync_nested``
materializes the Foxy project a checkout declares inside itself.
``verify_submodules`` and ``verify_nested`` check that nested state
against the nested lock and the gitlinks recorded in the commit, and
``verify_filter`` checks that the applied sparse patterns match the ref
filter. A ref filter scopes which nested content those functions handle:
only the submodule paths and nested modules the worktree keeps land and
are verified.
"""

from __future__ import annotations

import codecs
import io
import logging
import os
import re
import shutil
import stat
import subprocess
import threading


logger = logging.getLogger(__name__)

from pathlib import Path
from typing import TYPE_CHECKING
from typing import cast

from foxy_project.modules.config import ModuleConfigError
from foxy_project.modules.config import ModulesConfig
from foxy_project.modules.config import RefFilter
from foxy_project.modules.config import read_modules
from foxy_project.modules.lock import LOCK_FILE
from foxy_project.modules.lock import Lock
from foxy_project.modules.lock import read_lock
from foxy_project.modules.progress import GitFrameParser


if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Iterator
    from collections.abc import Sequence


_REMOTE_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+://")
_SCP_SYNTAX_RE = re.compile(r"^[^/@:]+@[^/]+:")

# A bare clone configures no fetch refspec, so a plain ``git fetch origin``
# would retrieve only the remote HEAD. The branch and tag refspecs retrieve
# every sha reachable from a branch or tag, and leave PR-only refs out.
_FETCH_REFSPECS = ("+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*")


class WorkspaceError(RuntimeError):
    """Raised when a module checkout git operation fails."""


def _git_env() -> dict[str, str]:
    """
    The environment of every git call.

    ``LC_ALL=C`` keeps progress and error messages English, so the frame
    parser matches and the errors the sync display shows are English.
    ``GIT_TERMINAL_PROMPT=0`` fails fast on a url that needs credentials
    instead of hanging on a hidden prompt.
    """
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _run(args: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        env=_git_env(),
    )


def _run_streaming(
    args: Sequence[str],
    cwd: Path,
    on_frame: Callable[[str, str], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    """
    Run git, forwarding its progress frames to ``on_frame`` as they arrive.

    ``on_frame`` receives one ``(step, detail)`` pair per parsed frame;
    None keeps ``_run``'s silent behavior. The result is shaped like
    ``_run``'s, so ``_check`` keeps working unchanged. Stdout drains on a
    worker thread while the caller reads stderr in chunks, so neither pipe
    fills and blocks git while the other is still being written.
    """
    process = subprocess.Popen(
        ["git", *args],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_git_env(),
    )
    stdout_pipe = cast("io.BufferedReader", process.stdout)
    stderr_pipe = cast("io.BufferedReader", process.stderr)
    stdout_chunks: list[str] = []

    def drain_stdout() -> None:
        data = stdout_pipe.read()
        if data:
            stdout_chunks.append(data.decode("utf-8", errors="replace"))

    thread = threading.Thread(target=drain_stdout, daemon=True)
    thread.start()
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    stderr_chunks: list[str] = []
    parser = GitFrameParser() if on_frame is not None else None

    def emit(text: str) -> None:
        stderr_chunks.append(text)
        if on_frame is None or parser is None:
            return
        for step, detail in parser.feed(text):
            on_frame(step, detail)

    while chunk := stderr_pipe.read1(4096):
        emit(decoder.decode(chunk))
    tail = decoder.decode(b"", final=True)
    if tail:
        emit(tail)
    if on_frame is not None and parser is not None:
        for step, detail in parser.flush():
            on_frame(step, detail)
    thread.join()
    returncode = process.wait()
    stdout_pipe.close()
    stderr_pipe.close()
    return subprocess.CompletedProcess(
        list(args), returncode, "".join(stdout_chunks), "".join(stderr_chunks)
    )


def _check(result: subprocess.CompletedProcess[str], message: str) -> None:
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise WorkspaceError(f"{message}: {detail}" if detail else message)


def _relative(project_root: Path, path: Path) -> str:
    """Path of ``path`` relative to ``project_root``, posix style, when possible."""
    try:
        relative = path.resolve().relative_to(project_root.resolve())
    except ValueError:
        return path.as_posix()
    if relative == Path("."):
        raise WorkspaceError(f"{path} is the project root itself")
    return relative.as_posix()


def _flatten_key(full_posix: str) -> str:
    """A single-segment cache key from an absolute posix path: the drive
    colon and the separators become dashes."""
    return full_posix.lstrip("/").replace(":", "-").replace("/", "-")


def cache_path(project_root: Path, path: Path) -> Path:
    """
    The bare cache directory of the checkout at ``path``, inside the parent ``.git``.

    The cache is keyed by the checkout path relative to the project root,
    posix style: ``cache/modules/shared.git``. A module path that does not
    sit under the project root keys on a flattened full path. The cache is
    created on first sync, never committed, and untouched by the parent
    repository's ``git gc`` and ``git clean``.
    """
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(project_root.resolve())
    except ValueError:
        key = _flatten_key(resolved.as_posix())
    else:
        if relative == Path("."):
            raise WorkspaceError(f"{path} is the project root itself")
        key = relative.as_posix()
    return project_root / ".git" / "foxy-project" / "cache" / f"{key}.git"


def _clear_readonly(
    func: Callable[[str], object], path: str, err: BaseException
) -> None:
    """shutil.rmtree onexc handler: clear the read-only bit and retry.

    Git marks loose objects read-only on Windows, which makes plain removal
    fail with an access error.
    """
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_tree(path: Path) -> None:
    """Delete the directory tree at ``path``, clearing Windows read-only bits."""
    try:
        shutil.rmtree(path, onexc=_clear_readonly)
    except OSError as error:
        raise WorkspaceError(f"could not delete {path}: {error}") from error


def migrate_cache(
    project_root: Path, name: str, cache_dir: Path, checkout: Path
) -> None:
    """
    Move a legacy name-keyed cache to the path-keyed ``cache_dir``.

    The old layout stored the cache at ``cache/<name>.git``. When the new
    path key is absent, the legacy directory moves to it and the worktree
    links are repaired with ``git worktree repair``. When the new key
    already exists, the legacy directory is deleted: caches are disposable.
    A legacy key identical to the path key is left alone.
    """
    legacy = project_root / ".git" / "foxy-project" / "cache" / f"{name}.git"
    if not legacy.exists() or legacy == cache_dir:
        return
    if cache_dir.exists():
        remove_tree(legacy)
        return
    cache_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        legacy.rename(cache_dir)
    except OSError as error:
        raise WorkspaceError(
            f"could not move {legacy} to {cache_dir}: {error}"
        ) from error
    if checkout.exists() and (checkout / ".git").is_file():
        result = _run(["worktree", "repair", str(checkout)], cwd=cache_dir)
        _check(result, f"could not repair the worktree of {checkout}")


def _is_remote_url(url: str) -> bool:
    """
    True when ``url`` is a remote git url: a ``scheme://`` url whose scheme
    is at least two characters, or the scp syntax ``user@host:path``.

    The two-character minimum keeps Windows drive paths local:
    ``C://Users/x`` and ``c://Users/x`` are local. UNC paths, relative
    paths, and absolute POSIX paths are local. A Windows path containing
    ``@`` such as ``C:/Users/bilou@work/repo.git`` stays local, because the
    scp pattern forbids ``/`` before the ``@``.
    """
    return bool(_REMOTE_SCHEME_RE.match(url) or _SCP_SYNTAX_RE.match(url))


def ensure_cache(
    url: str,
    cache_dir: Path,
    on_frame: Callable[[str, str], None] | None = None,
) -> None:
    """
    Create or repair the bare cache of ``url`` at ``cache_dir``.

    An absent path is cloned with ``git clone --bare --no-checkout``, adding
    ``--filter=blob:none`` for remote urls only; plain local paths get no
    filter. An existing path that is not a bare git repository is refused
    with an error naming the path and the delete fix. A cache whose
    ``origin`` url differs from ``url`` is re-pointed with
    ``git remote set-url origin``. ``on_frame`` receives the clone progress
    frames as ``(step, detail)`` pairs; without one the clone stays silent.
    """
    cache_dir = Path(cache_dir)
    if not cache_dir.exists():
        cache_dir.parent.mkdir(parents=True, exist_ok=True)
        args = ["clone", "--bare", "--no-checkout"]
        if on_frame is not None:
            args.append("--progress")
        if _is_remote_url(url):
            args.append("--filter=blob:none")
        args += [url, str(cache_dir)]
        result = _run_streaming(args, cwd=cache_dir.parent, on_frame=on_frame)
        _check(result, f"could not clone {url} into {cache_dir}")
        return
    valid = _run(["rev-parse", "--is-bare-repository"], cwd=cache_dir)
    if valid.returncode != 0 or valid.stdout.strip() != "true":
        raise WorkspaceError(
            f"{cache_dir} is not a valid bare git repository;"
            " delete it and re-run foxy-project module sync"
        )
    remote = _run(["remote", "get-url", "origin"], cwd=cache_dir)
    if remote.returncode != 0:
        raise WorkspaceError(
            f"{cache_dir} has no origin remote;"
            " delete it and re-run foxy-project module sync"
        )
    if remote.stdout.strip() != url:
        result = _run(["remote", "set-url", "origin", url], cwd=cache_dir)
        _check(
            result,
            f"could not re-point the origin of {cache_dir} to {url}",
        )


def _sha_present(cache_dir: Path, sha: str) -> bool:
    """True when the cache holds the commit ``sha``; ``cat-file -e`` answers."""
    result = _run(["cat-file", "-e", f"{sha}^{{commit}}"], cwd=cache_dir)
    return result.returncode == 0


def ensure_sha(
    cache_dir: Path,
    url: str,
    sha: str,
    on_frame: Callable[[str, str], None] | None = None,
) -> None:
    """
    Ensure the cache at ``cache_dir`` holds the commit ``sha``, fetching only
    on a miss.

    ``git cat-file -e <sha>^{commit}`` runs first: a sha already present
    needs no fetch, which is what makes group switching offline. On a miss,
    ``git fetch --prune origin`` with the branch and tag refspecs retrieves
    every sha reachable from a branch or tag, then the sha is re-verified.
    A sha still absent is refused with "commit <sha> is unreachable from
    <url>". ``on_frame`` receives the fetch progress frames as ``(step,
    detail)`` pairs; without one the fetch stays silent.
    """
    if _sha_present(cache_dir, sha):
        return
    args = ["fetch"]
    if on_frame is not None:
        args.append("--progress")
    args += ["--prune", "origin", *_FETCH_REFSPECS]
    result = _run_streaming(args, cwd=cache_dir, on_frame=on_frame)
    _check(result, f"could not fetch from {url}")
    if not _sha_present(cache_dir, sha):
        raise WorkspaceError(f"commit {sha} is unreachable from {url}")


def resolve_ref(url: str, ref: str) -> str:
    """
    Resolve a git ref to the commit sha it points at.

    Lists the remote refs and prefers the peeled ``refs/tags/<ref>^{}`` value,
    so annotated tags resolve to their commit rather than the tag object.
    """
    result = _run(["ls-remote", url], cwd=Path.cwd())
    _check(result, f"could not list refs of {url}")
    peeled: str | None = None
    tag: str | None = None
    head: str | None = None
    for line in result.stdout.splitlines():
        sha, _, name = line.partition("\t")
        if name == f"refs/tags/{ref}^{{}}":
            peeled = sha
        elif name == f"refs/tags/{ref}":
            tag = sha
        elif name == f"refs/heads/{ref}":
            head = sha
    sha = peeled or tag or head
    if sha is None:
        raise WorkspaceError(f"ref {ref!r} not found in {url}")
    return sha


def head_sha(path: Path) -> str:
    """The sha of HEAD in the checkout at ``path``."""
    result = _run(["rev-parse", "HEAD"], cwd=path)
    _check(result, f"no HEAD commit in {path}")
    return result.stdout.strip()


def is_dirty(path: Path) -> bool:
    """True when the checkout at ``path`` has uncommitted changes."""
    result = _run(["status", "--porcelain"], cwd=path)
    _check(result, f"{path} is not a readable git checkout")
    return bool(result.stdout.strip())


def has_tracked_changes(path: Path) -> bool:
    """
    True when the checkout at ``path`` has uncommitted changes in its tracked
    files.

    Submodule state and untracked content are ignored. A submodule off its
    recorded gitlink is a specific failure the submodule checks report, and
    untracked directories hold nested content such as the module checkouts
    ``sync_nested`` materializes inside the tree. ``remove --delete-checkout``
    keeps using ``is_dirty``, which protects uncommitted work, submodule work
    included.
    """
    result = _run(
        ["status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all"],
        cwd=path,
    )
    _check(result, f"{path} is not a readable git checkout")
    return bool(result.stdout.strip())


def _gitmodules_paths(checkout: Path) -> list[str]:
    """The submodule paths declared in the checkout's ``.gitmodules``,
    empty when the file is absent or declares none."""
    result = _run(
        ["config", "--file", ".gitmodules", "--get-regexp", r"submodule\..*\.path"],
        cwd=checkout,
    )
    if result.returncode != 0:
        return []
    paths = []
    for line in result.stdout.splitlines():
        _, _, value = line.partition(" ")
        value = value.strip()
        if value:
            paths.append(value)
    return paths


def _submodule_dirs(checkout: Path, seen: set[Path] | None = None) -> Iterator[Path]:
    """Every initialized submodule directory inside ``checkout``, recursively.

    ``seen`` guards against a pathological cycle in the ``.gitmodules``
    chain: git reports submodule cycles itself.
    """
    seen = seen if seen is not None else set()
    for path in _gitmodules_paths(checkout):
        sub = checkout / path
        resolved = sub.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if (sub / ".git").exists():
            yield sub
            yield from _submodule_dirs(sub, seen)


def _submodule_dirty(sub: Path) -> bool:
    """True when the submodule at ``sub`` has uncommitted changes.

    Nested pointer divergence is not a dirty change: a submodule whose HEAD
    differs from the recorded pointer is committed-only divergence, which
    git's update resolves. ``--ignore-submodules=all`` skips the gitlink
    state and reports the submodule's own files only.
    """
    result = _run(["status", "--porcelain", "--ignore-submodules=all"], cwd=sub)
    _check(result, f"{sub} is not a readable git checkout")
    return bool(result.stdout.strip())


def _path_matches_filter(ref_filter: RefFilter | None, path: str) -> bool:
    """True when the relative posix path ``path`` matches the entries of
    ``ref_filter``.

    A path matches when it equals an entry or sits under an entry with a
    path-segment boundary: ``docs`` matches ``docs/ext`` but not ``docsx``.
    Both directions share the matching, and without a filter every path
    matches.
    """
    if ref_filter is None:
        return True
    entries = (
        ref_filter.include if ref_filter.include is not None else ref_filter.exclude
    )
    if entries is None:
        return True
    return any(path == entry or path.startswith(f"{entry}/") for entry in entries)


def _nested_selected(ref_filter: RefFilter | None, path: str) -> bool:
    """True when the worktree at the checkout keeps ``path``, so its nested
    content syncs and check verifies it.

    The worktree keeps the entries an include filter matches and every path
    an exclude filter does not match; without a filter it keeps everything.
    The entry matching rule itself lives in ``_path_matches_filter``.
    """
    if ref_filter is None:
        return True
    if ref_filter.include is not None:
        return _path_matches_filter(ref_filter, path)
    return not _path_matches_filter(ref_filter, path)


def _checkout_relative(checkout: Path, path: Path) -> str:
    """``path`` relative to the checkout root at ``checkout``, posix style.

    Callers run ``_reject_escaping_paths`` first, so the path always
    resolves inside the checkout.
    """
    return path.resolve().relative_to(checkout.resolve()).as_posix()


def sync_submodules(
    checkout: Path,
    ref_filter: RefFilter | None = None,
    on_frame: Callable[[str, str], None] | None = None,
) -> None:
    """
    Initialize and update the git submodules of a module checkout.

    A checkout without a ``.gitmodules`` file is a no-op. When any submodule
    has uncommitted changes, sync refuses, mirroring the module dirty rule,
    and the error names the path; committed-only divergence inside a
    submodule is left to git, which detaches it onto the recorded pointer.
    Otherwise it runs ``git submodule update --init --recursive``.

    ``ref_filter`` selects which submodules sync handles, mirroring the
    sparse worktree: an include filter keeps the submodule paths it matches,
    an exclude filter keeps every other path. Sync initializes only the kept
    paths with ``git submodule update --init --recursive -- <paths>``, a
    no-op when no path is kept, and the dirty refusal covers the kept
    submodules only. Excluded submodule paths stay uninitialized. Without a
    filter every submodule is handled, as before. ``on_frame`` receives the
    update progress frames as ``(step, detail)`` pairs; without one the
    update stays silent.
    """
    checkout = Path(checkout)
    if not (checkout / ".gitmodules").is_file():
        return
    selected = [
        path
        for path in _gitmodules_paths(checkout)
        if _nested_selected(ref_filter, path)
    ]
    if ref_filter is not None and not selected:
        return
    for sub in _submodule_dirs(checkout):
        if not _nested_selected(ref_filter, _checkout_relative(checkout, sub)):
            continue
        if _submodule_dirty(sub):
            raise WorkspaceError(
                f"refusing to update the submodules of {checkout}: the"
                f" submodule {sub} has uncommitted changes; commit or stash"
                " the changes first"
            )
    args = ["submodule", "update", "--init", "--recursive"]
    if on_frame is not None:
        args.append("--progress")
    if ref_filter is not None:
        args += ["--", *selected]
    result = _run_streaming(args, cwd=checkout, on_frame=on_frame)
    _check(result, f"could not update the submodules of {checkout}")


def has_submodules(checkout: Path, ref_filter: RefFilter | None = None) -> bool:
    """True when the checkout carries at least one submodule the filter keeps.

    Mirrors the selection ``sync_submodules`` runs: a checkout without a
    ``.gitmodules`` file, or one whose submodule paths the filter all
    exclude, carries no submodule work. The sync loop uses this to avoid
    announcing a submodule step that would be a no-op.
    """
    checkout = Path(checkout)
    if not (checkout / ".gitmodules").is_file():
        return False
    return any(
        _nested_selected(ref_filter, path) for path in _gitmodules_paths(checkout)
    )


def _nested_selection(checkout: Path) -> tuple[ModulesConfig, str, Lock] | None:
    """
    The nested Foxy project at ``checkout``: its configuration, the selected
    group name, and its lock. None when the checkout declares no modules
    section.

    The nested configuration must commit ``foxy-project.lock`` and set a
    ``default-group``: the parent never resolves refs on the fly. Raises
    WorkspaceError when a precondition fails, naming the checkout root and
    the fix, and ModuleConfigError when the nested configuration is invalid.
    """
    config = read_modules(checkout)
    if not config.modules:
        return None
    lock_path = checkout / LOCK_FILE
    if not lock_path.is_file():
        raise WorkspaceError(
            f"the nested Foxy project {checkout} declares modules but"
            f" {lock_path} is missing; run foxy-project module lock inside the"
            f" checkout and commit {LOCK_FILE}"
        )
    committed = _run(["cat-file", "-e", f"HEAD:{LOCK_FILE}"], cwd=checkout)
    if committed.returncode != 0:
        raise WorkspaceError(
            f"the nested Foxy project {checkout} declares modules but"
            f" {LOCK_FILE} is not committed; run foxy-project module lock"
            f" inside the checkout and commit {LOCK_FILE}"
        )
    if config.default_group is None:
        raise WorkspaceError(
            f"the nested Foxy project {checkout} declares modules but sets no"
            " 'default-group'; set one inside the checkout, for example with"
            " foxy-project module edit group GROUP --default"
        )
    return config, config.default_group, read_lock(checkout)


def _reject_escaping_paths(checkout: Path, config: ModulesConfig) -> None:
    """
    Refuse a nested module whose checkout path leaves the nested root.

    Module paths resolve against the nested project root; an absolute path
    or a ``..`` segment that climbs out escapes it. Raises ModuleConfigError
    naming the module and the path.
    """
    root = checkout.resolve()
    for module in config.modules.values():
        if not module.path.resolve().is_relative_to(root):
            raise ModuleConfigError(
                f"{checkout}: module {module.name!r} path {module.path}"
                " escapes the nested checkout root"
            )


def has_nested_project(checkout: Path) -> bool:
    """True when the checkout declares a Foxy project with at least one module.

    An invalid nested configuration returns True so ``sync_nested`` runs and
    reports the real error instead of being skipped as a no-op. The sync loop
    uses this to avoid announcing a nested step that would be a no-op.
    """
    try:
        return bool(read_modules(checkout).modules)
    except ModuleConfigError:
        return True


def sync_nested(
    project_root: Path,
    checkout: Path,
    chain: tuple[Path, ...] = (),
    ref_filter: RefFilter | None = None,
) -> None:
    """
    Materialize the Foxy project declared inside the checkout at ``checkout``.

    The nested configuration selects one ref per module through its
    ``default-group``, and the checkout's committed lock supplies the locked
    shas; refs are never re-resolved. Each nested module materializes through
    the same cache-first worktree mechanism, keyed under ``project_root``, and
    a nested module whose ref carries nested syncs its own submodules and
    nested Foxy project in turn. ``ref_filter`` selects which nested modules
    materialize, mirroring the sparse worktree: only the modules whose
    checkout path the worktree keeps land, and the others stay absent.
    ``chain`` tracks the resolved nested checkout roots entered so far; a
    repeated root raises a cycle error naming the cycle. A checkout without
    a modules section is a no-op.

    Raises WorkspaceError on a git or precondition failure and
    ModuleConfigError on an invalid nested configuration.
    """
    resolved = checkout.resolve()
    if resolved in chain:
        cycle = " -> ".join(str(path) for path in (*chain, resolved))
        raise WorkspaceError(f"the nested Foxy projects form a cycle: {cycle}")
    selection = _nested_selection(checkout)
    if selection is None:
        return
    config, group, lock = selection
    _reject_escaping_paths(checkout, config)
    for module in config.modules.values():
        ref_name = config.groups[group][module.name]
        if not _nested_selected(ref_filter, _checkout_relative(checkout, module.path)):
            continue
        sha = lock.shas.get((module.name, ref_name))
        if sha is None:
            raise WorkspaceError(
                f"{checkout}: the nested {LOCK_FILE} has no entry for ref"
                f" {ref_name!r} of module {module.name!r}; run foxy-project"
                " module lock inside the checkout"
            )
        nested_filter = module.refs[ref_name].filter
        materialize_checkout(
            module.url,
            sha,
            module.path,
            cache_path(project_root, module.path),
            nested_filter,
        )
        if module.refs[ref_name].nested:
            sync_submodules(module.path, nested_filter)
            sync_nested(project_root, module.path, (*chain, resolved), nested_filter)


def verify_submodules(checkout: Path, ref_filter: RefFilter | None = None) -> list[str]:
    """
    The problems of the git submodules of a checkout against its commit.

    Every submodule path declared in the checkout's ``.gitmodules`` must be
    initialized: its directory holds a ``.git`` entry, and its HEAD equals the
    gitlink sha recorded in the checkout's commit. An uninitialized submodule
    or one off that gitlink is a problem. A checkout that does not exist or
    carries no ``.gitmodules`` has no problems.

    ``ref_filter`` scopes the verification the same way sync selects: only
    the submodule paths the worktree keeps are checked, and an uninitialized
    excluded submodule is not a problem.
    """
    if not checkout.exists():
        return []
    problems: list[str] = []
    for path in _gitmodules_paths(checkout):
        if not _nested_selected(ref_filter, path):
            continue
        sub = checkout / path
        if not (sub / ".git").exists():
            problems.append(
                f"the submodule {sub} is not initialized; run foxy-project module sync"
            )
            continue
        tree = _run(["ls-tree", "HEAD", "--", path], cwd=checkout)
        _check(tree, f"could not read the commit tree of {checkout}")
        parts = tree.stdout.split()
        if len(parts) < 3:
            problems.append(
                f"the submodule {sub} has no gitlink in the commit of {checkout}"
            )
            continue
        recorded = parts[2]
        try:
            head = head_sha(sub)
        except WorkspaceError as error:
            problems.append(f"the submodule {sub}: {error}")
            continue
        if head != recorded:
            problems.append(
                f"the submodule {sub} is at {head}, the checkout commit records"
                f" {recorded}; run foxy-project module sync"
            )
    return problems


def verify_nested(
    checkout: Path,
    chain: tuple[Path, ...] = (),
    ref_filter: RefFilter | None = None,
) -> list[str]:
    """
    The problems of the Foxy project declared inside the checkout at
    ``checkout``.

    Each module checkout of the nested default group must exist and its HEAD
    must equal the locked sha of the ref the group selects for it. The
    submodules of every nested checkout are verified too, and a nested
    checkout whose ref carries nested is verified in turn. ``ref_filter``
    selects which nested modules are verified, mirroring the sparse
    worktree: only the modules whose checkout path the worktree keeps must
    exist and align, and an excluded nested module is not a problem. Each
    kept nested module is verified with its own ref filter. ``chain`` tracks
    the resolved nested checkout roots entered so far; a repeated root is a
    cycle problem naming the cycle. A checkout without a modules section has
    no problems.
    """
    resolved = checkout.resolve()
    if resolved in chain:
        cycle = " -> ".join(str(path) for path in (*chain, resolved))
        return [f"the nested Foxy projects form a cycle: {cycle}"]
    try:
        selection = _nested_selection(checkout)
    except (ModuleConfigError, WorkspaceError) as error:
        return [str(error)]
    if selection is None:
        return []
    config, group, lock = selection
    try:
        _reject_escaping_paths(checkout, config)
    except ModuleConfigError as error:
        return [str(error)]
    problems: list[str] = []
    for module in config.modules.values():
        ref_name = config.groups[group][module.name]
        if not _nested_selected(ref_filter, _checkout_relative(checkout, module.path)):
            continue
        locked_sha = lock.shas.get((module.name, ref_name))
        if locked_sha is None:
            problems.append(
                f"the nested {LOCK_FILE} has no entry for ref {ref_name!r} of"
                f" module {module.name!r}; run foxy-project module lock inside"
                f" {checkout}"
            )
            continue
        if not module.path.exists():
            problems.append(
                f"the nested module checkout {module.path} is missing; run"
                " foxy-project module sync"
            )
            continue
        try:
            head = head_sha(module.path)
        except WorkspaceError as error:
            problems.append(f"the nested module {module.name}: {error}")
            continue
        if head != locked_sha:
            problems.append(
                f"the nested module checkout {module.path} is at {head}, the"
                f" nested lock expects {locked_sha} for ref {ref_name!r}; run"
                " foxy-project module sync"
            )
        if module.refs[ref_name].nested:
            own_filter = module.refs[ref_name].filter
            problems.extend(verify_submodules(module.path, own_filter))
            problems.extend(verify_nested(module.path, (*chain, resolved), own_filter))
    return problems


def _gitdir_target(path: Path) -> Path | None:
    """
    The gitdir ``path``'s ``.git`` file points at, None when unusable.

    Git writes ``gitdir: <target>`` into a worktree's ``.git`` file; a
    relative target resolves against ``path``.
    """
    git_file = path / ".git"
    if not git_file.is_file():
        return None
    try:
        text = git_file.read_text(encoding="utf-8")
    except OSError:
        return None
    prefix = "gitdir:"
    if not text.startswith(prefix):
        return None
    target = text[len(prefix) :].strip()
    if not target:
        return None
    gitdir = Path(target)
    return gitdir if gitdir.is_absolute() else path / gitdir


def _is_worktree_of(path: Path, cache_dir: Path) -> bool:
    """
    True when ``path`` is a worktree registered under ``cache_dir``.

    The ``.git`` file must point at a gitdir inside the cache's
    ``worktrees`` directory, and that gitdir must exist.
    """
    gitdir = _gitdir_target(path)
    if gitdir is None or not gitdir.is_dir():
        return False
    return gitdir.resolve().is_relative_to((cache_dir / "worktrees").resolve())


def _checkout_worktree(path: Path, sha: str) -> None:
    """Detach the valid worktree at ``path`` on ``sha``.

    Only tracked changes refuse: untracked directories hold nested checkouts
    and survive the detach, and submodule state has its own checks.
    """
    if has_tracked_changes(path):
        raise WorkspaceError(
            f"refusing to move the dirty checkout {path}; "
            "commit or stash the changes first"
        )
    if head_sha(path) != sha:
        result = _run(["checkout", "--detach", sha], cwd=path)
        _check(result, f"could not detach {path} at {sha}")


def _readd_worktree(
    path: Path,
    sha: str,
    cache_dir: Path,
    on_frame: Callable[[str, str], None] | None = None,
) -> None:
    """
    Prune stale registrations, then add a detached worktree at ``path``.

    Prune clears a registration whose directory was deleted by hand, so the
    re-add works. A directory git refuses to overwrite — contents under a
    broken ``.git`` file — is not deleted: the error names the path and the
    delete fix. ``on_frame`` receives the ``Updating files`` progress frames
    as ``(step, detail)`` pairs; ``git worktree add`` takes no
    ``--progress`` flag and emits the frames by itself.
    """
    prune = _run(["worktree", "prune"], cwd=cache_dir)
    _check(prune, f"could not prune the worktrees of {cache_dir}")
    result = _run_streaming(
        ["worktree", "add", "--detach", str(path), sha],
        cwd=cache_dir,
        on_frame=on_frame,
    )
    if result.returncode != 0 and path.exists():
        raise WorkspaceError(f"delete {path} and re-run foxy-project module sync")
    _check(result, f"could not add the worktree {path} at {sha}")


def _switch_worktree(
    path: Path,
    sha: str,
    cache_dir: Path,
    on_frame: Callable[[str, str], None] | None = None,
) -> None:
    """
    Bring the checkout at ``path`` to ``sha`` through the cache's worktrees.

    A missing path is added as a detached worktree, pruning any stale
    registration first. A valid worktree of this cache is checked out only
    when HEAD differs. A ``.git`` directory — the legacy 2.7.0 full clone —
    is refused without auto-deletion, and so is a non-empty directory with
    no ``.git`` file; a broken ``.git`` file is pruned and re-added, which
    git refuses over existing contents with the delete-and-rerun error.
    """
    if path.is_file():
        raise WorkspaceError(f"{path} exists but is not a git repository")
    if path.exists():
        git_entry = path / ".git"
        if git_entry.is_dir():
            # a .git directory is a standalone repository, not a worktree:
            # the legacy full clone
            raise WorkspaceError(f"delete {path} and re-run foxy-project module sync")
        if git_entry.exists():
            if _is_worktree_of(path, cache_dir):
                _checkout_worktree(path, sha)
                return
        elif any(path.iterdir()):
            raise WorkspaceError(f"{path} exists but is not a git repository")
    _readd_worktree(path, sha, cache_dir, on_frame)


def _sparse_patterns(ref_filter: RefFilter | None) -> tuple[str, ...]:
    """The no-cone sparse patterns of one ref filter, empty without one.

    An include filter anchors every entry with a leading slash. An exclude
    filter starts from ``/*``, which covers every root entry, then negates
    each kept entry.
    """
    if ref_filter is None:
        return ()
    if ref_filter.include is not None:
        return tuple(f"/{entry}" for entry in ref_filter.include)
    if ref_filter.exclude is not None:
        return ("/*", *(f"!/{entry}" for entry in ref_filter.exclude))
    return ()


def _is_sparse_worktree(path: Path) -> bool:
    """True when the checkout at ``path`` carries sparse patterns.

    ``git sparse-checkout list`` exits 128 with "this worktree is not
    sparse" on a full checkout. Any other failure is a workspace error.
    """
    result = _run(["sparse-checkout", "list"], cwd=path)
    if result.returncode == 0:
        return True
    detail = result.stderr.strip() or result.stdout.strip()
    if result.returncode == 128 and "not sparse" in detail:
        return False
    raise WorkspaceError(
        f"could not read the sparse state of {path}: {detail}"
        if detail
        else f"could not read the sparse state of {path}"
    )


def _verify_filter_entries(
    cache_dir: Path, sha: str, ref_filter: RefFilter | None
) -> None:
    """Every filter entry must exist in the commit tree at ``sha``.

    The check runs against the bare cache before the worktree changes, so a
    missing entry fails sync with an error naming the entry and leaves the
    previous patterns in place.
    """
    if ref_filter is None:
        return
    entries = (
        ref_filter.include if ref_filter.include is not None else ref_filter.exclude
    )
    if entries is None:
        return
    for entry in entries:
        result = _run(["ls-tree", sha, "--", entry], cwd=cache_dir)
        _check(result, f"could not read the commit tree of {cache_dir}")
        if not result.stdout.strip():
            raise WorkspaceError(
                f"filter entry {entry!r} is not present in commit {sha}"
            )


def apply_ref_filter(path: Path, ref_filter: RefFilter | None) -> None:
    """Apply the ref filter to the worktree at ``path``, or restore it full.

    A filter runs ``git sparse-checkout init --no-cone`` then ``set`` with
    the generated patterns. A ref without a filter runs
    ``git sparse-checkout disable`` when the worktree is sparse, and nothing
    when it is already full. Idempotent: ``materialize_checkout`` and the
    ``check --sync`` repair both call it.
    """
    patterns = _sparse_patterns(ref_filter)
    if not patterns:
        if _is_sparse_worktree(path):
            result = _run(["sparse-checkout", "disable"], cwd=path)
            _check(result, f"could not disable the sparse checkout of {path}")
        return
    init = _run(["sparse-checkout", "init", "--no-cone"], cwd=path)
    _check(init, f"could not initialize the sparse checkout of {path}")
    result = _run(["sparse-checkout", "set", *patterns], cwd=path)
    _check(result, f"could not set the sparse patterns of {path}")


def materialize_checkout(
    url: str,
    sha: str,
    path: Path,
    cache_dir: Path,
    ref_filter: RefFilter | None = None,
    on_frame: Callable[[str, str], None] | None = None,
    on_step: Callable[[str], None] | None = None,
) -> None:
    """
    Materialize the checkout of ``sha`` from ``url`` at ``path``, detached.

    Idempotent and cache-first: ``ensure_cache`` creates or repairs the bare
    cache, ``ensure_sha`` guarantees the commit is present — no fetch when
    the sha already is, which is what makes group switching offline — then
    the worktree at ``path`` is switched to the sha. ``ref_filter`` verifies
    its entries at the locked sha, applies the no-cone sparse patterns, or
    restores a full checkout when the ref carries no filter. Never moves to
    a newer commit than the locked sha. ``on_frame`` receives the progress
    frames of the cache, fetch, and worktree steps as ``(step, detail)``
    pairs; without one the run stays silent. ``on_step`` is called with the
    step word — ``cloning``, ``fetching``, ``checking out`` — as each phase
    starts; without one the phases go unannounced.
    """
    path = Path(path)
    if on_step is not None:
        on_step("cloning")
    ensure_cache(url, cache_dir, on_frame)
    if on_step is not None:
        on_step("fetching")
    ensure_sha(cache_dir, url, sha, on_frame)
    _verify_filter_entries(cache_dir, sha, ref_filter)
    if on_step is not None:
        on_step("checking out")
    _switch_worktree(path, sha, cache_dir, on_frame)
    apply_ref_filter(path, ref_filter)


def verify_filter(checkout: Path, ref_filter: RefFilter | None) -> list[str]:
    """
    The problems of the applied sparse state of the worktree at ``checkout``
    against its ref filter.

    ``git sparse-checkout list`` must report exactly the patterns the
    filter generates, and a ref without a filter must leave the worktree
    non-sparse. A drifted worktree is a problem naming the checkout and
    pointing to ``foxy-project module sync``. A checkout that does not
    exist has no problems.
    """
    if not checkout.exists():
        return []
    expected = _sparse_patterns(ref_filter)
    try:
        if not _is_sparse_worktree(checkout):
            if not expected:
                return []
            return [
                (
                    f"the checkout {checkout} is a full checkout; its ref filter"
                    f" expects {', '.join(expected)}; run foxy-project module sync"
                )
            ]
        result = _run(["sparse-checkout", "list"], cwd=checkout)
        _check(result, f"could not read the sparse patterns of {checkout}")
    except WorkspaceError as error:
        return [str(error)]
    applied = tuple(result.stdout.splitlines())
    if applied == expected:
        return []
    if not expected:
        return [
            (
                f"the checkout {checkout} carries the sparse patterns"
                f" {', '.join(applied)}; its ref carries no filter; run"
                " foxy-project module sync"
            )
        ]
    return [
        (
            f"the checkout {checkout} carries the sparse patterns"
            f" {', '.join(applied)}; its ref filter expects"
            f" {', '.join(expected)}; run foxy-project module sync"
        )
    ]


def is_tracked(project_root: Path, path: Path) -> bool:
    """
    True when ``path`` is tracked by the parent git repository.

    Reports regular tracked files and leftover submodule gitlinks; an untracked
    or ignored directory is not tracked.
    """
    result = _run(["ls-files", "--", _relative(project_root, path)], cwd=project_root)
    _check(result, f"could not list tracked files under {path}")
    return bool(result.stdout.strip())


def ensure_ignored(project_root: Path, path: Path) -> bool:
    """
    Append the module path to ``.gitignore``, creating the file when needed.

    Idempotent: the line is appended only when absent. Returns whether the
    file changed.
    """
    line = _relative(project_root, path) + "/"
    gitignore = project_root / ".gitignore"
    text = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    if line in text.splitlines():
        return False
    if text and not text.endswith("\n"):
        text += "\n"
    gitignore.write_text(f"{text}{line}\n", encoding="utf-8")
    return True


def remove_ignored(project_root: Path, path: Path) -> bool:
    """
    Remove the module path line from ``.gitignore``, when present.

    Removes the exact ``<relpath>/`` line appended by ``ensure_ignored``;
    similar paths such as ``modules/mod/sub/`` are left untouched. Returns
    whether the file changed.
    """
    line = _relative(project_root, path) + "/"
    gitignore = project_root / ".gitignore"
    if not gitignore.exists():
        return False
    lines = gitignore.read_text(encoding="utf-8").splitlines()
    if line not in lines:
        return False
    kept = [entry for entry in lines if entry != line]
    gitignore.write_text("".join(f"{entry}\n" for entry in kept), encoding="utf-8")
    return True
