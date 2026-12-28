# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from pathlib import Path
from tomllib import loads as load_toml

import pytest

from foxy_project.modules import config_writing
from foxy_project.modules.config import Module
from foxy_project.modules.config import ModuleConfigError
from foxy_project.modules.config import ModulesConfig
from foxy_project.modules.config import Ref
from foxy_project.modules.config import RefFilter
from foxy_project.modules.config import read_modules
from foxy_project.modules.lock import LOCK_FILE
from foxy_project.modules.lock import Lock
from foxy_project.modules.lock import read_lock
from foxy_project.modules.lock import write_lock


# Ref name to a ('ref' | 'sha', pin value) pair.
type Refs = dict[str, tuple[str, str]]

# Module name to (url, path, refs).
type Modules = dict[str, tuple[str, str, Refs]]


def _module_tables(modules: Modules, prefix: str, *, indent: bool = False) -> list[str]:
    lines: list[str] = []
    for name, (url, path, refs) in modules.items():
        if lines:
            lines.append("")
        lines.append(f"[{prefix}.{name}]")
        lines.append(f'url = "{url.replace(chr(92), "/")}"')
        lines.append(f'path = "{path.replace(chr(92), "/")}"')
        pins = ", ".join(
            f'{ref_name} = {{ {kind} = "{value}" }}'
            for ref_name, (kind, value) in refs.items()
        )
        lines.append(f"refs = {{ {pins} }}")
    return lines


def _group_tables(groups: dict[str, dict[str, str]], prefix: str) -> list[str]:
    if not groups:
        return []
    lines = ["", f"[{prefix}]"]
    for group, mapping in groups.items():
        entries = ", ".join(f'{module} = "{ref}"' for module, ref in mapping.items())
        lines.append(f"{group} = {{ {entries} }}")
    return lines


def _write_pyproject(
    tmp_path: Path,
    modules: Modules,
    *,
    groups: dict[str, dict[str, str]] | None = None,
    default_group: str | None = None,
) -> Path:
    lines: list[str] = ["[tool.foxy-project]"]
    if default_group is not None:
        lines.append(f'default-group = "{default_group}"')
    lines.append("")
    lines.extend(_module_tables(modules, "tool.foxy-project.modules"))
    lines.extend(_group_tables(groups or {}, "tool.foxy-project.groups"))
    path = tmp_path / "pyproject.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write_foxy_project_toml(
    tmp_path: Path,
    modules: Modules,
    *,
    groups: dict[str, dict[str, str]] | None = None,
    default_group: str | None = None,
) -> Path:
    lines: list[str] = []
    if default_group is not None:
        lines.append(f'default-group = "{default_group}"')
    lines.extend(_module_tables(modules, "modules"))
    lines.extend(_group_tables(groups or {}, "groups"))
    path = tmp_path / "foxy-project.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


SHARED: Modules = {
    "shared": (
        "https://example.com/shared.git",
        "vendor/shared",
        {"v1": ("ref", "v1.2.3"), "pinned": ("sha", "65c1c1f")},
    )
}

GROUPS = {"release": {"shared": "v1"}, "dev": {"shared": "pinned"}}


def _expected(root: Path) -> ModulesConfig:
    return ModulesConfig(
        modules={
            "shared": Module(
                name="shared",
                url="https://example.com/shared.git",
                path=root / "vendor" / "shared",
                refs={"v1": Ref(ref="v1.2.3"), "pinned": Ref(sha="65c1c1f")},
            )
        },
        groups=GROUPS,
        default_group="release",
    )


def test_reads_modules_groups_and_default_group(tmp_path: Path) -> None:
    _write_foxy_project_toml(tmp_path, SHARED, groups=GROUPS, default_group="release")
    assert read_modules(tmp_path) == _expected(tmp_path)


def test_reads_modules_from_pyproject_tool_namespace(tmp_path: Path) -> None:
    _write_pyproject(tmp_path, SHARED, groups=GROUPS, default_group="release")
    assert read_modules(tmp_path) == _expected(tmp_path)


