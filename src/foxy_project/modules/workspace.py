# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Git workspace operations for vendored module checkouts.

Each module materializes from a per-module bare cache under
``.git/foxy-project/cache/``: ``ensure_cache`` creates and repairs the
cache, ``ensure_sha`` guarantees a locked commit is present, fetching
only on a miss, and ``materialize_checkout`` drives the checkout at the
configured path.
"""

from __future__ import annotations

import logging
import re
import subprocess


logger = logging.getLogger(__name__)

from pathlib import Path
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Sequence


_REMOTE_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+://")
_SCP_SYNTAX_RE = re.compile(r"^[^/@:]+@[^/]+:")

# A bare clone configures no fetch refspec, so a plain ``git fetch origin``
# would retrieve only the remote HEAD. The branch and tag refspecs retrieve
# every sha reachable from a branch or tag, and leave PR-only refs out.
_FETCH_REFSPECS = ("+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*")


class WorkspaceError(RuntimeError):
    """Raised when a module checkout git operation fails."""


def _run(args: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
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


def cache_path(project_root: Path, name: str) -> Path:
    """
    The bare cache directory of module ``name``, inside the parent ``.git``.

    The cache is keyed by module name: ``.git/foxy-project/cache/<name>.git``,
    created on first sync, never committed, and untouched by the parent
    repository's ``git gc`` and ``git clean``.
    """
    return project_root / ".git" / "foxy-project" / "cache" / f"{name}.git"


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


def ensure_cache(url: str, cache_dir: Path) -> None:
    """
    Create or repair the bare cache of ``url`` at ``cache_dir``.

    An absent path is cloned with ``git clone --bare --no-checkout``, adding
    ``--filter=blob:none`` for remote urls only; plain local paths get no
    filter. An existing path that is not a bare git repository is refused
    with an error naming the path and the delete fix. A cache whose
    ``origin`` url differs from ``url`` is re-pointed with
    ``git remote set-url origin``.
    """
    cache_dir = Path(cache_dir)
    if not cache_dir.exists():
        cache_dir.parent.mkdir(parents=True, exist_ok=True)
        args = ["clone", "--bare", "--no-checkout"]
        if _is_remote_url(url):
            args.append("--filter=blob:none")
        args += [url, str(cache_dir)]
        result = _run(args, cwd=cache_dir.parent)
        _check(result, f"could not clone {url} into {cache_dir}")
        return
    valid = _run(["rev-parse", "--is-bare-repository"], cwd=cache_dir)
    if valid.returncode != 0 or valid.stdout.strip() != "true":
        raise WorkspaceError(
            f"{cache_dir} is not a valid bare git repository;"
            " delete it and re-run foxy-project modules sync"
        )
    remote = _run(["remote", "get-url", "origin"], cwd=cache_dir)
    if remote.returncode != 0:
        raise WorkspaceError(
            f"{cache_dir} has no origin remote;"
            " delete it and re-run foxy-project modules sync"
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


def ensure_sha(cache_dir: Path, url: str, sha: str) -> None:
    """
    Ensure the cache at ``cache_dir`` holds the commit ``sha``, fetching only
    on a miss.

    ``git cat-file -e <sha>^{commit}`` runs first: a sha already present
    needs no fetch, which is what makes group switching offline. On a miss,
    ``git fetch --prune origin`` with the branch and tag refspecs retrieves
    every sha reachable from a branch or tag, then the sha is re-verified.
    A sha still absent is refused with "commit <sha> is unreachable from
    <url>".
    """
    if _sha_present(cache_dir, sha):
        return
    result = _run(["fetch", "--prune", "origin", *_FETCH_REFSPECS], cwd=cache_dir)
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
    """Detach the valid worktree at ``path`` on ``sha``; refuse a dirty tree."""
    if is_dirty(path):
        raise WorkspaceError(
            f"refusing to move the dirty checkout {path}; "
            "commit or stash the changes first"
        )
    if head_sha(path) != sha:
        result = _run(["checkout", "--detach", sha], cwd=path)
        _check(result, f"could not detach {path} at {sha}")


def _readd_worktree(path: Path, sha: str, cache_dir: Path) -> None:
    """
    Prune stale registrations, then add a detached worktree at ``path``.

    Prune clears a registration whose directory was deleted by hand, so the
    re-add works. A directory git refuses to overwrite — contents under a
    broken ``.git`` file — is not deleted: the error names the path and the
    delete fix.
    """
    prune = _run(["worktree", "prune"], cwd=cache_dir)
    _check(prune, f"could not prune the worktrees of {cache_dir}")
    result = _run(["worktree", "add", "--detach", str(path), sha], cwd=cache_dir)
    if result.returncode != 0 and path.exists():
        raise WorkspaceError(f"delete {path} and re-run foxy-project modules sync")
    _check(result, f"could not add the worktree {path} at {sha}")


def _switch_worktree(path: Path, sha: str, cache_dir: Path) -> None:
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
            raise WorkspaceError(f"delete {path} and re-run foxy-project modules sync")
        if git_entry.exists():
            if _is_worktree_of(path, cache_dir):
                _checkout_worktree(path, sha)
                return
        elif any(path.iterdir()):
            raise WorkspaceError(f"{path} exists but is not a git repository")
    _readd_worktree(path, sha, cache_dir)


def materialize_checkout(url: str, sha: str, path: Path, cache_dir: Path) -> None:
    """
    Materialize the checkout of ``sha`` from ``url`` at ``path``, detached.

    Idempotent and cache-first: ``ensure_cache`` creates or repairs the bare
    cache, ``ensure_sha`` guarantees the commit is present — no fetch when
    the sha already is, which is what makes group switching offline — then
    the worktree at ``path`` is switched to the sha. Never moves to a newer
    commit than the locked sha.
    """
    path = Path(path)
    ensure_cache(url, cache_dir)
    ensure_sha(cache_dir, url, sha)
    _switch_worktree(path, sha, cache_dir)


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
    similar paths such as ``vendor/mod/sub/`` are left untouched. Returns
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
