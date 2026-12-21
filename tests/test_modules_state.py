# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Unit tests for the local selection state, ``.git/foxy-project/state.toml``."""

from __future__ import annotations

import re

from pathlib import Path

import pytest
import tomlkit

from foxy_project.modules.state import StateError
from foxy_project.modules.state import read_selected_group
from foxy_project.modules.state import state_path
from foxy_project.modules.state import write_selected_group


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A project root that is a git repository, with an empty ``.git`` folder."""
    (tmp_path / ".git").mkdir()
    return tmp_path


def test_state_path_lives_under_git_foxy_project(root: Path) -> None:
    assert state_path(root) == root / ".git" / "foxy-project" / "state.toml"


def test_write_creates_the_folder_and_the_file(root: Path) -> None:
    path = write_selected_group(root, "release")
    assert path == state_path(root)
    assert path.exists()
    document = tomlkit.parse(path.read_text(encoding="utf-8"))
    assert document["modules"]["group"].value == "release"


def test_read_round_trips_the_group(root: Path) -> None:
    assert read_selected_group(root) is None
    write_selected_group(root, "release")
    assert read_selected_group(root) == "release"
    # rewriting replaces the group key, it does not append a second one
    write_selected_group(root, "dev")
    assert read_selected_group(root) == "dev"
    text = state_path(root).read_text(encoding="utf-8")
    assert text.count("group") == 1


def test_missing_file_reads_as_none(root: Path) -> None:
    assert not state_path(root).exists()
    assert read_selected_group(root) is None


def test_missing_modules_table_or_group_key_reads_as_none(root: Path) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True)
    path.write_text("[changelog]\nenabled = true\n", encoding="utf-8")
    assert read_selected_group(root) is None
    path.write_text('[modules]\nowner = "someone"\n', encoding="utf-8")
    assert read_selected_group(root) is None


def test_foreign_subtables_survive_a_write(root: Path) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True)
    path.write_text(
        '[changelog]\nenabled = true\ntemplate = "keep-a-changelog"\n'
        '\n[modules]\nowner = "someone"\n',
        encoding="utf-8",
    )
    write_selected_group(root, "release")
    document = tomlkit.parse(path.read_text(encoding="utf-8"))
    assert document["changelog"]["enabled"] is True
    assert document["changelog"]["template"].value == "keep-a-changelog"
    # the [modules] subtable gains the group key and keeps its other keys
    assert document["modules"]["group"].value == "release"
    assert document["modules"]["owner"].value == "someone"


@pytest.mark.parametrize(
    "content", ["[modules]\ngroup = 42\n", '[modules]\ngroup = ""\n']
)
def test_invalid_group_raises_state_error_naming_the_path(
    root: Path, content: str
) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    with pytest.raises(StateError, match=re.escape(str(path))) as exc_info:
        read_selected_group(root)
    assert "group" in str(exc_info.value)


def test_modules_key_as_a_value_raises_state_error(root: Path) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True)
    path.write_text('modules = "release"\n', encoding="utf-8")
    with pytest.raises(StateError, match=re.escape(str(path))):
        read_selected_group(root)


def test_not_a_git_repository_raises_state_error_naming_the_new_path(
    tmp_path: Path,
) -> None:
    project = tmp_path / "nogit"
    project.mkdir()
    with pytest.raises(StateError, match="not a git repository") as exc_info:
        read_selected_group(project)
    assert ".git/foxy-project/state.toml" in str(exc_info.value)
