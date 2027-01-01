# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Unit tests for the git progress parser and the streaming git runner."""

from __future__ import annotations

import io
import subprocess

from pathlib import Path

import pytest

from foxy_project.modules import workspace
from foxy_project.modules.progress import GitFrameParser


# Recorded frame shapes. The oxc website clone emitted 411 frames in the
# first shape: remote enumeration lines, Receiving objects, and Resolving
# deltas frames. The worktree add emitted Updating files frames on piped
# stderr with no flag. A local clone emitted only the Cloning into and
# done frames, with and without --progress.

OXC_CLONE_STDERR = (
    "Cloning into bare repository 'cache/modules/website.git'...\r"
    "remote: Enumerating objects: 4118, done.\r"
    "remote: Counting objects: 100% (812/812), done.\r"
    "remote: Compressing objects: 100% (500/500), done.\r"
    "remote: Total 4118 (delta 900), reused 4000 (delta 800), pack-reused 3000\r"
    "Receiving objects:   5% (206/4118), 1.1 MiB | 2.0 MiB/s\r"
    "Receiving objects:  50% (2059/4118), 3.4 MiB | 1.8 MiB/s\r"
    "Receiving objects: 100% (4118/4118), 6.2 MiB | 1.2 MiB/s, done.\r"
    "Resolving deltas:   5% (45/900)\r"
    "Resolving deltas:  50% (450/900)\r"
    "Resolving deltas: 100% (900/900), done.\n"
)

WORKTREE_ADD_STDERR = (
    "Preparing worktree (detached HEAD fb4a9d8)\n"
    "Updating files:   9% (270/3000)\r"
    "Updating files:  50% (1500/3000)\r"
    "Updating files: 100% (3000/3000), done.\n"
)

LOCAL_CLONE_STDERR = "Cloning into bare repository 'remote.git'...\ndone.\n"


def test_oxc_clone_sequence_yields_one_frame_per_update() -> None:
    parser = GitFrameParser()
    frames = parser.feed(OXC_CLONE_STDERR)
    assert frames[0] == (
        "cloning",
        "Cloning into bare repository 'cache/modules/website.git'...",
    )
    assert len([frame for frame in frames if frame[0] == "remote"]) == 4
    assert len([frame for frame in frames if frame[0] == "receiving"]) == 3
    assert frames[-1] == ("resolving", "Resolving deltas: 100% (900/900), done.")


def test_parser_keeps_the_latest_frame_per_step() -> None:
    parser = GitFrameParser()
    parser.feed(OXC_CLONE_STDERR)
    assert parser.latest["remote"] == (
        "remote",
        "remote: Total 4118 (delta 900), reused 4000 (delta 800), pack-reused 3000",
    )
    assert parser.latest["receiving"] == (
        "receiving",
        "Receiving objects: 100% (4118/4118), 6.2 MiB | 1.2 MiB/s, done.",
    )
    assert parser.latest["resolving"] == (
        "resolving",
        "Resolving deltas: 100% (900/900), done.",
    )
    assert "updating-files" not in parser.latest


def test_worktree_add_frames_pass_the_unknown_line_and_keep_the_latest() -> None:
    parser = GitFrameParser()
    frames = parser.feed(WORKTREE_ADD_STDERR)
    assert frames[0] == ("unknown", "Preparing worktree (detached HEAD fb4a9d8)")
    assert [frame for frame in frames if frame[0] == "updating-files"] == [
        ("updating-files", "Updating files:   9% (270/3000)"),
        ("updating-files", "Updating files:  50% (1500/3000)"),
        ("updating-files", "Updating files: 100% (3000/3000), done."),
    ]
    assert parser.latest["updating-files"] == (
        "updating-files",
        "Updating files: 100% (3000/3000), done.",
    )


def test_local_clone_yields_the_cloning_and_done_frames() -> None:
    parser = GitFrameParser()
    frames = parser.feed(LOCAL_CLONE_STDERR)
    assert frames[0][0] == "cloning"
    assert frames[0][1].startswith("Cloning into bare repository")
    assert frames[-1] == ("done", "done.")


