# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""The ``foxy-project modules`` command group."""

from __future__ import annotations

import os
import shutil
import stat

from pathlib import Path
from typing import TYPE_CHECKING
from typing import NoReturn

import click

from foxy_project.modules import config_writing
from foxy_project.modules import workspace
from foxy_project.modules.config import Module
from foxy_project.modules.config import ModuleConfigError
from foxy_project.modules.config import read_modules
from foxy_project.modules.lock import LOCK_FILE
from foxy_project.modules.lock import Lock
from foxy_project.modules.lock import read_lock
from foxy_project.modules.lock import write_lock
from foxy_project.modules.workspace import WorkspaceError


if TYPE_CHECKING:
    from collections.abc import Callable


def _clear_readonly(
    func: Callable[[str], object], path: str, err: BaseException
) -> None:
    """shutil.rmtree onexc handler: clear the read-only bit and retry.

    Git marks loose objects read-only on Windows, which makes plain removal
    fail with an access error.
    """
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _project_root() -> Path:
    return Path.cwd()


def _load_modules() -> dict[str, Module]:
    try:
        return read_modules(_project_root())
    except ModuleConfigError as error:
        raise click.ClickException(str(error)) from error


def _selected(modules: dict[str, Module], name: str | None) -> dict[str, Module]:
    if name is None:
        return modules
    module = modules.get(name)
    if module is None:
        raise click.ClickException(f"no module {name!r} in the project configuration")
    return {name: module}