def test_no_modules_section_yields_empty_config(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "x"\n', encoding="utf-8"
    )
    assert read_modules(tmp_path) == ModulesConfig()
    assert read_modules(tmp_path / "nonexistent") == ModulesConfig()


def test_modules_section_in_both_files_is_an_error_naming_both(tmp_path: Path) -> None:
    _write_pyproject(
        tmp_path,
        {"one": ("https://example.com/one.git", "vendor/one", {"v1": ("ref", "v1")})},
    )
    _write_foxy_project_toml(
        tmp_path,
        {"two": ("https://example.com/two.git", "vendor/two", {"v1": ("ref", "v1")})},
    )
    with pytest.raises(ModuleConfigError) as exc_info:
        read_modules(tmp_path)
    message = str(exc_info.value)
    assert "pyproject.toml" in message
    assert "foxy-project.toml" in message


def test_either_file_alone_reads_fine(tmp_path: Path) -> None:
    one = {"one": ("https://example.com/one.git", "vendor/one", {"v1": ("ref", "v1")})}
    _write_pyproject(tmp_path, one)
    assert list(read_modules(tmp_path).modules) == ["one"]
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "x"\n', encoding="utf-8"
    )
    _write_foxy_project_toml(tmp_path, one)
    assert list(read_modules(tmp_path).modules) == ["one"]


def test_group_missing_a_module_is_an_error(tmp_path: Path) -> None:
    modules: Modules = {
        "one": ("https://example.com/one.git", "vendor/one", {"v1": ("ref", "v1")}),
        "two": ("https://example.com/two.git", "vendor/two", {"v1": ("ref", "v1")}),
    }
    _write_foxy_project_toml(tmp_path, modules, groups={"release": {"one": "v1"}})
    with pytest.raises(ModuleConfigError, match="must name every module; missing two"):
        read_modules(tmp_path)


def test_group_naming_unknown_module_is_an_error(tmp_path: Path) -> None:
    _write_foxy_project_toml(
        tmp_path,
        {"one": ("https://example.com/one.git", "vendor/one", {"v1": ("ref", "v1")})},
        groups={"release": {"one": "v1", "nope": "v1"}},
    )
    with pytest.raises(ModuleConfigError, match="names unknown module 'nope'"):
        read_modules(tmp_path)


def test_group_naming_unknown_ref_is_an_error(tmp_path: Path) -> None:
    _write_foxy_project_toml(
        tmp_path,
        {"one": ("https://example.com/one.git", "vendor/one", {"v1": ("ref", "v1")})},
        groups={"release": {"one": "v9"}},
    )
    with pytest.raises(ModuleConfigError, match="module 'one' has no ref 'v9'"):
        read_modules(tmp_path)


def test_default_group_naming_unknown_group_is_an_error(tmp_path: Path) -> None:
    _write_foxy_project_toml(
        tmp_path,
        {"one": ("https://example.com/one.git", "vendor/one", {"v1": ("ref", "v1")})},
        groups={"release": {"one": "v1"}},
        default_group="nope",
    )
    with pytest.raises(
        ModuleConfigError, match="'default-group' names unknown group 'nope'"
    ):
        read_modules(tmp_path)


def test_duplicate_ref_names_raise_a_config_error(tmp_path: Path) -> None:
    # TOML itself rejects duplicate keys; the reader surfaces it as a config error
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n'
        'refs = { v1 = { ref = "a" }, v1 = { ref = "b" } }\n',
        encoding="utf-8",
    )
    with pytest.raises(ModuleConfigError, match="not valid TOML"):
        read_modules(tmp_path)


def test_refs_entry_with_both_ref_and_sha_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n'
        'refs = { v1 = { ref = "v1", sha = "abc" } }\n',
        encoding="utf-8",
    )
    with pytest.raises(ModuleConfigError, match="exactly one of 'ref' or 'sha'"):
        read_modules(tmp_path)


