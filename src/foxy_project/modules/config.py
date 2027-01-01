# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Validated configuration model for the project's git-based modules."""

from __future__ import annotations

import re

from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from tomllib import TOMLDecodeError

from foxy_project.config.pyproject_reading import FOXY_PROJECT_TOML
from foxy_project.config.pyproject_reading import PYPROJECT
from foxy_project.config.pyproject_reading import TOOL_NAME_TOML
from foxy_project.config.toml import read_toml_content


class ModuleConfigError(ValueError):
    """Raised when a modules configuration entry is invalid."""


@dataclass(frozen=True)
class RefFilter:
    """The path filter of one ref pin: exactly one of include or exclude.

    ``include`` lands only the listed paths in the checkout, ``exclude``
    lands everything except them. Entries are literal paths relative to
    the repository root.
    """

    include: tuple[str, ...] | None = None
    exclude: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Ref:
    """One named pin of a module: exactly one of a git ref or a commit sha.

    ``nested`` controls whether sync handles the nested content of the
    checkout for this pin: git submodules and a Foxy project declared
    inside it. It defaults to True and is written only when False.
    ``filter`` is the path filter of the pin, None for a full checkout.
    """

    ref: str | None = None
    sha: str | None = None
    nested: bool = True
    filter: RefFilter | None = None


@dataclass(frozen=True)
class Module:
    """A git repository declared as a module in the project configuration."""

    name: str
    url: str
    path: Path
    refs: dict[str, Ref]


@dataclass(frozen=True)
class ModulesConfig:
    """The validated modules configuration declared in a single config file.

    ``modules`` maps a module name to its declaration, ``groups`` maps a
    group name to its module-name-to-ref-name mapping, and ``default_group``
    is the selected group when the config sets one.
    """

    modules: dict[str, Module] = field(default_factory=dict)
    groups: dict[str, dict[str, str]] = field(default_factory=dict)
    default_group: str | None = None


def _read_document(path: Path) -> dict[str, object]:
    """The parsed TOML document of ``path``, empty when the file is absent."""
    try:
        return read_toml_content(path, {})
    except TOMLDecodeError as error:
        raise ModuleConfigError(f"{path} is not valid TOML: {error}") from error


def _namespace(
    document: dict[str, object], *, use_tool_name: bool
) -> dict[str, object]:
    """The table holding the modules, groups, and default-group keys."""
    if not use_tool_name:
        return document
    tool = document.get("tool")
    if not isinstance(tool, dict):
        return {}
    namespace = tool.get(TOOL_NAME_TOML)
    return namespace if isinstance(namespace, dict) else {}


def _config_sources(
    project_root: Path,
) -> list[tuple[Path, bool, dict[str, object]]]:
    """The config files declaring a modules section, in lookup order."""
    found: list[tuple[Path, bool, dict[str, object]]] = []
    for path, use_tool_name in (
        (project_root / PYPROJECT, True),
        (project_root / FOXY_PROJECT_TOML, False),
    ):
        namespace = _namespace(_read_document(path), use_tool_name=use_tool_name)
        if "modules" in namespace:
            found.append((path, use_tool_name, namespace))
    return found