def _display_path(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _status(root: Path, module: Module, lock: Lock, lock_file_present: bool) -> str:
    """The settled status set: aligned, drifted, missing, dirty, lock stale, lock missing."""
    if not lock_file_present:
        return "lock missing"
    entry = lock.shas.get(module.name)
    if entry is None:
        return "lock stale"
    if module.sha is not None and entry != module.sha:
        return "lock stale"
    if not module.path.exists():
        return "missing"
    try:
        head = workspace.head_sha(module.path)
    except WorkspaceError:
        return "missing"
    if head != entry:
        return "drifted"
    if workspace.is_dirty(module.path):
        return "dirty"
    return "aligned"


@click.group(help="Manage vendored git modules declared in the project configuration.")
def modules() -> None:
    pass


@modules.command(
    name="add", help="Add or update a vendored module, then lock and sync it."
)
@click.argument("name")
@click.option("--url", help="Git repository url of the module.")
@click.option(
    "--path", "module_path", help="Checkout path, relative to the project root."
)
@click.option("--ref", help="Git ref to lock; resolved through git ls-remote.")
@click.option("--sha", help="Commit sha to lock; copied as-is.")
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="Update an existing entry instead of failing: only the given flags"
    " overwrite fields; --sha clears an existing ref and --ref clears an existing sha.",
)
@click.option(
    "--no-sync",
    is_flag=True,
    default=False,
    help="Write the config and lock entries without materializing the checkout.",
)
@click.option(
    "--pyproject",
    is_flag=True,
    default=False,
    help="Write [tool.foxy-project.modules.NAME] in pyproject.toml instead of"
    " [modules.NAME] in foxy-project.toml.",
)
def add(
    name: str,
    url: str | None,
    module_path: str | None,
    ref: str | None,
    sha: str | None,
    force: bool,
    no_sync: bool,
    pyproject: bool,
) -> None:
    """
    Declare a vendored module, resolve its lock entry, and sync the checkout.

    Exactly one of --ref or --sha is required. The entry is written to
    [modules.NAME] in foxy-project.toml (created when absent), or to
    [tool.foxy-project.modules.NAME] in pyproject.toml with --pyproject.
    The lock entry is always resolved: refs through git ls-remote, shas copied
    as-is. The checkout is materialized and appended to .gitignore unless
    --no-sync. On any failure the config file and foxy-project.lock are
    restored to their pre-command state.
    """
    root = _project_root()
    if not url:
        raise click.ClickException("--url is required")
    if not module_path:
        raise click.ClickException("--path is required")
    if (ref is None) == (sha is None):
        raise click.ClickException("exactly one of --ref or --sha is required")
    selected = _load_modules()
    config_file = config_writing.config_path(root, use_tool_name=pyproject)
    existing_file = config_writing.find_entry_file(root, name)
    if existing_file is not None:
        if not force:
            raise click.ClickException(
                f"module {name!r} already exists in {existing_file};"
                " re-run with --force to update it"
            )
        if existing_file != config_file:
            hint = (
                "--pyproject"
                if existing_file.name == "pyproject.toml"
                else "without --pyproject"
            )
            raise click.ClickException(
                f"module {name!r} is declared in {existing_file};"
                f" re-run with {hint} to update it in place"
            )
    target = root / Path(module_path)
    for other in selected.values():
        if other.name != name and other.path == target:
            raise click.ClickException(
                f"path {module_path} is already used by module {other.name!r}"
            )
    entry = config_writing.ModuleEntry(url=url, path=module_path, ref=ref, sha=sha)
    lock_file = root / LOCK_FILE
    config_snapshot = config_writing.snapshot(config_file)
    lock_snapshot = config_writing.snapshot(lock_file)

    def rollback(error: click.ClickException) -> NoReturn:
        config_writing.restore(config_file, config_snapshot)
        config_writing.restore(lock_file, lock_snapshot)
        raise error

    try:
        config_writing.write_entry(root, name, entry, use_tool_name=pyproject)
    except config_writing.ConfigWritingError as error:
        rollback(click.ClickException(str(error)))
    if ref is not None:
        try:
            locked_sha = workspace.resolve_ref(url, ref)
        except WorkspaceError as error:
            rollback(
                click.ClickException(
                    f"{error}; check the ref name, fix the configuration,"
                    " and re-run foxy-project modules add"
                )
            )
    elif sha is not None:
        locked_sha = sha
    else:  # pragma: no cover - rejected by the pre-flight check above
        raise click.ClickException("exactly one of --ref or --sha is required")
    try:
        current = read_lock(root)
    except ModuleConfigError as error:
        rollback(
            click.ClickException(
                f"{error}; fix or remove {LOCK_FILE}, then re-run"
                " foxy-project modules add"
            )
        )
    shas = dict(current.shas)
    shas[name] = locked_sha
    write_lock(Lock(shas), root)
    if not no_sync:
        try:
            workspace.materialize_checkout(url, locked_sha, target)
            workspace.ensure_ignored(root, target)
        except WorkspaceError as error:
            rollback(
                click.ClickException(
                    f"{error}; fix the cause and re-run foxy-project modules add"
                )
            )
    click.echo(f"added {name} to {config_file.name}")
    click.echo(f"locked {name} at {locked_sha}")
    if not no_sync:
        click.echo(f"synced {module_path}")


@modules.command(
    name="remove",
    help="Remove a module from the config and lock, keeping the checkout.",
)
@click.argument("name")
@click.option(
    "--delete-checkout",
    is_flag=True,
    default=False,
    help="Also remove the checkout directory and its .gitignore line."
    " Refuses a dirty checkout unless --force.",
)
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="With --delete-checkout, delete a dirty checkout as well.",
)
def remove(name: str, delete_checkout: bool, force: bool) -> None:
    """
    Delete the module entry from the config file and from foxy-project.lock.

    The entry is searched across both config files. Without
    --delete-checkout the checkout directory and its .gitignore line stay on
    disk. --delete-checkout removes the directory and the .gitignore line,
    refusing a dirty checkout unless --force. An unknown name exits 1.
    """
    root = _project_root()
    if config_writing.find_entry_file(root, name) is None:
        raise click.ClickException(f"no module {name!r} in the project configuration")
    module = _load_modules()[name]
    checkout = module.path
    lock_file = root / LOCK_FILE
    lock_present = lock_file.exists()
    if lock_present:
        try:
            current_lock = read_lock(root)
        except ModuleConfigError as error:
            raise click.ClickException(
                f"{error}; fix or remove {LOCK_FILE}, then re-run"
                " foxy-project modules remove"
            ) from error
    else:
        current_lock = None
    if delete_checkout and checkout.exists():
        try:
            dirty = workspace.is_dirty(checkout)
        except WorkspaceError:
            dirty = False  # not a git checkout: nothing to protect
        if dirty and not force:
            raise click.ClickException(
                f"refusing to delete the dirty checkout {checkout};"
                " commit or stash the changes, or re-run with --force"
            )
    config_file = config_writing.remove_entry(root, name)
    if config_file is None:  # pragma: no cover - the entry was located above
        raise click.ClickException(f"no module {name!r} in the project configuration")
    click.echo(f"removed {name} from {config_file.name}")
    if current_lock is not None:
        shas = dict(current_lock.shas)
        shas.pop(name, None)
        write_lock(Lock(shas), root)
        click.echo(f"removed {name} from {LOCK_FILE}")
    if delete_checkout:
        if checkout.exists():
            try:
                shutil.rmtree(checkout, onexc=_clear_readonly)
            except OSError as error:
                raise click.ClickException(
                    f"could not delete {checkout}: {error}"
                ) from error
            click.echo(f"deleted checkout {_display_path(root, checkout)}")
        try:
            workspace.remove_ignored(root, checkout)
        except WorkspaceError as error:
            click.echo(f"warning: {error}", err=True)
    elif checkout.exists():
        click.echo(
            f"checkout kept at {_display_path(root, checkout)};"
            " re-run with --delete-checkout to remove it"
        )


