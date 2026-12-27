# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Local selection state: the active group, in ``.git/foxy-project/state.toml``.

The state file records which group the sync and check commands act on, as
``[modules] group = "<name>"``. It lives inside ``.git`` and is never
committed. Per-feature subtables keep the file extensible: the modules
feature owns ``[modules]``, and every other subtable survives writes
untouched. When the stored group no longer exists in the configuration,
resolving fails with a hint naming the valid groups.
"""

from __future__ import annotations

import logging


logger = logging.getLogger(__name__)

from pathlib import Path
from tomllib import TOMLDecodeError

import tomlkit

from tomlkit.exceptions import ParseError as TomlkitParseError
from tomlkit.items import InlineTable
from tomlkit.items import Table

from foxy_project.config.toml import read_toml_content
from foxy_project.modules.config import ModulesConfig


STATE_DIR = "foxy-project"
STATE_FILE = "state.toml"
_MODULES_TABLE = "modules"
_GROUP_KEY = "group"


class StateError(RuntimeError):
    """Raised when the local group selection state cannot be read or is stale."""


def state_path(project_root: Path) -> Path:
    """The state file path, inside the project's ``.git/foxy-project`` directory."""
    return project_root / ".git" / STATE_DIR / STATE_FILE


def _require_git_dir(project_root: Path) -> None:
    """Fail when the project root is not a git repository."""
    if not (project_root / ".git").is_dir():
        raise StateError(
            f"{project_root} is not a git repository; the selected group lives"
            " in .git/foxy-project/state.toml, so run git init first"
        )


def read_selected_group(project_root: Path) -> str | None:
    """
    The group name recorded in the ``[modules]`` subtable of the state
    file, None when unset.

    A missing file, a missing ``[modules]`` subtable, or a missing ``group``
    key all read as None. Raises StateError when the project is not a git
    repository, when the state file is not valid TOML, when ``[modules]`` is
    not a table, or when ``group`` is not a non-empty string.
    """
    _require_git_dir(project_root)
    path = state_path(project_root)
    try:
        data = read_toml_content(path, {})
    except TOMLDecodeError as error:
        raise StateError(f"{path} is not valid TOML: {error}") from error
    modules = data.get(_MODULES_TABLE)
    if modules is None:
        logger.debug("%s holds no [modules] table, nothing selected", path)
        return None
    if not isinstance(modules, dict):
        raise StateError(f"{path}: '[modules]' must be a table")
    value = modules.get(_GROUP_KEY)
    if value is None:
        logger.debug("%s holds no group, nothing selected", path)
        return None
    if not isinstance(value, str) or not value:
        raise StateError(f"{path}: '[modules] group' must be the name of a group")
    return value


def write_selected_group(project_root: Path, group: str) -> Path:
    """
    Record ``group`` as the selected group in ``.git/foxy-project/state.toml``.

    Writes the ``[modules]`` subtable through tomlkit, creating the
    ``.git/foxy-project`` folder and the file when absent. Every other
    subtable and key of the state file is preserved. Raises StateError when
    the project is not a git repository or when the state file is not valid
    TOML.
    """
    _require_git_dir(project_root)
    path = state_path(project_root)
    if path.exists():
        try:
            document = tomlkit.parse(path.read_text(encoding="utf-8"))
        except TomlkitParseError as error:
            raise StateError(f"{path} is not valid TOML: {error}") from error
    else:
        document = tomlkit.document()
    modules = document.get(_MODULES_TABLE)
    if not isinstance(modules, Table | InlineTable):
        modules = tomlkit.table()
        document[_MODULES_TABLE] = modules
    modules[_GROUP_KEY] = group
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    logger.debug("recorded selected group %r in %s", group, path)
    return path


def resolve_selected_group(project_root: Path, config: ModulesConfig) -> str:
    """
    The group the sync and check commands act on: the recorded state when
    present, else the configuration ``default-group``.

    Raises StateError when nothing is selected and the configuration sets no
    default group, or when the recorded group no longer exists in the
    configuration, with a hint naming the valid groups.
    """
    selected = read_selected_group(project_root)
    if selected is None:
        if config.default_group is None:
            raise StateError(
                "no group selected and the configuration sets no"
                " 'default-group'; create one with foxy-project modules add"
                " group GROUP --module NAME=REF"
            )
        return config.default_group
    if selected not in config.groups:
        valid = ", ".join(sorted(config.groups)) or "none"
        raise StateError(
            f"the selected group {selected!r} no longer exists in the"
            f" configuration; valid groups: {valid}"
        )
    return selected