def test_refs_entry_with_neither_ref_nor_sha_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n'
        "refs = { v1 = {} }\n",
        encoding="utf-8",
    )
    with pytest.raises(ModuleConfigError, match="exactly one of 'ref' or 'sha'"):
        read_modules(tmp_path)


def test_nested_defaults_to_true(tmp_path: Path) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n'
        'refs = { v1 = { ref = "v1" } }\n',
        encoding="utf-8",
    )
    assert read_modules(tmp_path).modules["shared"].refs["v1"].nested is True


@pytest.mark.parametrize("value,expected", [("true", True), ("false", False)])
def test_explicit_nested_boolean_parses(
    tmp_path: Path, value: str, expected: bool
) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n'
        f'refs = {{ v1 = {{ ref = "v1", nested = {value} }} }}\n',
        encoding="utf-8",
    )
    assert read_modules(tmp_path).modules["shared"].refs["v1"].nested is expected


@pytest.mark.parametrize("value", ['"true"', '"false"', "0", "1", "[]", "{}"])
def test_non_boolean_nested_is_an_error_naming_module_and_ref(
    tmp_path: Path, value: str
) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n'
        f'refs = {{ v1 = {{ ref = "v1", nested = {value} }} }}\n',
        encoding="utf-8",
    )
    with pytest.raises(ModuleConfigError) as exc_info:
        read_modules(tmp_path)
    message = str(exc_info.value)
    assert "module 'shared'" in message
    assert "ref 'v1'" in message
    assert "'nested'" in message


def _write_pin(tmp_path: Path, pin_toml: str) -> None:
    """One ref pin of module ``shared`` carrying ``pin_toml`` as its body."""
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n'
        f"refs = {{ v1 = {{ {pin_toml} }} }}\n",
        encoding="utf-8",
    )


def test_filter_defaults_to_none(tmp_path: Path) -> None:
    _write_pin(tmp_path, 'ref = "v1"')
    assert read_modules(tmp_path).modules["shared"].refs["v1"].filter is None


@pytest.mark.parametrize(
    "table,expected",
    [
        (
            '{ include = ["docs", "README.md"] }',
            RefFilter(include=("docs", "README.md")),
        ),
        ('{ exclude = ["tests"] }', RefFilter(exclude=("tests",))),
    ],
)
def test_filter_include_or_exclude_parses(
    tmp_path: Path, table: str, expected: RefFilter
) -> None:
    _write_pin(tmp_path, f'ref = "v1", filter = {table}')
    assert read_modules(tmp_path).modules["shared"].refs["v1"].filter == expected


@pytest.mark.parametrize(
    "table",
    [
        '{ include = ["docs"], exclude = ["tests"] }',  # both directions
        "{}",  # neither direction
        "{ include = [] }",  # empty array
        "{ exclude = [] }",  # empty array
        "{ include = [1] }",  # non-string entry
        '{ include = ["ok", ""] }',  # empty entry
        '{ include = "docs" }',  # not an array
        '{ include = ["/docs"] }',  # leading slash
        '{ include = ["C:/docs"] }',  # drive letter
        '{ include = ["../docs"] }',  # .. segment
        '{ exclude = ["docs/../etc"] }',  # .. segment
        '{ include = ["docs"], extra = true }',  # unknown key
        '"docs"',  # not a table
    ],
)
def test_invalid_filter_tables_are_errors_naming_module_and_ref(
    tmp_path: Path, table: str
) -> None:
    _write_pin(tmp_path, f'ref = "v1", filter = {table}')
    with pytest.raises(ModuleConfigError) as exc_info:
        read_modules(tmp_path)
    message = str(exc_info.value)
    assert "module 'shared'" in message
    assert "ref 'v1'" in message


def test_filter_entries_strip_leading_dot_slash_and_trailing_slash(
    tmp_path: Path,
) -> None:
    _write_pin(
        tmp_path,
        'ref = "v1", filter = { include = ["./docs/", "./README.md", "src/lib/"] }',
    )
    assert read_modules(tmp_path).modules["shared"].refs["v1"].filter == RefFilter(
        include=("docs", "README.md", "src/lib")
    )