def _parse_refs(name: str, raw: object, path: Path) -> dict[str, Ref]:
    """The named pins of one module: exactly one of ref or sha per entry."""
    if raw is None:
        raise ModuleConfigError(f"{path}: module {name!r} must define a 'refs' table")
    if not isinstance(raw, dict):
        raise ModuleConfigError(
            f"{path}: module {name!r}: 'refs' must be a table of named pins"
        )
    refs: dict[str, Ref] = {}
    for ref_name, entry in raw.items():
        if not isinstance(entry, dict):
            raise ModuleConfigError(
                f"{path}: module {name!r}: ref {ref_name!r} must be a table"
                " with exactly one of 'ref' or 'sha'"
            )
        ref = entry.get("ref")
        sha = entry.get("sha")
        if ref is not None and (not isinstance(ref, str) or not ref):
            raise ModuleConfigError(
                f"{path}: module {name!r}: ref {ref_name!r}:"
                " 'ref' must be a non-empty string"
            )
        if sha is not None and (not isinstance(sha, str) or not sha):
            raise ModuleConfigError(
                f"{path}: module {name!r}: ref {ref_name!r}:"
                " 'sha' must be a non-empty string"
            )
        if (ref is None) == (sha is None):
            raise ModuleConfigError(
                f"{path}: module {name!r}: ref {ref_name!r} must set exactly"
                " one of 'ref' or 'sha'"
            )
        nested = entry.get("nested", True)
        if not isinstance(nested, bool):
            raise ModuleConfigError(
                f"{path}: module {name!r}: ref {ref_name!r}: 'nested' must be a boolean"
            )
        ref_filter = _parse_filter(name, ref_name, path, entry.get("filter"))
        refs[ref_name] = Ref(ref=ref, sha=sha, nested=nested, filter=ref_filter)
    if not refs:
        raise ModuleConfigError(
            f"{path}: module {name!r} must declare at least one ref"
        )
    return refs


_FILTER_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _normalize_filter_entry(entry: str) -> str:
    """Strip a leading ``./`` and trailing slashes from one filter entry."""
    entry = entry.removeprefix("./")
    return entry.rstrip("/")


def _parse_filter(
    name: str, ref_name: str, path: Path, raw: object
) -> RefFilter | None:
    """The ``filter`` table of one ref pin: exactly one of include or exclude.

    Each direction is a non-empty array of non-empty strings: literal paths
    relative to the repository root. Absolute paths, a leading ``/``, a
    drive letter, and ``..`` segments are refused. A leading ``./`` and a
    trailing slash strip on parse.
    """
    prefix = f"{path}: module {name!r}: ref {ref_name!r}:"
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ModuleConfigError(
            f"{prefix} 'filter' must be a table with exactly one of"
            " 'include' or 'exclude'"
        )
    unknown = sorted(set(raw) - {"include", "exclude"})
    if unknown:
        raise ModuleConfigError(
            f"{prefix} 'filter' accepts only 'include' or 'exclude';"
            f" unknown key {unknown[0]!r}"
        )
    include = raw.get("include")
    exclude = raw.get("exclude")
    if (include is None) == (exclude is None):
        raise ModuleConfigError(
            f"{prefix} 'filter' must set exactly one of 'include' or 'exclude'"
        )
    direction, values = (
        ("include", include) if include is not None else ("exclude", exclude)
    )
    if not isinstance(values, list):
        raise ModuleConfigError(f"{prefix} '{direction}' must be an array of strings")
    if not values:
        raise ModuleConfigError(f"{prefix} '{direction}' must not be empty")
    entries: list[str] = []
    for value in values:
        if not isinstance(value, str) or not value:
            raise ModuleConfigError(
                f"{prefix} '{direction}' entries must be non-empty strings"
            )
        entry = _normalize_filter_entry(value)
        if (
            not entry
            or entry.startswith(("/", "\\"))
            or _FILTER_DRIVE_RE.match(entry)
            or ".." in entry.split("/")
        ):
            raise ModuleConfigError(
                f"{prefix} '{direction}' entry {value!r} must be a relative"
                " path without '..' segments"
            )
        entries.append(entry)
    if direction == "include":
        return RefFilter(include=tuple(entries))
    return RefFilter(exclude=tuple(entries))


def _parse_module(name: str, data: object, path: Path, project_root: Path) -> Module:
    """One module table: url, path, and named ref pins."""
    if not isinstance(data, dict):
        raise ModuleConfigError(
            f"{path}: module {name!r} must be a table"
            " with 'url', 'path', and 'refs' keys"
        )
    for legacy in ("ref", "sha"):
        if legacy in data:
            raise ModuleConfigError(
                f"{path}: module {name!r} declares a top-level '{legacy}' key;"
                " declare pins inside the 'refs' table"
            )
    url = data.get("url")
    if not isinstance(url, str) or not url:
        raise ModuleConfigError(
            f"{path}: module {name!r} must define a non-empty 'url'"
        )
    raw_path = data.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        raise ModuleConfigError(f"{path}: module {name!r} must define a 'path'")
    refs = _parse_refs(name, data.get("refs"), path)
    # joining with an absolute raw_path keeps it as-is
    return Module(name=name, url=url, path=project_root / Path(raw_path), refs=refs)


