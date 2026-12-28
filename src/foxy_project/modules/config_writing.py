# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""tomlkit helpers that edit module config entries, preserving formatting.

The write subcommands edit the single modules config file —
``[tool.foxy-project.modules.<name>]`` in ``pyproject.toml`` or
``[modules.<name>]`` in ``foxy-project.toml`` — together with the sibling
``groups`` table and ``default-group`` key. Every edit goes through a
tomlkit document so comments, ordering, and formatting of the existing
file are preserved.

Snapshot/restore of the raw file bytes backs the rollback behavior of the
write subcommands: any failure after the first write restores both the
config file and the lock file to their pre-command state.
"""

from __future__ import annotations

import logging


logger = logging.getLogger(__name__)

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import tomlkit
import tomlkit.items

from foxy_project.config.pyproject_reading import FOXY_PROJECT_TOML
from foxy_project.config.pyproject_reading import PYPROJECT
from foxy_project.config.pyproject_reading import TOOL_NAME_TOML
from foxy_project.modules.config import Ref
from foxy_project.modules.config import RefFilter


if TYPE_CHECKING:
    from collections.abc import Mapping


class ConfigWritingError(RuntimeError):
    """Raised when a config file cannot be edited as requested."""


@dataclass(frozen=True)
class ModuleEntry:
    """A module entry to write: url, path, and named ref pins."""

    url: str
    path: str
    refs: dict[str, Ref]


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


def _lookup_namespace(
    document: tomlkit.TOMLDocument, use_tool_name: bool
) -> dict[str, object] | None:
    """The modules namespace when present, navigating without creating."""
    current: object = document
    for key in ("tool", TOOL_NAME_TOML) if use_tool_name else ():
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current if isinstance(current, dict) else None


def _ensure_namespace(
    document: tomlkit.TOMLDocument, use_tool_name: bool
) -> dict[str, object]:
    """The modules namespace, creating the intermediate tables when needed."""
    current: dict[str, object] = document
    for key in ("tool", TOOL_NAME_TOML) if use_tool_name else ():
        if key not in current or not isinstance(current[key], dict):
            current[key] = tomlkit.table()
        assert isinstance(current[key], dict)
        current = current[key]
    return current


def _ensure_sub_table(parent: dict[str, object], key: str) -> dict[str, object]:
    """The ``key`` sub-table of ``parent``, creating it when needed."""
    value = parent.get(key)
    if not isinstance(value, dict):
        value = tomlkit.table()
        parent[key] = value
    assert isinstance(value, dict)
    return value


def _filter_item(ref_filter: RefFilter) -> tomlkit.items.InlineTable:
    """The inline table of one ref filter: exactly one of include or exclude."""
    item = tomlkit.inline_table()
    if ref_filter.include is not None:
        if ref_filter.exclude is not None:
            raise ConfigWritingError(
                "a ref filter must set exactly one of 'include' or 'exclude', not both"
            )
        item["include"] = list(ref_filter.include)
        return item
    if ref_filter.exclude is None:
        raise ConfigWritingError(
            "a ref filter must set exactly one of 'include' or 'exclude'"
        )
    item["exclude"] = list(ref_filter.exclude)
    return item


def _pin_item(pin: Ref) -> tomlkit.items.InlineTable:
    """The inline table of one ref pin: exactly one of ref or sha, plus
    nested only when it is False, and filter only when the pin carries one."""
    if (pin.ref is None) == (pin.sha is None):
        raise ConfigWritingError(
            "a ref pin must set exactly one of 'ref' or 'sha', not both"
        )
    item = tomlkit.inline_table()
    if pin.ref is not None:
        item["ref"] = pin.ref
    else:
        item["sha"] = pin.sha
    if not pin.nested:
        item["nested"] = False
    if pin.filter is not None:
        item["filter"] = _filter_item(pin.filter)
    return item


def find_modules_file(project_root: Path) -> Path | None:
    """The config file declaring the modules section, or None."""
    for use_tool_name in (True, False):
        path = config_path(project_root, use_tool_name=use_tool_name)
        namespace = _lookup_namespace(_load_document(path), use_tool_name)
        if namespace is not None and "modules" in namespace:
            return path
    return None


def _module_tables(
    document: tomlkit.TOMLDocument, use_tool_name: bool
) -> dict[str, object] | None:
    """The modules table when present, navigating without creating."""
    namespace = _lookup_namespace(document, use_tool_name)
    if namespace is None:
        return None
    table = namespace.get("modules")
    return table if isinstance(table, dict) else None


def write_entry(
    project_root: Path, name: str, entry: ModuleEntry, *, use_tool_name: bool
) -> Path:
    """
    Write ``entry`` as ``[modules.<name>]`` or ``[tool.foxy-project.modules.<name>]``.

    An existing module is partially updated: ``url`` and ``path`` are
    overwritten, each given ref replaces the pin of the same name, and any
    other ref or key is left untouched. Raises ConfigWritingError when a
    pin sets both or neither of ref/sha.
    """
    path = config_path(project_root, use_tool_name=use_tool_name)
    document = _load_document(path)
    namespace = _ensure_namespace(document, use_tool_name)
    table = _ensure_sub_table(namespace, "modules")
    existing = table.get(name)
    if existing is not None and not isinstance(existing, dict):
        raise ConfigWritingError(
            f"{path}: module {name!r} is not a table; fix it manually first"
        )
    target: dict[str, object] = existing if existing is not None else tomlkit.table()
    target["url"] = entry.url
    target["path"] = entry.path
    refs = target.get("refs")
    if refs is None:
        refs = tomlkit.inline_table()
        target["refs"] = refs
    elif not isinstance(refs, dict):
        raise ConfigWritingError(
            f"{path}: module {name!r}: 'refs' is not a table; fix it manually first"
        )
    for ref_name, pin in entry.refs.items():
        refs[ref_name] = _pin_item(pin)
    table[name] = target
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    logger.debug("wrote module entry %r to %s", name, path)
    return path


def write_group(
    project_root: Path, group: str, mapping: Mapping[str, str], *, use_tool_name: bool
) -> Path:
    """
    Write ``mapping`` as one inline table of the ``groups`` section.

    An existing group of the same name is replaced wholesale. The mapping
    goes to ``[groups]`` or ``[tool.foxy-project.groups]``.
    """
    path = config_path(project_root, use_tool_name=use_tool_name)
    document = _load_document(path)
    namespace = _ensure_namespace(document, use_tool_name)
    groups = _ensure_sub_table(namespace, "groups")
    inline = tomlkit.inline_table()
    for module_name, ref_name in mapping.items():
        inline[module_name] = ref_name
    groups[group] = inline
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    logger.debug("wrote group %r to %s", group, path)
    return path


def write_ref(
    project_root: Path,
    name: str,
    ref_name: str,
    pin: Ref,
    *,
    use_tool_name: bool,
) -> Path:
    """
    Write one named pin into an existing module's ``refs`` table.

    Replaces the pin of the same name and keeps every other ref, key, url,
    and path untouched. Raises ConfigWritingError when the module is not
    declared, when its ``refs`` table is malformed, or when the pin sets
    both or neither of ref/sha.
    """
    path = config_path(project_root, use_tool_name=use_tool_name)
    document = _load_document(path)
    table = _module_tables(document, use_tool_name)
    module = table.get(name) if table is not None else None
    if not isinstance(module, dict):
        raise ConfigWritingError(f"{path}: module {name!r} is not declared")
    refs = module.get("refs")
    if refs is None:
        raise ConfigWritingError(f"{path}: module {name!r} has no 'refs' table")
    if not isinstance(refs, dict):
        raise ConfigWritingError(
            f"{path}: module {name!r}: 'refs' is not a table; fix it manually first"
        )
    refs[ref_name] = _pin_item(pin)
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    logger.debug("wrote ref %r.%r to %s", name, ref_name, path)
    return path


def remove_ref(
    project_root: Path, name: str, ref_name: str, *, use_tool_name: bool
) -> Path:
    """
    Remove one named pin from an existing module's ``refs`` table.

    Keeps every other ref and key. Raises ConfigWritingError when the module
    or the ref is not declared, or when the removal would leave the module
    without refs.
    """
    path = config_path(project_root, use_tool_name=use_tool_name)
    document = _load_document(path)
    table = _module_tables(document, use_tool_name)
    module = table.get(name) if table is not None else None
    if not isinstance(module, dict):
        raise ConfigWritingError(f"{path}: module {name!r} is not declared")
    refs = module.get("refs")
    if not isinstance(refs, dict) or ref_name not in refs:
        raise ConfigWritingError(f"{path}: module {name!r} has no ref {ref_name!r}")
    del refs[ref_name]
    if not refs:
        raise ConfigWritingError(
            f"{path}: removing {name!r}.{ref_name!r} would leave the module"
            " without refs; remove the whole module instead"
        )
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    logger.debug("removed ref %r.%r from %s", name, ref_name, path)
    return path


def remove_module(project_root: Path, name: str, *, use_tool_name: bool) -> Path:
    """
    Remove a module declaration and drop it from every group mapping.

    Raises ConfigWritingError when the module is not declared.
    """
    path = config_path(project_root, use_tool_name=use_tool_name)
    document = _load_document(path)
    table = _module_tables(document, use_tool_name)
    if table is None or name not in table:
        raise ConfigWritingError(f"{path}: module {name!r} is not declared")
    del table[name]
    namespace = _lookup_namespace(document, use_tool_name)
    groups = namespace.get("groups") if namespace is not None else None
    if isinstance(groups, dict):
        for mapping in groups.values():
            if isinstance(mapping, dict):
                mapping.pop(name, None)
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    logger.debug("removed module %r from %s", name, path)
    return path


def remove_group(project_root: Path, group: str, *, use_tool_name: bool) -> Path:
    """
    Remove one group mapping from the ``groups`` section.

    Raises ConfigWritingError when the group is not declared.
    """
    path = config_path(project_root, use_tool_name=use_tool_name)
    document = _load_document(path)
    namespace = _lookup_namespace(document, use_tool_name)
    groups = namespace.get("groups") if namespace is not None else None
    if not isinstance(groups, dict) or group not in groups:
        raise ConfigWritingError(f"{path}: group {group!r} is not declared")
    del groups[group]
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    logger.debug("removed group %r from %s", group, path)
    return path


def set_default_group(
    project_root: Path, group: str | None, *, use_tool_name: bool
) -> Path:
    """
    Write the top-level ``default-group`` key, or remove it when ``group`` is None.

    The key lives beside the modules section: ``[tool.foxy-project]`` in
    ``pyproject.toml`` or the root of ``foxy-project.toml``.
    """
    path = config_path(project_root, use_tool_name=use_tool_name)
    document = _load_document(path)
    namespace = _ensure_namespace(document, use_tool_name)
    if group is None:
        namespace.pop("default-group", None)
        logger.debug("removed default-group from %s", path)
    else:
        namespace["default-group"] = group
        logger.debug("set default-group=%r in %s", group, path)
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    return path
