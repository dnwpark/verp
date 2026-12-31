import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from verp import focus, runner
from verp.db import AgentInfo, AgentStatus, TerminalInfo


def _agent() -> AgentInfo:
    return AgentInfo(
        session_id="s1",
        directory="/w",
        status=AgentStatus.WORKING,
        tool=None,
        updated_at=0,
        verp_pid=123,
    )


@pytest.fixture()
def tmux(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake `tmux -L verp` with one pane on /dev/ttys005 in
    verp-platform:2. Clients attached to it are read from `clients`."""
    log = tmp_path / "tmux.log"
    clients = tmp_path / "clients"
    clients.write_text("")
    script = tmp_path / "tmux"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> "{log}"\n'
        'case "$3" in\n'
        "  list-panes) echo '/dev/ttys005 verp-platform:2' ;;\n"
        f'  list-clients) cat "{clients}" ;;\n'
        "esac\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    return tmp_path


def _stub_focus(
    monkeypatch: pytest.MonkeyPatch, tty: str, unfocusable: set[str] = set()
) -> list[str]:
    """Stub the TTY lookup, the focusers and the openers. Returns what
    happened, eg. `focus /dev/ttys009 ghostty` or `open ghostty <command>`.
    Terminals on the TTYs in `unfocusable` can't be focused."""
    events: list[str] = []
    monkeypatch.setattr(focus, "pid_to_tty", lambda pid: tty)

    def focus_by_tty(tty: str, terminal: TerminalInfo | None = None) -> bool:
        events.append(f"focus {tty} {terminal.app if terminal else None}")
        return tty not in unfocusable

    def open_terminal(
        command: list[str],
        terminal: TerminalInfo | None,
        cwd: str | None = None,
    ) -> bool:
        if terminal is None:
            return False
        events.append(f"open {terminal.app} {' '.join(command)} in {cwd}")
        return True

    # Never write to a real terminal from the tests.
    monkeypatch.setattr(
        runner,
        "_report_directory",
        lambda tty, directory: events.append(f"cwd {tty} {directory}"),
    )
    monkeypatch.setattr(focus, "focus_by_tty", focus_by_tty)
    monkeypatch.setattr(focus, "open_terminal", open_terminal)
    return events


def test_focus_agent_outside_tmux(
    tmux: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = _stub_focus(monkeypatch, "/dev/ttys001")
    assert runner.focus_agent(_agent()) is None
    assert events == ["focus /dev/ttys001 None"]


def test_focus_agent_in_tmux_with_a_terminal(
    tmux: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmux / "clients").write_text(
        "100 verp-platform /dev/ttys008 xterm-256color\n300 verp-platform /dev/ttys009 xterm-ghostty\n"
    )
    events = _stub_focus(monkeypatch, "/dev/ttys005")
    assert runner.focus_agent(_agent()) is None
    # The most recently active terminal is focused, on the member's window,
    # and tmux's terminfo name says which terminal app it is.
    # It's told the agent's directory, for new tabs and splits.
    assert events == ["focus /dev/ttys009 ghostty", "cwd /dev/ttys009 /w"]
    calls = (tmux / "tmux.log").read_text().splitlines()
    assert "-L verp switch-client -c /dev/ttys009 -t verp-platform:2" in calls


def test_focus_agent_in_tmux_without_a_terminal(
    tmux: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = _stub_focus(monkeypatch, "/dev/ttys005")
    assert runner.focus_agent(_agent()) == (
        "not open in a terminal: tmux -L verp attach -t verp-platform:2"
    )
    assert events == []

    # With a terminal app that verp can open windows in, it opens one, and
    # tells it the agent's directory once it has attached.
    monkeypatch.setattr(runner, "_ATTACH_WAIT", 5.0)
    ghostty = TerminalInfo(app="ghostty", data={})
    assert runner.focus_agent(_agent(), opener=ghostty) is None
    assert len(events) == 1
    assert events[0].startswith("open ghostty env -u TMUX ")
    (tmux / "clients").write_text(
        "100 verp-platform /dev/ttys010 xterm-ghostty\n"
    )
    for _ in range(50):
        if len(events) == 2:
            break
        time.sleep(0.1)
    assert events[1] == "cwd /dev/ttys010 /w"
    # It starts in the agent's directory.
    assert events[0].endswith(" -L verp attach -t verp-platform:2 in /w")


def test_tmux_focuser_switches_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from verp.focus._focusers._tmux import TmuxFocuser

    log = tmp_path / "tmux.log"
    script = tmp_path / "tmux"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> "{log}"\n'
        '[ "$1" = list-panes ] && echo "/dev/ttys004 %7"\n'
        "exit 0\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    assert TmuxFocuser().focus("/dev/ttys004")
    assert log.read_text().splitlines()[1:] == [
        "select-window -t %7",
        "select-pane -t %7",
    ]
    assert not TmuxFocuser().focus("/dev/ttys999")


def test_ghostty_spawner(monkeypatch: pytest.MonkeyPatch) -> None:
    from verp.focus._spawners._ghostty import GhosttySpawner

    calls: list[list[str]] = []

    def run(
        argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert not GhosttySpawner(TerminalInfo(app="kitty", data={})).available()
    spawner = GhosttySpawner(TerminalInfo(app="ghostty", data={}))
    assert spawner.available()
    assert spawner.open(["tmux", "attach", "-t", "a b"])
    assert calls[0][0] == "osascript"
    assert "new window with configuration" in calls[0][2]
    # The command is one shell-quoted argument.
    assert calls[0][3] == "tmux attach -t 'a b'"
    assert calls[0][4] == ""
    assert spawner.open(["tmux"], "/w/x")
    assert calls[1][4] == "/w/x"


def test_report_directory(tmp_path: Path) -> None:
    import socket

    tty = tmp_path / "tty"
    tty.write_text("")
    runner._report_directory(str(tty), "/w/a b")
    host = socket.gethostname()
    assert tty.read_text() == f"\x1b]7;file://{host}/w/a%20b\x1b\\"
    # A TTY that's gone is ignored.
    runner._report_directory(str(tmp_path / "missing" / "tty"), "/w")


def test_focus_agent_skips_clients_without_a_window(
    tmux: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A client can outlive its terminal window. The next one is tried, and
    # if none can be focused, a new window is opened.
    (tmux / "clients").write_text(
        "100 verp-platform /dev/ttys008 xterm-ghostty\n300 verp-platform /dev/ttys009 xterm-ghostty\n"
    )
    events = _stub_focus(monkeypatch, "/dev/ttys005", {"/dev/ttys009"})
    assert runner.focus_agent(_agent()) is None
    assert events == [
        "focus /dev/ttys009 ghostty",
        "focus /dev/ttys008 ghostty",
        "cwd /dev/ttys008 /w",
    ]

    events = _stub_focus(
        monkeypatch, "/dev/ttys005", {"/dev/ttys008", "/dev/ttys009"}
    )
    monkeypatch.setattr(runner, "_ATTACH_WAIT", 5.0)
    ghostty = TerminalInfo(app="ghostty", data={})
    assert runner.focus_agent(_agent(), opener=ghostty) is None
    assert events[2].startswith("open ghostty env -u TMUX ")
    # The directory goes to the new window's client, not the stale ones.
    (tmux / "clients").write_text(
        "100 verp-platform /dev/ttys008 xterm-ghostty\n300 verp-platform /dev/ttys009 xterm-ghostty\n"
        "50 verp-platform /dev/ttys010 xterm-ghostty\n"
    )
    for _ in range(50):
        if len(events) == 4:
            break
        time.sleep(0.1)
    assert events[3] == "cwd /dev/ttys010 /w"


def test_terminal_focuser_reports_whether_it_found_the_tab(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from verp.focus._focusers import _macos

    answer = "missing"

    def run(
        argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, stdout=f"{answer}\n")

    monkeypatch.setattr(subprocess, "run", run)
    # The script succeeds either way, so only its answer counts.
    assert not _macos._focus_via_osascript("/dev/ttys009")
    answer = "found"
    assert _macos._focus_via_osascript("/dev/ttys009")


def test_focus_agent_switches_a_terminal_from_another_team(
    tmux: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A terminal on the agent's own team is preferred, even if another
    # team's terminal was used more recently.
    (tmux / "clients").write_text(
        "100 verp-platform /dev/ttys008 xterm-ghostty\n"
        "300 verp-infra /dev/ttys009 xterm-ghostty\n"
    )
    events = _stub_focus(monkeypatch, "/dev/ttys005")
    assert runner.focus_agent(_agent()) is None
    assert events == ["focus /dev/ttys008 ghostty", "cwd /dev/ttys008 /w"]

    # Without one, another team's terminal is switched to the agent's window
    # instead of opening a new one.
    (tmux / "clients").write_text("300 verp-infra /dev/ttys009 xterm-ghostty\n")
    events = _stub_focus(monkeypatch, "/dev/ttys005")
    assert runner.focus_agent(_agent()) is None
    assert events == ["focus /dev/ttys009 ghostty", "cwd /dev/ttys009 /w"]
    calls = (tmux / "tmux.log").read_text().splitlines()
    assert (
        calls[-1] == "-L verp switch-client -c /dev/ttys009 -t verp-platform:2"
    )
