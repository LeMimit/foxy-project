# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""tomlkit helpers that edit module config entries, preserving formatting.

The ``add`` and ``remove`` subcommands write and delete ``[modules.<name>]``
entries in ``foxy-project.toml`` or ``[tool.foxy-project.modules.<name>]``
entries in ``pyproject.toml``. Every edit goes through a tomlkit document so
comments, ordering, and formatting of the existing file are preserved.

Snapshot/restore of the raw file bytes backs the rollback behavior of
``modules add``: any failure after the first write restores both the config
file and the lock file to their pre-command state.
"""

from __future__ import annotations

import logging


logger = logging.getLogger(__name__)

from dataclasses import dataclass
from pathlib import Path

import tomlkit

from foxy_project.config.pyproject_reading import FOXY_PROJECT_TOML
from foxy_project.config.pyproject_reading import PYPROJECT
from foxy_project.config.pyproject_reading import TOOL_NAME_TOML


class ConfigWritingError(RuntimeError):
    """Raised when a config file cannot be edited as requested."""


@dataclass(frozen=True)
class ModuleEntry:
    """A module entry to write: url, path, and exactly one of ref or sha."""

    url: str
    path: str
    ref: str | None = None
    sha: str | None = None


def config_path(project_root: Path, *, use_tool_name: bool) -> Path:
    """The config file targeted by ``use_tool_name``."""
    return project_root / (PYPROJECT if use_tool_name else FOXY_PROJECT_TOML)


def snapshot(path: Path) -> bytes | None:
    """The current bytes of ``path``, or None when the file is absent."""
    if path.exists():
        return path.read_bytes()
    logger.debug("%s absent, snapshot is None", path)
    return None


def restore(path: Path, data: bytes | None) -> None:
    """Restore ``path`` to a snapshot: rewrite the bytes, or delete when None."""
    if data is None:
        path.unlink(missing_ok=True)
        logger.debug("%s removed by rollback", path)
    else:
        path.write_bytes(data)


def _load_document(path: Path) -> tomlkit.TOMLDocument:
    """Parse ``path`` when it exists, otherwise start an empty document."""
    if path.exists():
        return tomlkit.parse(path.read_text(encoding="utf-8"))
    return tomlkit.document()


def _modules_keys(use_tool_name: bool) -> list[str]:
    if use_tool_name:
        return ["tool", TOOL_NAME_TOML, "modules"]
    return ["modules"]


def _lookup_modules_table(
    document: tomlkit.TOMLDocument, use_tool_name: bool
) -> dict[str, object] | None:
    """The modules table when present, navigating without creating anything."""
    current: object = document
    for key in _modules_keys(use_tool_name):
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current if isinstance(current, dict) else None


def _ensure_modules_table(
    document: tomlkit.TOMLDocument, use_tool_name: bool
) -> dict[str, object]:
    """The modules table, creating the intermediate tables when needed."""
    current: dict[str, object] = document
    for key in _modules_keys(use_tool_name):
        if key not in current or not isinstance(current[key], dict):
            current[key] = tomlkit.table()
        assert isinstance(current[key], dict)
        current = current[key]
    return current


def write_entry(
    project_root: Path, name: str, entry: ModuleEntry, *, use_tool_name: bool
) -> Path:
    """
    Write ``entry`` as ``[modules.<name>]`` or ``[tool.foxy-project.modules.<name>]``.

    An existing entry is partially updated: ``url`` and ``path`` are
    overwritten, the given ``ref`` or ``sha`` is set and the other one is
    removed, and any other key is left untouched. Raises ConfigWritingError
    when the entry would end up with both or neither of ref/sha.
    """
    if (entry.ref is None) == (entry.sha is None):
        raise ConfigWritingError(
            f"module {name!r} must set exactly one of 'ref' or 'sha', not both"
        )
    path = config_path(project_root, use_tool_name=use_tool_name)
    document = _load_document(path)
    table = _ensure_modules_table(document, use_tool_name)
    existing = table.get(name)
    if existing is not None and not isinstance(existing, dict):
        raise ConfigWritingError(
            f"{path}: module {name!r} is not a table; fix it manually first"
        )
    target: dict[str, object] = existing if existing is not None else tomlkit.table()
    target["url"] = entry.url
    target["path"] = entry.path
    if entry.ref is not None:
        target["ref"] = entry.ref
        target.pop("sha", None)
    else:
        target["sha"] = entry.sha
        target.pop("ref", None)
    table[name] = target
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    logger.debug("wrote module entry %r to %s", name, path)
    return path


def find_entry_file(project_root: Path, name: str) -> Path | None:
    """The config file holding the entry for ``name``, or None."""
    for use_tool_name in (True, False):
        path = config_path(project_root, use_tool_name=use_tool_name)
        table = _lookup_modules_table(_load_document(path), use_tool_name)
        if table is not None and name in table:
            return path
    return None


def remove_entry(project_root: Path, name: str) -> Path | None:
    """
    Remove the entry for ``name`` from whichever config file holds it.

    Returns the file that was rewritten, or None when the name is absent
    from both config files.
    """
    path = find_entry_file(project_root, name)
    if path is None:
        logger.debug("module %r absent from both config files", name)
        return None
    use_tool_name = path.name == PYPROJECT
    document = _load_document(path)
    table = _lookup_modules_table(document, use_tool_name)
    if table is None:
        raise ConfigWritingError(f"{path}: the modules section is not a table")
    del table[name]
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    logger.debug("removed module entry %r from %s", name, path)
    return path
