# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Parse the git progress frames and render the module sync display.

Git writes one progress frame per update on stderr. A frame the next
update overwrites ends with a carriage return; the frame that closes a
phase ends with a newline. Every frame is a full snapshot, so no frame
ever accumulates across frames. ``GitFrameParser`` turns the chunks of
stderr into ``(step, detail)`` pairs: a step from the known vocabulary
below, or ``unknown`` with the raw frame text for anything else.

``SyncDisplay`` renders a sync run: a top bar of finished modules over
the total, one line per module with the state word and the latest frame,
and an inline red mark on failure. After the live area ends it prints an
end summary with per-module and per-step timings. Off a terminal the
live display stays out of the way and the caller keeps the plain
``synced`` echo; the summary still prints.
"""

from __future__ import annotations

import re
import time

from typing import TYPE_CHECKING

from rich.console import Console
from rich.console import Group
from rich.live import Live
from rich.text import Text


if TYPE_CHECKING:
    from collections.abc import Sequence


type Frame = tuple[str, str]

UNKNOWN_STEP = "unknown"

_FRAME_BREAK_RE = re.compile(r"[\r\n]")

_STEP_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^Cloning into\b"), "cloning"),
    (re.compile(r"^remote:"), "remote"),
    (re.compile(r"^Receiving objects:"), "receiving"),
    (re.compile(r"^Resolving deltas:"), "resolving"),
    (re.compile(r"^Updating files:"), "updating-files"),
    (re.compile(r"^done\.?$"), "done"),
)


class GitFrameParser:
    """
    Turn the stderr text of a git command into ``(step, detail)`` frames.

    Feed the chunks in arrival order: a chunk may split a frame anywhere,
    so ``feed`` returns only the frames the chunk completes and keeps the
    rest buffered until the next chunk or ``flush``. The detail is the
    frame text, stripped. Every classified frame updates ``latest``, the
    latest frame of its step, which the display shows while the command
    runs.
    """

    def __init__(self) -> None:
        self._buffer = ""
        self.latest: dict[str, Frame] = {}

    def feed(self, chunk: str) -> list[Frame]:
        """The frames ``chunk`` completes, in arrival order."""
        self._buffer += chunk
        frames: list[Frame] = []
        while (found := _FRAME_BREAK_RE.search(self._buffer)) is not None:
            line = self._buffer[: found.start()]
            self._buffer = self._buffer[found.end() :]
            frame = self._classify(line)
            if frame is not None:
                frames.append(frame)
        return frames

    def flush(self) -> list[Frame]:
        """The frame left in the buffer at the end of the stream, if any."""
        line = self._buffer
        self._buffer = ""
        frame = self._classify(line)
        return [frame] if frame is not None else []

    def _classify(self, line: str) -> Frame | None:
        text = line.strip()
        if not text:
            return None
        for pattern, step in _STEP_PATTERNS:
            if pattern.match(text):
                frame = (step, text)
                self.latest[step] = frame
                return frame
        frame = (UNKNOWN_STEP, text)
        self.latest[UNKNOWN_STEP] = frame
        return frame


WAITING = "waiting"
OK = "ok"
FAILED = "FAILED"
INTERRUPTED = "interrupted"

# The styles of the state words; step words stay unstyled.
_STATE_STYLES: dict[str, str] = {
    WAITING: "dim",
    OK: "green",
    FAILED: "red",
    INTERRUPTED: "yellow",
}

# The finished states the top bar counts; a step word or waiting is not done.
_FINISHED_STATES = (OK, FAILED)

_BAR_WIDTH = 20

# The per-step times the end summary names, in run order.
_STEP_ORDER = ("cache", "fetch", "worktree", "submodules", "nested")

# The display step word to the timer step name.
_STEP_NAME_BY_WORD = {
    "cloning": "cache",
    "fetching": "fetch",
    "checking out": "worktree",
    "submodules": "submodules",
    "nested": "nested",
}


class StepTimer:
    """Per-module, per-step seconds for a sync run.

    The sync loop calls ``start_module`` when it begins a module and
    ``start_step`` for every phase it enters; ``end_module`` closes the
    last open step and records the module total. The timer never raises:
    an unbalanced call is a no-op, so a failure path cannot mask the real
    error.
    """

    def __init__(self) -> None:
        self._module_started: dict[str, float] = {}
        self._current_step: dict[str, str] = {}
        self._step_started: dict[str, dict[str, float]] = {}
        self._step_times: dict[str, dict[str, float]] = {}
        self._module_times: dict[str, float] = {}

    def start_module(self, name: str) -> None:
        """Start timing the module named ``name``."""
        self._module_started[name] = time.monotonic()

    def start_step(self, name: str, step: str) -> None:
        """Close the previous step of ``name`` and start ``step``."""
        self._end_step(name)
        self._current_step[name] = step
        self._step_started.setdefault(name, {})[step] = time.monotonic()

    def end_module(self, name: str) -> None:
        """Close the last open step of ``name`` and record the module total."""
        self._end_step(name)
        started = self._module_started.pop(name, None)
        if started is not None:
            self._module_times[name] = time.monotonic() - started

    def _end_step(self, name: str) -> None:
        current = self._current_step.pop(name, None)
        if current is None:
            return
        started = self._step_started.get(name, {}).pop(current, None)
        if started is not None:
            self._step_times.setdefault(name, {})[current] = time.monotonic() - started

    def module_time(self, name: str) -> float | None:
        """The recorded total of ``name``, None when it never ended."""
        return self._module_times.get(name)

    def step_times(self, name: str) -> dict[str, float]:
        """The recorded per-step seconds of ``name``, empty when none."""
        return dict(self._step_times.get(name, {}))


def _bar_glyphs(console: Console) -> tuple[str, str]:
    """The two bar characters, or ASCII ones when the console encoding
    cannot represent them, as a legacy Windows console does.
    """
    encoding = getattr(console.file, "encoding", None) or "utf-8"
    # The tuple lives in a variable: the pinned ruff formatter rewrites a
    # parenthesized except tuple into invalid syntax.
    errors = (UnicodeEncodeError, LookupError)
    try:
        "█".encode(encoding)
        "░".encode(encoding)
    except errors:
        return ("#", ".")
    return ("█", "░")


class SyncDisplay:
    """
    The live display of ``foxy-project module sync``.

    A top bar counts the finished modules over the total. One line per
    module shows the name, the state word — ``waiting``, the current step
    word, ``ok``, ``FAILED``, or ``interrupted`` — and the detail: the
    latest git frame of the current step, or the elapsed seconds while the
    step emits none. A failed module marks its line red at once, and the
    run keeps going.

    ``begin`` names the module the ``step``, ``frame``, ``succeeded``,
    ``failed``, and ``interrupted`` calls report on; the sync loop reports
    one module at a time, so it calls ``begin`` before each one.

    The display lives on a terminal only: when ``Console.is_terminal`` is
    false, ``live`` is false, no live area starts, and the caller keeps
    the plain per-module ``synced <name> (<ref>)`` echo.
    """

    def __init__(
        self,
        modules: Sequence[str],
        *,
        group: str | None = None,
        console: Console | None = None,
    ) -> None:
        self._console = Console() if console is None else console
        self._live = self._console.is_terminal
        self._group = group
        self._modules = list(modules)
        self._active: str | None = None
        self._states: dict[str, str] = {name: WAITING for name in self._modules}
        self._frames: dict[str, str] = {}
        self._step_started: dict[str, float] = {}
        self._failures: dict[str, str] = {}
        self._timer = StepTimer()
        self._glyphs = _bar_glyphs(self._console)
        self._live_area: Live | None = None

    @property
    def live(self) -> bool:
        """True when the display renders on a terminal."""
        return self._live

    def start(self) -> None:
        """Start the live area on a terminal; a no-op off one."""
        if not self._live:
            return
        self._live_area = Live(
            self.render(),
            console=self._console,
            transient=True,
            refresh_per_second=8,
        )
        self._live_area.start()

    def stop(self) -> None:
        """Stop the live area and clear it from the screen."""
        if self._live_area is not None:
            self._live_area.stop()
            self._live_area = None

    def begin(self, name: str) -> None:
        """Make ``name`` the module the step and frame calls report on."""
        self._active = name
        self._timer.start_module(name)

    def step(self, word: str) -> None:
        """The active module moves to ``word``, a step word; the detail resets."""
        if self._active is None:
            return
        self._states[self._active] = word
        self._frames.pop(self._active, None)
        self._step_started[self._active] = time.monotonic()
        step_name = _STEP_NAME_BY_WORD.get(word)
        if step_name is not None:
            self._timer.start_step(self._active, step_name)
        self._refresh()

    def frame(self, step: str, detail: str) -> None:
        """Record the latest git frame of the active module.

        The parser's ``step`` goes unused: the display's step word comes
        from ``SyncDisplay.step``, and the detail is the frame text alone.
        """
        if self._active is None:
            return
        self._frames[self._active] = detail
        self._refresh()

    def succeeded(self) -> None:
        """The active module finished at its locked sha."""
        if self._active is None:
            return
        self._states[self._active] = OK
        self._frames.pop(self._active, None)
        self._step_started.pop(self._active, None)
        self._timer.end_module(self._active)
        self._refresh()

    def failed(self, message: str) -> None:
        """The active module failed; its line turns red with ``message``."""
        if self._active is None:
            return
        self._states[self._active] = FAILED
        self._failures[self._active] = message
        self._frames.pop(self._active, None)
        self._step_started.pop(self._active, None)
        self._timer.end_module(self._active)
        self._refresh()

    def interrupted(self) -> None:
        """The active module was interrupted mid-run."""
        if self._active is None:
            return
        self._states[self._active] = INTERRUPTED
        self._frames.pop(self._active, None)
        self._step_started.pop(self._active, None)
        self._timer.end_module(self._active)
        self._refresh()

    def render(self) -> Group:
        """The whole display: the top bar, then one line per module."""
        lines: list[Text] = [self._header()]
        if self._modules:
            name_width = max(len(name) for name in self._modules)
            state_width = max(len(self._states[name]) for name in self._modules)
            for name in self._modules:
                lines.append(self._module_line(name, name_width, state_width))
        return Group(*lines)

    def _refresh(self) -> None:
        if self._live_area is not None:
            self._live_area.update(self.render())

    def _header(self) -> Text:
        total = len(self._modules)
        done = sum(
            1 for name in self._modules if self._states[name] in _FINISHED_STATES
        )
        filled = round(_BAR_WIDTH * done / total) if total else 0
        filled_glyph, empty_glyph = self._glyphs
        bar = filled_glyph * filled + empty_glyph * (_BAR_WIDTH - filled)
        label = "sync" if self._group is None else f'sync group "{self._group}"'
        return Text(f"{label}  [{bar}]  {done}/{total}", style="bold")

    def _module_line(self, name: str, name_width: int, state_width: int) -> Text:
        state = self._states[name]
        line = Text()
        if state == FAILED:
            line.append("  ", style="red")
            line.append(name.ljust(name_width), style="red")
            line.append("  ", style="red")
            line.append(state.ljust(state_width), style="red")
            line.append("  ", style="red")
            line.append(self._failures.get(name, ""), style="red")
            return line
        line.append("  ")
        line.append(name.ljust(name_width))
        line.append("  ")
        line.append(state.ljust(state_width), style=_STATE_STYLES.get(state))
        detail = self._detail(name)
        if detail:
            line.append("  ")
            line.append(detail)
        return line

    def _detail(self, name: str) -> str:
        """The detail of a module in a step state: the latest frame, or the
        elapsed seconds while the step emits none. A settled state has none.
        """
        if self._states[name] in _STATE_STYLES:
            return ""
        frame = self._frames.get(name)
        if frame is not None:
            return frame
        started = self._step_started.get(name)
        if started is None:
            return ""
        return f"{time.monotonic() - started:.1f}s"

    def summary(
        self, *, interrupted: str | None = None, include_step_times: bool = True
    ) -> Group:
        """The end summary: one line per processed module, then failure detail.

        The listed modules are the ones whose state is not ``waiting``: in a
        clean or failed run that is every module, and in an interrupted run it
        is the finished modules plus the interrupted one. The header counts
        the finished modules (``ok`` and ``FAILED``) over the total.

        ``include_step_times`` controls the per-step timing column: a terminal
        run sets it so the summary names each step, while the off-terminal and
        interrupted shapes drop it and keep only the module total.
        """
        listed = [name for name in self._modules if self._states[name] != WAITING]
        lines: list[Text] = [self._summary_header(interrupted)]
        if listed:
            name_width = max(len(name) for name in listed)
            state_width = max(len(self._states[name]) for name in listed)
            time_width = max(
                (
                    len(f"{self._timer.module_time(name):.1f}s")
                    for name in listed
                    if self._states[name] != INTERRUPTED
                    and self._timer.module_time(name) is not None
                ),
                default=0,
            )
            for name in listed:
                lines.append(
                    self._summary_module_line(
                        name, name_width, state_width, time_width, include_step_times
                    )
                )
        for name in listed:
            if self._states[name] == FAILED:
                lines.append(Text(f"{name}: {self._failures.get(name, '')}"))
        return Group(*lines)

    def print_summary(
        self, *, interrupted: str | None = None, include_step_times: bool = True
    ) -> None:
        """Print the end summary after the live area has stopped."""
        self._console.print(
            self.summary(interrupted=interrupted, include_step_times=include_step_times)
        )

    def _summary_header(self, interrupted: str | None) -> Text:
        total = len(self._modules)
        done = sum(
            1 for name in self._modules if self._states[name] in _FINISHED_STATES
        )
        if interrupted is not None:
            return Text(
                f"sync interrupted after {done} of {total} modules", style="bold"
            )
        synced = sum(1 for name in self._modules if self._states[name] == OK)
        failed = sum(1 for name in self._modules if self._states[name] == FAILED)
        total_time = sum(
            self._timer.module_time(name) or 0.0
            for name in self._modules
            if self._states[name] in _FINISHED_STATES
        )
        return Text(
            f"sync done: {synced} synced, {failed} failed, {total_time:.0f}s total",
            style="bold",
        )

    def _summary_module_line(
        self,
        name: str,
        name_width: int,
        state_width: int,
        time_width: int,
        include_step_times: bool,
    ) -> Text:
        state = self._states[name]
        line = Text()
        line.append("  ")
        line.append(name.ljust(name_width))
        line.append("  ")
        line.append(state.ljust(state_width), style=_STATE_STYLES.get(state))
        if state == INTERRUPTED:
            return line
        total = self._timer.module_time(name)
        if total is not None:
            line.append("  ")
            line.append(f"{total:.1f}s".rjust(time_width))
        if include_step_times:
            steps = self._format_step_times(name)
            if steps:
                line.append("   ")
                line.append(steps)
        return line

    def _format_step_times(self, name: str) -> str:
        times = self._timer.step_times(name)
        parts = [
            f"{step} {times[step]:.1f}s"
            for step in _STEP_ORDER
            if step in times and round(times[step], 1) > 0.0
        ]
        return ", ".join(parts)
