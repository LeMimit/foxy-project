# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Unit tests for the end summary of foxy-project module sync."""

from __future__ import annotations

import time

import pytest

from rich.console import Console

from foxy_project.modules.progress import StepTimer
from foxy_project.modules.progress import SyncDisplay


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> dict[str, float]:
    """A monotonic clock the test advances by hand."""
    now = {"seconds": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: now["seconds"])
    return now


def test_summary_shows_per_module_times_and_steps(clock: dict[str, float]) -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["core", "shared"], console=console, group="default")
    display.begin("core")
    display.step("cloning")
    clock["seconds"] += 0.9
    display.step("fetching")
    clock["seconds"] += 0.1
    display.step("checking out")
    clock["seconds"] += 0.2
    display.succeeded()
    display.begin("shared")
    display.step("cloning")
    clock["seconds"] += 0.8
    display.step("checking out")
    clock["seconds"] += 0.3
    display.succeeded()
    display.print_summary()
    text = console.export_text()
    assert "sync done: 2 synced, 0 failed, 2s total" in text
    assert "core" in text
    assert "ok" in text
    assert "1.2s" in text
    assert "cache 0.9s" in text
    assert "fetch 0.1s" in text
    assert "worktree 0.2s" in text
    assert "shared" in text
    assert "1.1s" in text
    assert "cache 0.8s" in text
    assert "worktree 0.3s" in text


def test_summary_prints_failure_detail(clock: dict[str, float]) -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["core", "oxc"], console=console)
    display.begin("core")
    display.step("cloning")
    clock["seconds"] += 0.5
    display.succeeded()
    display.begin("oxc")
    display.step("cloning")
    clock["seconds"] += 8.5
    display.failed("commit abc is unreachable from https://example.com/oxc.git")
    display.print_summary()
    text = console.export_text()
    assert "sync done: 1 synced, 1 failed, 9s total" in text
    assert "FAILED" in text
    assert "oxc: commit abc is unreachable from https://example.com/oxc.git" in text
    assert "core" in text
    assert "ok" in text


def test_interrupted_summary_lists_finished_and_interrupted_modules(
    clock: dict[str, float],
) -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["core", "shared", "docs", "api"], console=console)
    display.begin("core")
    display.step("cloning")
    clock["seconds"] += 1.2
    display.succeeded()
    display.begin("shared")
    display.step("cloning")
    clock["seconds"] += 0.8
    display.succeeded()
    display.begin("docs")
    display.step("cloning")
    clock["seconds"] += 0.5
    display.interrupted()
    # the interrupted shape drops the per-step times, matching the mockup
    display.print_summary(interrupted="docs", include_step_times=False)
    text = console.export_text()
    assert "sync interrupted after 2 of 4 modules" in text
    assert "core" in text
    assert "ok" in text
    assert "1.2s" in text
    assert "shared" in text
    assert "0.8s" in text
    assert "docs" in text
    assert "interrupted" in text
    # the module that never started is not listed
    assert "api" not in text
    # the per-step breakdown is dropped
    assert "cache" not in text
    assert "cloning" not in text


def test_summary_omits_zero_duration_steps(clock: dict[str, float]) -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["core"], console=console)
    display.begin("core")
    display.step("cloning")
    # no time passes: the cache step is 0.0s and must not appear
    display.step("checking out")
    clock["seconds"] += 0.5
    display.succeeded()
    display.print_summary()
    text = console.export_text()
    assert "cache" not in text
    assert "worktree 0.5s" in text


def test_off_terminal_summary_keeps_total_but_drops_step_times(
    clock: dict[str, float],
) -> None:
    console = Console(record=True, width=120)
    display = SyncDisplay(["core", "shared"], console=console)
    display.begin("core")
    display.step("cloning")
    clock["seconds"] += 0.9
    display.step("checking out")
    clock["seconds"] += 0.3
    display.succeeded()
    display.begin("shared")
    display.step("cloning")
    clock["seconds"] += 0.8
    display.succeeded()
    display.print_summary(include_step_times=False)
    text = console.export_text()
    assert "sync done: 2 synced, 0 failed, 2s total" in text
    # the module total stays, the per-step breakdown is gone
    assert "1.2s" in text
    assert "0.8s" in text
    assert "cache" not in text
    assert "worktree" not in text


def test_step_timer_records_module_and_step_times(clock: dict[str, float]) -> None:
    timer = StepTimer()
    timer.start_module("core")
    timer.start_step("core", "cache")
    clock["seconds"] += 0.9
    timer.start_step("core", "fetch")
    clock["seconds"] += 0.1
    timer.start_step("core", "worktree")
    clock["seconds"] += 0.2
    timer.end_module("core")
    assert timer.module_time("core") == pytest.approx(1.2)
    assert timer.step_times("core") == pytest.approx(
        {"cache": 0.9, "fetch": 0.1, "worktree": 0.2}
    )
    # an unbalanced call is a no-op
    timer.end_module("missing")
    assert timer.module_time("missing") is None