def _parse_modules(raw: object, path: Path, project_root: Path) -> dict[str, Module]:
    """Every declared module, sorted by name, with unique checkout paths."""
    if raw is None:  # pragma: no cover - the section was located above
        return {}
    if not isinstance(raw, dict):
        raise ModuleConfigError(
            f"{path}: the modules section must be a table of module tables"
        )
    modules: dict[str, Module] = {}
    path_owners: dict[Path, str] = {}
    for name, data in raw.items():
        module = _parse_module(name, data, path, project_root)
        if module.path in path_owners:
            raise ModuleConfigError(
                f"modules {path_owners[module.path]!r} and {name!r}"
                f" share the same path {module.path}"
            )
        path_owners[module.path] = name
        modules[name] = module
    return dict(sorted(modules.items()))


def _parse_groups(
    raw: object, modules: dict[str, Module], path: Path
) -> dict[str, dict[str, str]]:
    """Every group mapping: each group names every module exactly once."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ModuleConfigError(
            f"{path}: the groups section must be a table of group tables"
        )
    groups: dict[str, dict[str, str]] = {}
    for group, entries in raw.items():
        if not isinstance(entries, dict):
            raise ModuleConfigError(
                f"{path}: group {group!r} must be a table of module-to-ref names"
            )
        mapping: dict[str, str] = {}
        for module_name, ref_name in entries.items():
            module = modules.get(module_name)
            if module is None:
                raise ModuleConfigError(
                    f"{path}: group {group!r} names unknown module {module_name!r}"
                )
            if not isinstance(ref_name, str) or not ref_name:
                raise ModuleConfigError(
                    f"{path}: group {group!r}: the ref of module"
                    f" {module_name!r} must be a non-empty string"
                )
            if ref_name not in module.refs:
                raise ModuleConfigError(
                    f"{path}: group {group!r}: module {module_name!r}"
                    f" has no ref {ref_name!r}"
                )
            mapping[module_name] = ref_name
        missing = sorted(set(modules) - set(mapping))
        if missing:
            raise ModuleConfigError(
                f"{path}: group {group!r} must name every module; missing"
                f" {', '.join(missing)}"
            )
        groups[group] = mapping
    return dict(sorted(groups.items()))


def _parse_default_group(
    raw: object, groups: dict[str, dict[str, str]], path: Path
) -> str | None:
    """The top-level default-group key, naming an existing group."""
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw:
        raise ModuleConfigError(f"{path}: 'default-group' must be the name of a group")
    if raw not in groups:
        raise ModuleConfigError(f"{path}: 'default-group' names unknown group {raw!r}")
    return raw


def read_modules(project_root: Path) -> ModulesConfig:
    """
    Read the modules configuration from a single config file.

    The modules section comes from ``[tool.foxy-project]`` in
    ``pyproject.toml`` or from the root of ``foxy-project.toml``, never
    both: declaring it in both files is an error, and nothing merges
    across files. Module paths resolve relative to the project root;
    absolute paths are kept as-is. Every module declares named ref pins,
    every group names every module exactly once, and ``default-group``
    must name an existing group.

    Raises ModuleConfigError with an actionable message on any violation.
    The old one-pin-per-module shape fails with the plain error: no
    version of the feature has been released, so there is no migration.
    """
    sources = _config_sources(project_root)
    if len(sources) > 1:
        raise ModuleConfigError(
            f"the modules section is declared in both {sources[0][0]}"
            f" and {sources[1][0]}; keep it in a single file"
        )
    if not sources:
        return ModulesConfig()
    path, _, namespace = sources[0]
    modules = _parse_modules(namespace.get("modules"), path, project_root)
    groups = _parse_groups(namespace.get("groups"), modules, path)
    default_group = _parse_default_group(namespace.get("default-group"), groups, path)
    return ModulesConfig(modules=modules, groups=groups, default_group=default_group)
