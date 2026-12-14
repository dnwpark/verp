import os
from pathlib import Path

import pytest

from verp import focus, runner
from verp.db import AgentInfo, AgentStatus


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


def _stub_focus(monkeypatch: pytest.MonkeyPatch, tty: str) -> list[str]:
    focused: list[str] = []
    monkeypatch.setattr(focus, "pid_to_tty", lambda pid: tty)

    def focus_by_tty(tty: str, terminal: object = None) -> bool:
        focused.append(tty)
        return True

    monkeypatch.setattr(focus, "focus_by_tty", focus_by_tty)
    return focused


def test_focus_agent_outside_tmux(
    tmux: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    focused = _stub_focus(monkeypatch, "/dev/ttys001")
    assert runner.focus_agent(_agent()) is None
    assert focused == ["/dev/ttys001"]


def test_focus_agent_in_tmux_with_a_terminal(
    tmux: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmux / "clients").write_text("100 /dev/ttys008\n300 /dev/ttys009\n")
    focused = _stub_focus(monkeypatch, "/dev/ttys005")
    assert runner.focus_agent(_agent()) is None
    # The most recently active terminal is focused, on the member's window.
    assert focused == ["/dev/ttys009"]
    calls = (tmux / "tmux.log").read_text().splitlines()
    assert "-L verp select-window -t verp-platform:2" in calls


def test_focus_agent_in_tmux_without_a_terminal(
    tmux: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    focused = _stub_focus(monkeypatch, "/dev/ttys005")
    assert runner.focus_agent(_agent()) == (
        "not open in a terminal: tmux -L verp attach -t verp-platform:2"
    )
    assert focused == []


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