def test_a_chunk_splitting_a_frame_buffers_until_the_frame_completes() -> None:
    parser = GitFrameParser()
    assert parser.feed("Receiving objects: 5") == []
    assert parser.feed("0% (617/1234), 3.4 MiB | 1.8 MiB/s\r") == [
        ("receiving", "Receiving objects: 50% (617/1234), 3.4 MiB | 1.8 MiB/s")
    ]


def test_flush_emits_a_frame_left_incomplete_at_the_end_of_the_stream() -> None:
    parser = GitFrameParser()
    parser.feed("Receiving objects: 99% (1222/1234)")
    assert parser.flush() == [("receiving", "Receiving objects: 99% (1222/1234)")]
    assert parser.flush() == []


def test_unknown_frames_pass_through_with_their_raw_text() -> None:
    parser = GitFrameParser()
    frames = parser.feed(
        "fatal: repository 'https://example.com/x.git' not found\n"
        "warning: something else\n"
    )
    assert frames == [
        ("unknown", "fatal: repository 'https://example.com/x.git' not found"),
        ("unknown", "warning: something else"),
    ]


def _git(args: list[str], cwd: Path) -> None:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture
def bare_remote(tmp_path: Path) -> Path:
    """A bare remote repository with one commit, as a clone source."""
    work = tmp_path / "work"
    work.mkdir()
    _git(["init", "-q"], work)
    _git(["config", "user.name", "John Doe"], work)
    _git(["config", "user.email", "john.doe@email"], work)
    _git(["config", "commit.gpgsign", "false"], work)
    (work / "file.txt").write_text("one", encoding="utf-8")
    _git(["add", "file.txt"], work)
    _git(["commit", "-qm", "feat: first"], work)
    bare = tmp_path / "remote.git"
    _git(["clone", "--bare", "--quiet", str(work), str(bare)], tmp_path)
    return bare


def test_the_streaming_runner_forwards_frames_and_captures_the_result(
    bare_remote: Path, tmp_path: Path
) -> None:
    dest = tmp_path / "clone.git"
    frames: list[tuple[str, str]] = []
    result = workspace._run_streaming(
        [
            "clone",
            "--bare",
            "--no-checkout",
            "--progress",
            str(bare_remote),
            str(dest),
        ],
        cwd=tmp_path,
        on_frame=lambda step, detail: frames.append((step, detail)),
    )
    assert result.returncode == 0
    assert dest.is_dir()
    steps = [step for step, _ in frames]
    assert "cloning" in steps
    assert "done" in steps
    # the result carries the real returncode and stderr, so _check keeps working
    assert "Cloning into" in result.stderr
    workspace._check(result, "could not clone")


def test_the_streaming_runner_reports_a_failed_clone_for_check(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing.git"
    result = workspace._run_streaming(
        ["clone", "--bare", "--no-checkout", str(missing), str(tmp_path / "dest")],
        cwd=tmp_path,
    )
    assert result.returncode != 0
    # git's failure wording varies by platform and path shape; the real
    # stderr reaches _check either way
    assert str(missing) in result.stderr
    with pytest.raises(workspace.WorkspaceError) as exc_info:
        workspace._check(result, "could not clone")
    assert "could not clone" in str(exc_info.value)
    assert str(missing) in str(exc_info.value)


def test_git_calls_get_the_english_locale_and_no_credential_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured["env"] = kwargs.get("env")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(workspace.subprocess, "run", fake_run)
    workspace._run(["status"], cwd=tmp_path)
    env = captured["env"]
    assert isinstance(env, dict)
    assert env["LC_ALL"] == "C"
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_the_streaming_runner_gets_the_git_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    class FakeProcess:
        returncode = 0
        stdout = io.BytesIO(b"")
        stderr = io.BytesIO(b"Cloning into 'x'...\ndone.\n")

        def wait(self) -> int:
            return self.returncode

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        captured["env"] = kwargs.get("env")
        return FakeProcess()

    monkeypatch.setattr(workspace.subprocess, "Popen", fake_popen)
    workspace._run_streaming(["clone"], cwd=tmp_path)
    env = captured["env"]
    assert isinstance(env, dict)
    assert env["LC_ALL"] == "C"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
