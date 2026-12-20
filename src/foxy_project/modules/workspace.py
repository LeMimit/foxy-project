# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Git workspace operations for vendored module checkouts."""

from __future__ import annotations

import logging
import subprocess


logger = logging.getLogger(__name__)

from pathlib import Path
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Sequence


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


def _fetch_locked_sha(url: str, sha: str, path: Path) -> None:
    """
    Fetch the locked sha into the checkout, shallow first.

    Tries ``git fetch --depth 1 origin <sha>``; when the server refuses it,
    falls back to a full ``git fetch origin`` on the same clone. A sha that is
    still unreachable afterwards is an error naming the url.
    """
    result = _run(["fetch", "--depth", "1", "origin", sha], cwd=path)
    if result.returncode != 0:
        logger.debug("shallow fetch of %s failed, falling back to a full fetch", sha)
        full = _run(["fetch", "origin"], cwd=path)
        _check(full, f"could not fetch from {url}")
    verify = _run(["rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"], cwd=path)
    if verify.returncode != 0:
        raise WorkspaceError(f"commit {sha} is unreachable from {url}")


def materialize_checkout(url: str, sha: str, path: Path) -> None:
    """
    Materialize the checkout of ``sha`` from ``url`` at ``path``, detached.

    Idempotent. A missing path is initialized, given the ``origin`` remote,
    and fetched shallow-first with a full-fetch fallback. A present path is
    refused when dirty; otherwise the locked sha is fetched with the same
    fallback and HEAD is detached on it only when it differs.
    """
    path = Path(path)
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
        _check(_run(["init", "-q"], cwd=path), f"could not initialize {path}")
        _check(
            _run(["remote", "add", "origin", url], cwd=path),
            f"could not add remote {url} to {path}",
        )
        _fetch_locked_sha(url, sha, path)
        _check(
            _run(["checkout", "--detach", sha], cwd=path),
            f"could not detach {path} at {sha}",
        )
        return
    if not (path / ".git").exists():
        raise WorkspaceError(f"{path} exists but is not a git repository")
    if is_dirty(path):
        raise WorkspaceError(
            f"refusing to move the dirty checkout {path}; "
            "commit or stash the changes first"
        )
    _fetch_locked_sha(url, sha, path)
    if head_sha(path) != sha:
        _check(
            _run(["checkout", "--detach", sha], cwd=path),
            f"could not detach {path} at {sha}",
        )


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
