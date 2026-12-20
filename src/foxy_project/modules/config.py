# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Validated configuration model for vendored modules."""

from __future__ import annotations

import logging


logger = logging.getLogger(__name__)

from dataclasses import dataclass
from pathlib import Path

from foxy_project.config.pyproject_reading import FOXY_PROJECT_TOML
from foxy_project.config.pyproject_reading import PYPROJECT
from foxy_project.config.pyproject_reading import read_changelog_config
from foxy_project.config.toml import TOML_RESULT


class ModuleConfigError(ValueError):
    """Raised when a modules configuration entry is invalid."""


@dataclass(frozen=True)
class Module:
    """A vendored git repository declared in the project configuration."""

    name: str
    url: str
    path: Path
    ref: str | None = None
    sha: str | None = None


def _modules_section(path: Path, *, use_tool_name: bool) -> TOML_RESULT:
    data = read_changelog_config(
        path,
        "modules",
        use_tool_name=use_tool_name,
        require_section=False,
    )
    section = data.section
    if not isinstance(section, dict):
        raise ModuleConfigError(
            f"{path}: the modules section must be a table of module tables"
        )
    return section


def _parse_entry(name: str, data: object, project_root: Path) -> Module:
    if not isinstance(data, dict):
        raise ModuleConfigError(
            f"module {name!r} must be a table with 'url' and 'path' keys"
        )
    url = data.get("url")
    if not isinstance(url, str) or not url:
        raise ModuleConfigError(f"module {name!r} must define a non-empty 'url'")
    raw_path = data.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        raise ModuleConfigError(f"module {name!r} must define a 'path'")
    ref = data.get("ref")
    sha = data.get("sha")
    if ref is not None and not isinstance(ref, str):
        raise ModuleConfigError(f"module {name!r}: 'ref' must be a string")
    if sha is not None and not isinstance(sha, str):
        raise ModuleConfigError(f"module {name!r}: 'sha' must be a string")
    if ref is not None and sha is not None:
        raise ModuleConfigError(
            f"module {name!r} must set exactly one of 'ref' or 'sha', not both"
        )
    if ref is None and sha is None:
        raise ModuleConfigError(
            f"module {name!r} must set exactly one of 'ref' or 'sha'"
        )
    # joining with an absolute raw_path keeps it as-is
    path = project_root / Path(raw_path)
    return Module(name=name, url=url, path=path, ref=ref, sha=sha)


def read_modules(project_root: Path) -> dict[str, Module]:
    """
    Read the configured vendored modules.

    Entries come from ``[tool.foxy-project.modules.<name>]`` in ``pyproject.toml``
    and/or ``[modules.<name>]`` in ``foxy-project.toml``. Paths are resolved
    relative to the project root; absolute paths are kept as-is.

    Raises ModuleConfigError with an actionable message when an entry defines
    both or neither of ``ref``/``sha``, when module names collide across the
    two config files, or when two modules share a path.
    """
    sources = {
        project_root / PYPROJECT: True,
        project_root / FOXY_PROJECT_TOML: False,
    }
    modules: dict[str, Module] = {}
    name_sources: dict[str, Path] = {}
    path_owners: dict[Path, str] = {}
    for path, use_tool_name in sources.items():
        for name, data in _modules_section(path, use_tool_name=use_tool_name).items():
            if name in name_sources:
                raise ModuleConfigError(
                    f"module {name!r} is defined in both"
                    f" {name_sources[name]} and {path}"
                )
            module = _parse_entry(name, data, project_root)
            if module.path in path_owners:
                raise ModuleConfigError(
                    f"modules {path_owners[module.path]!r} and {name!r}"
                    f" share the same path {module.path}"
                )
            name_sources[name] = path
            path_owners[module.path] = name
            modules[name] = module
    return dict(sorted(modules.items()))
