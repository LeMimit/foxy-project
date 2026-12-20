# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from pathlib import Path
from tomllib import loads as load_toml

import pytest

from foxy_project.modules.config import Module
from foxy_project.modules.config import ModuleConfigError
from foxy_project.modules.config import read_modules
from foxy_project.modules.lock import LOCK_FILE
from foxy_project.modules.lock import Lock
from foxy_project.modules.lock import read_lock
from foxy_project.modules.lock import write_lock


def _write_pyproject(tmp_path: Path, modules: dict[str, dict[str, str]]) -> Path:
    lines = ["[tool.foxy-project.modules]"]
    for name, entry in modules.items():
        lines.append(f"\n[tool.foxy-project.modules.{name}]")
        for key, value in entry.items():
            lines.append(f'{key} = "{value.replace(chr(92), "/")}"')
    path = tmp_path / "pyproject.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write_foxy_project_toml(
    tmp_path: Path, modules: dict[str, dict[str, str]]
) -> Path:
    lines = ["[modules]"]
    for name, entry in modules.items():
        lines.append(f"\n[modules.{name}]")
        for key, value in entry.items():
            lines.append(f'{key} = "{value.replace(chr(92), "/")}"')
    path = tmp_path / "foxy-project.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_reads_modules_from_pyproject(tmp_path: Path) -> None:
    _write_pyproject(
        tmp_path,
        {
            "shared": {
                "url": "https://example.com/shared.git",
                "ref": "v1.0.0",
                "path": "vendor/shared",
            }
        },
    )
    modules = read_modules(tmp_path)
    assert list(modules) == ["shared"]
    assert modules["shared"] == Module(
        name="shared",
        url="https://example.com/shared.git",
        ref="v1.0.0",
        sha=None,
        path=tmp_path / "vendor" / "shared",
    )


def test_reads_modules_from_foxy_project_toml(tmp_path: Path) -> None:
    _write_foxy_project_toml(
        tmp_path,
        {
            "shared": {
                "url": "https://example.com/shared.git",
                "sha": "abc123",
                "path": "vendor/shared",
            }
        },
    )
    modules = read_modules(tmp_path)
    assert modules["shared"].sha == "abc123"
    assert modules["shared"].ref is None


def test_no_module_sections_yields_empty(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "x"\n', encoding="utf-8"
    )
    assert read_modules(tmp_path) == {}
    assert read_modules(tmp_path / "nonexistent") == {}


def test_ref_and_sha_together_is_an_error(tmp_path: Path) -> None:
    _write_pyproject(
        tmp_path,
        {
            "shared": {
                "url": "https://example.com/shared.git",
                "ref": "v1",
                "sha": "abc",
                "path": "vendor/shared",
            }
        },
    )
    with pytest.raises(ModuleConfigError, match="exactly one of 'ref' or 'sha'"):
        read_modules(tmp_path)


def test_missing_ref_and_sha_is_an_error(tmp_path: Path) -> None:
    _write_pyproject(
        tmp_path,
        {"shared": {"url": "https://example.com/shared.git", "path": "vendor/shared"}},
    )
    with pytest.raises(ModuleConfigError, match="exactly one of 'ref' or 'sha'"):
        read_modules(tmp_path)


def test_missing_url_is_an_error(tmp_path: Path) -> None:
    _write_pyproject(tmp_path, {"shared": {"ref": "v1", "path": "vendor/shared"}})
    with pytest.raises(ModuleConfigError, match="'url'"):
        read_modules(tmp_path)


def test_missing_path_is_an_error(tmp_path: Path) -> None:
    _write_pyproject(
        tmp_path, {"shared": {"url": "https://example.com/shared.git", "ref": "v1"}}
    )
    with pytest.raises(ModuleConfigError, match="'path'"):
        read_modules(tmp_path)


def test_duplicate_name_across_files_is_an_error(tmp_path: Path) -> None:
    entry = {
        "url": "https://example.com/shared.git",
        "ref": "v1",
        "path": "vendor/shared",
    }
    _write_pyproject(tmp_path, {"shared": entry})
    _write_foxy_project_toml(tmp_path, {"shared": entry})
    with pytest.raises(ModuleConfigError, match="defined in both"):
        read_modules(tmp_path)


def test_duplicate_paths_are_an_error(tmp_path: Path) -> None:
    _write_pyproject(
        tmp_path,
        {
            "first": {
                "url": "https://example.com/first.git",
                "ref": "v1",
                "path": "vendor/same",
            },
            "second": {
                "url": "https://example.com/second.git",
                "ref": "v1",
                "path": "vendor/same",
            },
        },
    )
    with pytest.raises(ModuleConfigError, match="share the same path"):
        read_modules(tmp_path)


def test_path_resolves_relative_to_project_root(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    _write_pyproject(
        root,
        {
            "shared": {
                "url": "https://example.com/shared.git",
                "ref": "v1",
                "path": "vendor/shared",
            }
        },
    )
    assert read_modules(root)["shared"].path == root / "vendor" / "shared"


def test_absolute_path_is_kept_as_is(tmp_path: Path) -> None:
    absolute = tmp_path / "elsewhere"
    _write_pyproject(
        tmp_path,
        {
            "shared": {
                "url": "https://example.com/shared.git",
                "ref": "v1",
                "path": str(absolute),
            }
        },
    )
    assert read_modules(tmp_path)["shared"].path == absolute


def test_lock_round_trips(tmp_path: Path) -> None:
    lock = Lock(shas={"zeta": "3" * 40, "alpha": "1" * 40})
    write_lock(lock, tmp_path)
    assert read_lock(tmp_path) == lock


def test_lock_write_is_deterministic_sorted_toml(tmp_path: Path) -> None:
    sha_alpha = "1" * 40
    sha_zeta = "3" * 40
    lock = Lock(shas={"zeta": sha_zeta, "alpha": sha_alpha})
    path = write_lock(lock, tmp_path)
    text = path.read_text(encoding="utf-8")
    assert text == (
        "# This file is generated by `foxy-project modules lock`.\n"
        "# Do not edit: it is rewritten from the project configuration.\n"
        "\n"
        "[modules.alpha]\n"
        f'sha = "{sha_alpha}"\n'
        "\n"
        "[modules.zeta]\n"
        f'sha = "{sha_zeta}"\n'
    )
    # the emitted file is valid TOML and holds the sha strings
    assert load_toml(text)["modules"]["alpha"]["sha"] == "1" * 40


def test_lock_entry_missing_sha_is_an_error(tmp_path: Path) -> None:
    (tmp_path / LOCK_FILE).write_text('[modules.alpha]\nref = "v1"\n', encoding="utf-8")
    with pytest.raises(ModuleConfigError, match="'sha'"):
        read_lock(tmp_path)


def test_malformed_lock_raises_a_config_error(tmp_path: Path) -> None:
    (tmp_path / LOCK_FILE).write_text("[modules.alpha\nsha = ", encoding="utf-8")
    with pytest.raises(ModuleConfigError, match="not valid TOML"):
        read_lock(tmp_path)


def test_missing_lock_reads_as_empty(tmp_path: Path) -> None:
    assert read_lock(tmp_path) == Lock()