@modules.command(name="lock", help="Resolve config entries into foxy-project.lock.")
@click.argument("name", required=False)
def lock(name: str | None) -> None:
    """
    Resolve the configured modules into the lock file.

    ``ref`` entries resolve through git ls-remote to the ref tip, peeling
    annotated tags; ``sha`` entries are copied as-is. Without NAME every
    module is rewritten; with NAME only that entry is updated and the rest
    of the lock is kept.
    """
    root = _project_root()
    selected = _selected(_load_modules(), name)
    current = read_lock(root)
    shas = dict(current.shas) if name is not None else {}
    for module in selected.values():
        if module.ref is not None:
            try:
                sha = workspace.resolve_ref(module.url, module.ref)
            except WorkspaceError as error:
                raise click.ClickException(str(error)) from error
        elif module.sha is not None:
            sha = module.sha
        else:  # pragma: no cover - rejected by config validation
            raise click.ClickException(
                f"module {module.name!r} must set exactly one of 'ref' or 'sha'"
            )
        shas[module.name] = sha
        click.echo(f"locked {module.name} at {sha}")
    write_lock(Lock(shas), root)


@modules.command(name="sync", help="Materialize checkouts from foxy-project.lock.")
@click.argument("name", required=False)
def sync(name: str | None) -> None:
    """
    Materialize the module checkouts from the lock file.

    Never re-resolves refs. Fails when the lock is missing or stale against
    a config ``sha``, and refuses to move a dirty checkout. Each materialized
    module path is appended to ``.gitignore``.
    """
    root = _project_root()
    selected = _selected(_load_modules(), name)
    if not (root / LOCK_FILE).exists():
        raise click.ClickException(
            "foxy-project.lock is missing; run foxy-project modules lock first"
        )
    lock = read_lock(root)
    problems: list[str] = []
    for module in selected.values():
        entry = lock.shas.get(module.name)
        if entry is None:
            problems.append(
                f"{module.name}: missing from foxy-project.lock; "
                "run foxy-project modules lock"
            )
        elif module.sha is not None and entry != module.sha:
            problems.append(
                f"{module.name}: lock sha {entry} disagrees with config sha"
                f" {module.sha}; run foxy-project modules lock {module.name}"
            )
    if problems:
        for problem in problems:
            click.echo(problem, err=True)
        raise SystemExit(1)
    errors: list[str] = []
    for module in selected.values():
        try:
            workspace.materialize_checkout(
                module.url, lock.shas[module.name], module.path
            )
            workspace.ensure_ignored(root, module.path)
        except WorkspaceError as error:
            errors.append(f"{module.name}: {error}")
        else:
            click.echo(f"synced {module.name}")
    if errors:
        for error in errors:
            click.echo(error, err=True)
        raise SystemExit(1)