def test_writer_round_trip_keeps_the_filter_and_drops_the_absent_one(
    tmp_path: Path,
) -> None:
    config_writing.write_entry(
        tmp_path,
        "shared",
        config_writing.ModuleEntry(
            url="https://example.com/shared.git",
            path="vendor/shared",
            refs={
                "filtered": Ref(
                    ref="v1", filter=RefFilter(include=("docs", "README.md"))
                ),
                "plain": Ref(sha="65c1c1f"),
            },
        ),
        use_tool_name=False,
    )
    data = load_toml((tmp_path / "foxy-project.toml").read_text(encoding="utf-8"))
    refs = data["modules"]["shared"]["refs"]
    assert refs["filtered"] == {
        "ref": "v1",
        "filter": {"include": ["docs", "README.md"]},
    }
    assert refs["plain"] == {"sha": "65c1c1f"}
    config = read_modules(tmp_path)
    assert config.modules["shared"].refs["filtered"].filter == RefFilter(
        include=("docs", "README.md")
    )
    assert config.modules["shared"].refs["plain"].filter is None


def test_writer_refuses_a_filter_with_both_directions(tmp_path: Path) -> None:
    with pytest.raises(config_writing.ConfigWritingError, match="exactly one"):
        config_writing.write_entry(
            tmp_path,
            "shared",
            config_writing.ModuleEntry(
                url="https://example.com/shared.git",
                path="vendor/shared",
                refs={
                    "bad": Ref(
                        ref="v1",
                        filter=RefFilter(include=("docs",), exclude=("tests",)),
                    )
                },
            ),
            use_tool_name=False,
        )


def test_writer_round_trip_keeps_false_and_drops_the_default(tmp_path: Path) -> None:
    config_writing.write_entry(
        tmp_path,
        "shared",
        config_writing.ModuleEntry(
            url="https://example.com/shared.git",
            path="vendor/shared",
            refs={"off": Ref(sha="65c1c1f", nested=False), "on": Ref(ref="v1")},
        ),
        use_tool_name=False,
    )
    data = load_toml((tmp_path / "foxy-project.toml").read_text(encoding="utf-8"))
    refs = data["modules"]["shared"]["refs"]
    assert refs["off"] == {"sha": "65c1c1f", "nested": False}
    assert refs["on"] == {"ref": "v1"}
    config = read_modules(tmp_path)
    assert config.modules["shared"].refs["off"].nested is False
    assert config.modules["shared"].refs["on"].nested is True


@pytest.mark.parametrize("legacy", ["ref", "sha"])
def test_old_top_level_pin_keys_fail_with_the_plain_error(
    tmp_path: Path, legacy: str
) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n'
        f'{legacy} = "v1"\n',
        encoding="utf-8",
    )
    with pytest.raises(ModuleConfigError) as exc_info:
        read_modules(tmp_path)
    assert f"top-level '{legacy}'" in str(exc_info.value)
    assert "migrat" not in str(exc_info.value)


def test_missing_refs_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n',
        encoding="utf-8",
    )
    with pytest.raises(ModuleConfigError, match="'refs' table"):
        read_modules(tmp_path)


def test_empty_refs_table_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n'
        "refs = {}\n",
        encoding="utf-8",
    )
    with pytest.raises(ModuleConfigError, match="at least one ref"):
        read_modules(tmp_path)


def test_refs_not_a_table_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'path = "vendor/shared"\n'
        'refs = "v1"\n',
        encoding="utf-8",
    )
    with pytest.raises(ModuleConfigError, match="'refs' must be a table"):
        read_modules(tmp_path)


def test_missing_url_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        '[modules.shared]\npath = "vendor/shared"\nrefs = { v1 = { ref = "v1" } }\n',
        encoding="utf-8",
    )
    with pytest.raises(ModuleConfigError, match="'url'"):
        read_modules(tmp_path)


