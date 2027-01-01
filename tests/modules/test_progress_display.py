# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Unit tests for the live display of foxy-project module sync."""

from __future__ import annotations

import io
import time

import pytest

from rich.console import Console
from rich.console import Group
from rich.text import Text

from foxy_project.modules.progress import SyncDisplay


def _rendered(display: SyncDisplay, console: Console) -> str:
    """The display as the terminal would show it, one print away."""
    console.print(display.render())
    return console.export_text()


def test_the_top_bar_counts_finished_modules_over_the_total() -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["core", "shared", "docs"], console=console, group="default")
    text = _rendered(display, console)
    assert 'sync group "default"' in text
    assert "0/3" in text
    assert "█" not in text
    # a finished module, synced or failed, advances the bar
    display.begin("core")
    display.succeeded()
    text = _rendered(display, console)
    assert "1/3" in text
    assert text.count("█") > 0
    display.begin("docs")
    display.failed("commit abc is unreachable")
    text = _rendered(display, console)
    assert "2/3" in text


def test_a_module_line_shows_the_step_and_the_latest_frame() -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["oxc", "docs"], console=console)
    display.begin("oxc")
    display.step("cloning")
    display.frame("remote", "remote: Counting objects: 45% (394/874)")
    text = _rendered(display, console)
    assert "cloning" in text
    assert "remote: Counting objects: 45% (394/874)" in text
    # a module that has not started yet shows waiting
    assert "docs" in text
    assert "waiting" in text
    # the latest frame wins: the earlier one drops out
    display.frame("receiving", "Receiving objects: 12% (1132/9465), 1.2 MiB/s")
    text = _rendered(display, console)
    assert "Receiving objects: 12% (1132/9465), 1.2 MiB/s" in text
    assert "Counting objects" not in text


def test_a_step_without_frames_shows_the_elapsed_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["docs"], console=console)
    now = {"seconds": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: now["seconds"])
    display.begin("docs")
    display.step("checking out")
    now["seconds"] += 2.5
    text = _rendered(display, console)
    assert "checking out" in text
    assert "2.5s" in text
    # a frame arrives: it wins over the elapsed seconds
    display.frame("updating-files", "Updating files: 50% (1500/3000)")
    text = _rendered(display, console)
    assert "Updating files: 50% (1500/3000)" in text
    assert "2.5s" not in text


def test_a_new_step_resets_the_detail_of_the_module() -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["oxc"], console=console)
    display.begin("oxc")
    display.step("cloning")
    display.frame("receiving", "Receiving objects: 50% (2059/4118)")
    display.step("checking out")
    text = _rendered(display, console)
    assert "checking out" in text
    assert "Receiving objects" not in text


def test_a_failed_module_marks_its_line_red_and_the_run_continues() -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["oxc", "docs"], console=console)
    display.begin("oxc")
    display.failed("commit abc is unreachable")
    # the loop keeps going: the next module still shows ok
    display.begin("docs")
    display.succeeded()
    text = _rendered(display, console)
    assert "FAILED" in text
    assert "commit abc is unreachable" in text
    assert "ok" in text
    # the failed line is red from its indent to its end
    rendered = display.render()
    assert isinstance(rendered, Group)
    failed_line = next(
        child
        for child in rendered.renderables
        if isinstance(child, Text) and "FAILED" in child.plain
    )
    assert failed_line.spans
    covered = 0
    for span in failed_line.spans:
        assert span.style == "red"
        covered += span.end - span.start
    assert covered == len(failed_line.plain)


def test_the_interrupted_state_marks_the_module_line() -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["core", "docs"], console=console)
    display.begin("core")
    display.succeeded()
    display.begin("docs")
    display.interrupted()
    text = _rendered(display, console)
    assert "interrupted" in text
    # an interrupted module is not finished: the bar counts one of two
    assert "1/2" in text


def test_an_empty_module_list_renders_the_bar_without_crashing() -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay([], console=console)
    text = _rendered(display, console)
    assert "0/0" in text


def test_the_bar_falls_back_to_ascii_when_the_encoding_lacks_the_glyphs() -> None:
    class Cp1252File(io.StringIO):
        encoding = "cp1252"

    console = Console(record=True, width=120, file=Cp1252File())
    display = SyncDisplay(["core"], console=console)
    display.begin("core")
    display.succeeded()
    text = _rendered(display, console)
    assert "█" not in text
    assert "[####################]" in text
    assert "1/1" in text


def test_the_display_stays_out_of_the_way_off_a_terminal() -> None:
    console = Console(record=True)
    display = SyncDisplay(["core"], console=console)
    assert display.live is False
    # start and stop are no-ops without a live area
    display.start()
    display.stop()
    assert "core" in _rendered(display, console)