@modules.command(name="check", help="Verify module checkouts against the lock file.")
@click.option(
    "--sync",
    "do_sync",
    is_flag=True,
    default=False,
    help="Materialize missing and drifted checkouts from the lock, then re-verify."
    " Never rewrites the lock file.",
)
def check(do_sync: bool) -> None:
    """
    Verify the full module chain: checkout exists, HEAD equals the lock sha,
    the lock sha equals the config sha for ``sha`` entries, and the module
    path is not tracked by the parent git repository.

    Any failure exits 1. Dirty working trees are warnings and do not affect
    the exit code alone. ``--sync`` repairs missing and drifted checkouts
    from the lock but never rewrites the lock; a stale lock still fails.
    """
    root = _project_root()
    selected = _load_modules()
    if not selected:
        click.echo("no modules configured")
        return
    lock_file_present = (root / LOCK_FILE).exists()
    lock = read_lock(root)
    problems: list[str] = []
    warnings: list[str] = []
    for module in selected.values():
        if not lock_file_present:
            problems.append(
                f"{module.name}: foxy-project.lock is missing; "
                "run foxy-project modules lock"
            )
            continue
        entry = lock.shas.get(module.name)
        if entry is None:
            problems.append(
                f"{module.name}: missing from foxy-project.lock; "
                "run foxy-project modules lock"
            )
            continue
        if module.sha is not None and entry != module.sha:
            problems.append(
                f"{module.name}: lock sha {entry} disagrees with config sha"
                f" {module.sha}; run foxy-project modules lock {module.name}"
            )
            continue
        drifted = not module.path.exists()
        if not drifted:
            try:
                drifted = workspace.head_sha(module.path) != entry
            except WorkspaceError:
                drifted = True
        if do_sync and drifted:
            try:
                workspace.materialize_checkout(module.url, entry, module.path)
            except WorkspaceError as error:
                problems.append(f"{module.name}: {error}")
        if not module.path.exists():
            problems.append(
                f"{module.name}: checkout missing at {module.path}; "
                "run foxy-project modules sync"
            )
            continue
        try:
            head = workspace.head_sha(module.path)
        except WorkspaceError:
            problems.append(
                f"{module.name}: checkout at {module.path} is not a valid git"
                " checkout; run foxy-project modules sync"
            )
            continue
        if head != entry:
            problems.append(
                f"{module.name}: checkout {module.path} is at {head}, the lock"
                f" expects {entry}; run foxy-project modules sync"
            )
        if workspace.is_dirty(module.path):
            warnings.append(
                f"{module.name}: checkout {module.path} has uncommitted changes"
            )
        try:
            if workspace.is_tracked(root, module.path):
                problems.append(
                    f"{module.name}: path {module.path} is tracked by the parent"
                    " git repository; remove it from the index"
                )
        except WorkspaceError as error:
            warnings.append(f"{module.name}: {error}")
    for warning in warnings:
        click.echo(f"warning: {warning}", err=True)
    if problems:
        for problem in problems:
            click.echo(problem, err=True)
        raise SystemExit(1)
    click.echo(f"all {len(selected)} module(s) aligned")


@modules.command(name="list", help="Show the status of each vendored module.")
def list_modules() -> None:
    """
    One row per module with name, ref or sha, path, and status: aligned,
    drifted, missing, dirty, lock stale, or lock missing.
    """
    root = _project_root()
    selected = _load_modules()
    lock_file_present = (root / LOCK_FILE).exists()
    lock = read_lock(root)
    headers = ("name", "ref/sha", "path", "status")
    rows = [
        (
            module.name,
            module.ref if module.ref is not None else (module.sha or ""),
            _display_path(root, module.path),
            _status(root, module, lock, lock_file_present),
        )
        for module in selected.values()
    ]
    widths = [
        max(len(header), *(len(row[index]) for row in rows)) if rows else len(header)
        for index, header in enumerate(headers)
    ]

    def _format(cells: tuple[str, ...]) -> str:
        return "  ".join(
            cell.ljust(width) for cell, width in zip(cells, widths, strict=True)
        ).rstrip()

    click.echo(_format(headers))
    for row in rows:
        click.echo(_format(row))