def test_missing_path_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "foxy-project.toml").write_text(
        "[modules.shared]\n"
        'url = "https://example.com/shared.git"\n'
        'refs = { v1 = { ref = "v1" } }\n',
        encoding="utf-8",
    )
    with pytest.raises(ModuleConfigError, match="'path'"):
        read_modules(tmp_path)


def test_duplicate_paths_are_an_error(tmp_path: Path) -> None:
    modules: Modules = {
        "first": (
            "https://example.com/first.git",
            "vendor/same",
            {"v1": ("ref", "v1")},
        ),
        "second": (
            "https://example.com/second.git",
            "vendor/same",
            {"v1": ("ref", "v1")},
        ),
    }
    _write_pyproject(tmp_path, modules)
    with pytest.raises(ModuleConfigError, match="share the same path"):
        read_modules(tmp_path)


def test_path_resolves_relative_to_project_root(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    _write_pyproject(root, SHARED)
    config = read_modules(root)
    assert config.modules["shared"].path == root / "vendor" / "shared"


def test_absolute_path_is_kept_as_is(tmp_path: Path) -> None:
    absolute = tmp_path / "elsewhere"
    modules: Modules = {
        "shared": (
            "https://example.com/shared.git",
            str(absolute),
            {"v1": ("ref", "v1")},
        )
    }
    _write_pyproject(tmp_path, modules)
    assert read_modules(tmp_path).modules["shared"].path == absolute


def test_lock_round_trips(tmp_path: Path) -> None:
    lock = Lock(
        shas={
            ("zeta", "b"): "3" * 40,
            ("alpha", "z"): "2" * 40,
            ("alpha", "a"): "1" * 40,
        }
    )
    write_lock(lock, tmp_path)
    assert read_lock(tmp_path) == lock


def test_lock_write_is_deterministic_sorted_toml(tmp_path: Path) -> None:
    sha_alpha_a = "1" * 40
    sha_alpha_z = "2" * 40
    sha_zeta_b = "3" * 40
    lock = Lock(
        shas={
            ("zeta", "b"): sha_zeta_b,
            ("alpha", "z"): sha_alpha_z,
            ("alpha", "a"): sha_alpha_a,
        }
    )
    path = write_lock(lock, tmp_path)
    text = path.read_text(encoding="utf-8")
    assert text == (
        "# This file is generated by `foxy-project module lock`.\n"
        "# Do not edit: it is rewritten from the project configuration.\n"
        "\n"
        "[modules.alpha.a]\n"
        f'sha = "{sha_alpha_a}"\n'
        "\n"
        "[modules.alpha.z]\n"
        f'sha = "{sha_alpha_z}"\n'
        "\n"
        "[modules.zeta.b]\n"
        f'sha = "{sha_zeta_b}"\n'
    )
    # the emitted file is valid TOML and holds the sha strings
    data = load_toml(text)
    assert data["modules"]["alpha"]["a"]["sha"] == "1" * 40
    assert data["modules"]["zeta"]["b"]["sha"] == "3" * 40


def test_old_lock_shape_fails_with_the_plain_error(tmp_path: Path) -> None:
    (tmp_path / LOCK_FILE).write_text(
        '[modules.shared]\nsha = "abc123"\n', encoding="utf-8"
    )
    with pytest.raises(ModuleConfigError) as exc_info:
        read_lock(tmp_path)
    assert "migrat" not in str(exc_info.value)


def test_lock_entry_missing_sha_is_an_error(tmp_path: Path) -> None:
    (tmp_path / LOCK_FILE).write_text(
        '[modules.alpha.v1]\nref = "v1"\n', encoding="utf-8"
    )
    with pytest.raises(ModuleConfigError, match="'sha'"):
        read_lock(tmp_path)


def test_malformed_lock_raises_a_config_error(tmp_path: Path) -> None:
    (tmp_path / LOCK_FILE).write_text("[modules.alpha.v1\nsha = ", encoding="utf-8")
    with pytest.raises(ModuleConfigError, match="not valid TOML"):
        read_lock(tmp_path)


def test_missing_lock_reads_as_empty(tmp_path: Path) -> None:
    assert read_lock(tmp_path) == Lock()
