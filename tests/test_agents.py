import pytest

from tests.conftest import Verp
from verp import pi_terminal
from verp.agent import short_id
from verp.db import AgentInfo, AgentStatus


def _start(verp: Verp, session_id: str) -> None:
    hook = verp(
        "_pi", "hook_session_start", session_id, "/w", "", "startup", "0"
    )
    assert hook.returncode == 0, hook.stderr


def test_short_id_is_the_start() -> None:
    assert short_id("01a25875-f082-7465-8b90-8eee6409f88b") == "01a25875"
    assert short_id("lead") == "lead"


def test_agent_list_shows_short_id(verp: Verp) -> None:
    _start(verp, "01a25875-f082-7465-8b90-8eee6409f88b")
    assert "pi-01a25875" in verp("agent", "list").stdout


def test_agent_clear_refuses_ambiguous_prefix(verp: Verp) -> None:
    _start(verp, "01a25875-f082-7465-8b90-8eee6409f88b")
    _start(verp, "01a25875-f0b1-7000-8000-000000000001")

    result = verp("agent", "clear", "01a25875")
    assert result.returncode == 1
    assert "'01a25875' matches 2 agents" in result.stderr

    result = verp("agent", "clear", "01a25875-f082")
    assert result.returncode == 0
    assert "cleared 01a25875" in result.stdout
    assert verp("agent", "clear", "01a25875").returncode == 0
    assert verp("agent", "clear", "01a25875").returncode == 1


def test_fragment_wildcards_are_literal(verp: Verp) -> None:
    _start(verp, "abc-123")
    for fragment in ["%", "_", "a_c"]:
        assert verp("agent", "clear", fragment).returncode == 1


@pytest.mark.parametrize(
    "args, new",
    [
        ([], True),
        (["fix the bug"], True),
        (["-p", "hi"], True),
        (["--fork", "abc"], True),
        (["--", "--session"], True),
        (["--continue"], False),
        (["-r"], False),
        (["--session", "abc"], False),
        (["--session=abc"], False),
        (["--session-id", "abc"], False),
        (["--no-session"], False),
        (["--help"], False),
        (["install", "npm:x"], False),
    ],
)
def test_starts_new_session(args: list[str], new: bool) -> None:
    assert pi_terminal._starts_new_session(args) is new


def test_new_session_id_avoids_taken_short_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = AgentInfo(
        session_id="aaaaaaaa-live",
        directory="/",
        status=AgentStatus.WORKING,
        tool=None,
        updated_at=0,
    )
    ids = iter(["aaaaaaaa-1111-4111-8111-111111111111", "bbbbbbbb-2222"])
    monkeypatch.setattr(pi_terminal, "get_all_agents", lambda: [agent])
    monkeypatch.setattr(pi_terminal, "all_members", lambda **_: [])
    monkeypatch.setattr(pi_terminal.uuid, "uuid4", lambda: next(ids))
    assert pi_terminal.new_session_id() == "bbbbbbbb-2222"
