import json
import os
import sqlite3
import subprocess
from pathlib import Path

from tests.conftest import Verp


def _db(verp: Verp) -> sqlite3.Connection:
    work: Path = verp.work  # type: ignore[attr-defined]
    conn = sqlite3.connect(work.parent / "data" / "verp.db")
    conn.row_factory = sqlite3.Row
    return conn


def test_team_new_creates_lead_project_and_member(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    result = verp("team", "new", "platform", "origin")
    assert result.returncode == 0, result.stderr
    assert "created team 'platform' with lead platform/lead" in result.stdout

    lead_dir = work / "platform" / "_"
    where = verp("where", cwd=lead_dir / "origin")
    assert "project:  platform/_" in where.stdout
    assert "branch:   platform/_" in where.stdout

    with _db(verp) as conn:
        team = conn.execute("SELECT * FROM teams").fetchone()
        assert team["name"] == "platform"
        assert team["parent_team_id"] is None
        assert team["root_dir"] == str(work.resolve())
        member = conn.execute("SELECT * FROM members").fetchone()
        assert member["team_id"] == team["id"]
        assert member["name"] == "lead"
        assert member["role"] == "lead"
        assert member["cwd"] == str(lead_dir.resolve())
        assert len(member["session_id"]) == 36


def test_member_projects_sit_beside_lead(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("team", "new", "platform").returncode == 0
    # A member project created from the team folder joins the same tree.
    result = verp("new", "docs", cwd=work / "platform")
    assert result.returncode == 0, result.stderr
    where = verp("where", cwd=work / "platform" / "docs")
    assert "project:  platform/docs" in where.stdout


def test_team_new_with_root(verp: Verp, tmp_path: Path) -> None:
    root = tmp_path / "elsewhere"
    root.mkdir()
    assert verp("team", "new", "platform", "--root", str(root)).returncode == 0
    assert (root / "platform" / "_").is_dir()


def test_team_name_rules(verp: Verp) -> None:
    for bad in ["a/b", "_x", ".."]:
        result = verp("team", "new", bad)
        assert result.returncode == 1
        assert "invalid team name" in result.stderr


def test_team_names_are_unique(verp: Verp, tmp_path: Path) -> None:
    assert verp("team", "new", "platform").returncode == 0
    root = tmp_path / "elsewhere"
    root.mkdir()
    result = verp("team", "new", "platform", "--root", str(root))
    assert result.returncode == 1
    assert "already exists" in result.stderr
    assert not (root / "platform").exists()


def test_team_root_inside_nested_tree(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("new", "hello/world").returncode == 0
    result = verp("team", "new", "platform", cwd=work / "hello")
    assert result.returncode == 1
    assert "use that root" in result.stderr
    assert not (work / "hello" / "platform").exists()


def test_team_list_and_tree(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("team", "list").stdout.strip() == "no teams"
    assert verp("team", "new", "platform").returncode == 0
    assert verp("team", "new", "infra").returncode == 0

    listing = verp("team", "list").stdout.splitlines()
    assert [l.split()[0] for l in listing] == ["infra", "platform"]
    assert "1 member" in listing[0]

    tree = [l for l in verp("team", "tree").stdout.splitlines() if l.strip()]
    root = str(work.resolve())
    assert tree == [
        root,
        "  infra/",
        "    ★ lead  stopped",
        root,
        "  platform/",
        "    ★ lead  stopped",
    ]


def test_one_lead_per_team(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    with _db(verp) as conn:
        try:
            conn.execute(
                "INSERT INTO members (team_id, name, role, session_id, cwd,"
                " created_at) VALUES (1, 'other', 'lead', 'x', '/', 0)"
            )
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("second lead was allowed")


def _lead_session(verp: Verp) -> str:
    with _db(verp) as conn:
        return str(conn.execute("SELECT session_id FROM members").fetchone()[0])


def test_member_follows_new_session(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    old = _lead_session(verp)
    for reason in ["new", "resume", "fork"]:
        new = f"{reason}-session"
        hook = verp("_pi", "hook_session_start", new, "/x", old, reason, "0")
        assert hook.returncode == 0
        assert _lead_session(verp) == new
        old = new


def test_session_start_ignores_reload_and_strangers(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    verp("_pi", "hook_session_start", "other", "/x", lead, "reload", "0")
    verp("_pi", "hook_session_start", "x", "/x", "not-a-member", "new", "0")
    assert _lead_session(verp) == lead


def test_session_start_into_another_members_session(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    assert verp("team", "new", "infra").returncode == 0
    with _db(verp) as conn:
        a, b = [
            str(r[0])
            for r in conn.execute("SELECT session_id FROM members ORDER BY id")
        ]
    hook = verp("_pi", "hook_session_start", b, "/x", a, "resume", "0")
    assert hook.returncode == 0
    with _db(verp) as conn:
        sessions = [
            str(r[0])
            for r in conn.execute("SELECT session_id FROM members ORDER BY id")
        ]
    assert sessions == [a, b]


def test_tree_shows_running_member(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    work: Path = verp.work  # type: ignore[attr-defined]
    lead = _lead_session(verp)
    verp("_pi", "hook_agent_start", lead, str(work / "platform" / "_"), "0")
    tree = verp("team", "tree").stdout
    assert "★ lead  working" in tree
    verp("_pi", "hook_session_end", lead, "0")
    assert "★ lead  stopped" in verp("team", "tree").stdout


def test_session_start_registers_idle_agent(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    verp("_pi", "hook_session_start", lead, "/x", "", "startup", "0")
    assert "★ lead  waiting_prompt" in verp("team", "tree").stdout
    # An existing agent keeps its status.
    verp("_pi", "hook_agent_start", lead, "/x", "1")
    verp("_pi", "hook_session_start", lead, "/x", "", "reload", "2")
    assert "★ lead  working" in verp("team", "tree").stdout


def test_member_resume_errors(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    for address in ["platform/nobody", "nope/lead", "lead"]:
        result = verp("member", "resume", address)
        assert result.returncode == 1
        assert f"no member '{address}'" in result.stderr

    lead = _lead_session(verp)
    verp("_pi", "hook_session_start", lead, "/x", "", "startup", "0")
    result = verp("member", "resume", "platform/lead")
    assert result.returncode == 1
    assert "already running" in result.stderr


def test_member_resume_clears_stale_agent(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    verp("_pi", "hook_session_start", lead, "/x", "", "startup", "0")
    with _db(verp) as conn:
        # A pid that can't be running.
        conn.execute("UPDATE agents SET verp_pid = 999999999")
    work: Path = verp.work  # type: ignore[attr-defined]
    (work / "platform" / "_").rmdir()  # stop before launching pi
    result = verp("member", "resume", "platform/lead")
    assert "no longer exists" in result.stderr
    with _db(verp) as conn:
        assert conn.execute("SELECT count(*) FROM agents").fetchone()[0] == 0


def _start(verp: Verp, session_id: str, *flags: str) -> None:
    hook = verp(
        "_pi",
        "hook_session_start",
        *flags,
        session_id,
        "/w/x",
        "",
        "startup",
        "0",
    )
    assert hook.returncode == 0, hook.stderr


def _members(verp: Verp) -> list[tuple[str, str, str, str]]:
    with _db(verp) as conn:
        return [
            (
                str(r["name"]),
                str(r["role"]),
                str(r["session_id"]),
                str(r["cwd"]),
            )
            for r in conn.execute("SELECT * FROM members ORDER BY id")
        ]


def test_attach_and_detach(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    _start(verp, "abc12345-0000")
    result = verp("team", "attach", "platform", "abc123", "--name", "docs")
    assert result.returncode == 0, result.stderr
    assert "attached abc12345 as platform/docs" in result.stdout
    assert _members(verp)[1] == ("docs", "member", "abc12345-0000", "/w/x")
    assert "docs  waiting_prompt" in verp("team", "tree").stdout

    result = verp("team", "detach", "platform/docs")
    assert result.returncode == 0
    # The member is archived, not deleted.
    with _db(verp) as conn:
        row = conn.execute(
            "SELECT * FROM members WHERE name = 'docs'"
        ).fetchone()
        assert row["archived_at"] is not None
    assert "docs" not in verp("team", "tree").stdout
    assert "1 member" in verp("team", "list").stdout
    state = verp("_pi", "team_state", "abc12345-0000")
    assert state.stdout.strip() == "null"
    assert verp("team", "detach", "platform/docs").returncode == 1

    # The session and the name can both join again.
    assert (
        verp("team", "attach", "platform", "abc", "--name", "docs").returncode
        == 0
    )
    assert len(_members(verp)) == 3
    assert "docs  waiting_prompt" in verp("team", "tree").stdout


def test_archived_member_keeps_its_session(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    _start(verp, "abc-1")
    assert (
        verp("team", "attach", "platform", "abc", "--name", "docs").returncode
        == 0
    )
    assert verp("team", "detach", "platform/docs").returncode == 0
    verp("_pi", "hook_session_start", "new-1", "/x", "abc-1", "new", "0")
    assert _members(verp)[1][2] == "abc-1"


def test_attach_errors(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    _start(verp, "abc-1")
    _start(verp, "eph-1", "--ephemeral")

    def attach(*args: str) -> str:
        result = verp("team", "attach", *args)
        assert result.returncode == 1
        return result.stderr

    assert "no team 'nope'" in attach("nope", "abc", "--name", "x")
    assert "no agent matching 'zzz'" in attach("platform", "zzz", "--name", "x")
    assert "matches 2 agents" in attach("platform", "", "--name", "x")
    assert "isn't saved" in attach("platform", "eph", "--name", "x")
    assert "already exists" in attach("platform", "abc", "--name", "lead")
    assert "invalid member name" in attach("platform", "abc", "--name", "_x")
    lead = _members(verp)[0][2]
    _start(verp, lead)
    assert "already platform/lead" in attach(
        "platform", lead[:8], "--name", "x"
    )


def test_leads_cant_be_detached(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    result = verp("team", "detach", "platform/lead")
    assert result.returncode == 1
    assert "leads can't be detached" in result.stderr
    assert verp("team", "detach", "platform/nobody").returncode == 1


def _write_session(sessions: Path, session_id: str, cwd: str) -> None:
    folder = sessions / "--w-x--"
    folder.mkdir(parents=True, exist_ok=True)
    header = {"type": "session", "version": 3, "id": session_id, "cwd": cwd}
    (folder / f"2026-01-01T00-00-00-000Z_{session_id}.jsonl").write_text(
        json.dumps(header) + "\n"
    )


def test_member_new_from_saved_session(verp: Verp, tmp_path: Path) -> None:
    assert verp("team", "new", "platform").returncode == 0
    sessions = tmp_path / "sessions"
    _write_session(sessions, "0199aaaa-1111", "/w/docs")
    _write_session(sessions, "0199bbbb-2222", "/w/other")
    env = {"PI_CODING_AGENT_SESSION_DIR": str(sessions)}

    def member_new(
        prefix: str, name: str
    ) -> "subprocess.CompletedProcess[str]":
        return verp(
            "member",
            "new",
            "platform",
            "--session",
            prefix,
            "--name",
            name,
            extra_env=env,
        )

    result = member_new("0199aaaa", "docs")
    assert result.returncode == 0, result.stderr
    assert _members(verp)[1] == ("docs", "member", "0199aaaa-1111", "/w/docs")

    assert "matches 2 sessions" in member_new("0199", "x").stderr
    assert "no saved pi session" in member_new("ffff", "x").stderr
    assert "already platform/docs" in member_new("0199aaaa", "x").stderr


def test_attach_refuses_ambiguous_prefix(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    _start(verp, "01a25875-f082-7465-8b90-8eee6409f88b")
    _start(verp, "01a25875-f0b1-7000-8000-000000000001")
    result = verp("team", "attach", "platform", "01a25875", "--name", "x")
    assert "'01a25875' matches 2 agents" in result.stderr
    result = verp("team", "attach", "platform", "01a25875-f082", "--name", "x")
    assert result.returncode == 0, result.stderr
    assert "attached 01a25875 as platform/x" in result.stdout


def test_team_state(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    state = json.loads(verp("_pi", "team_state", lead).stdout)
    assert {k: state[k] for k in ["team", "name", "role"]} == {
        "team": "platform",
        "name": "lead",
        "role": "lead",
    }
    assert "You are the lead of the verp team `platform`" in state["prompt"]
    assert "Never commit or push." in state["prompt"]
    assert "Don't run any other state-modifying git commands" in state["prompt"]
    assert "## Writing briefs" in state["prompt"]
    assert "$" not in state["prompt"]
    assert json.loads(verp("_pi", "team_state", "other").stdout) is None


def test_team_tools_by_role(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    lead = json.loads(verp("_pi", "team_state", _lead_session(verp)).stdout)
    assert lead["tools"] == [
        "team_list",
        "team_status",
        "team_peek",
        "team_send",
        "team_ask",
        "team_history",
        "task_add",
        "task_list",
        "task_close",
        "task_assign",
        "task_get",
        "team_notes_get",
        "team_notes_set",
        "team_resume",
        "team_stop",
        "team_spawn",
        "team_create_subteam",
        "team_retire",
        "team_compact",
        "team_handoff",
    ]
    _start(verp, "abc-1")
    assert (
        verp("team", "attach", "platform", "abc", "--name", "docs").returncode
        == 0
    )
    member = json.loads(verp("_pi", "team_state", "abc-1").stdout)
    assert member["tools"] == ["task_get"]


def test_team_list(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    assert verp("_pi", "team_list", lead).stdout.strip() == (
        "No members yet. The user adds them, eg. with"
        " `/team join platform/<name>` in a pi session, so ask the user when"
        " you need one."
    )

    _start(verp, "abc-1")
    _start(verp, "def-1")
    assert (
        verp("team", "attach", "platform", "abc", "--name", "docs").returncode
        == 0
    )
    assert (
        verp("team", "attach", "platform", "def", "--name", "api").returncode
        == 0
    )
    verp("_pi", "hook_session_end", "def-1", "0")
    assert verp("team", "new", "infra").returncode == 0
    # A subteam's lead is listed; its members and other teams aren't.
    with _db(verp) as conn:
        conn.execute(
            "INSERT INTO teams (name, parent_team_id, root_dir, created_at)"
            " VALUES ('user-auth', 1, '/w', 0)"
        )
        conn.execute(
            "INSERT INTO members (team_id, name, role, session_id, cwd,"
            " created_at) VALUES (3, 'lead', 'lead', 'sub-lead', '/w/ua', 0),"
            " (3, 'ui', 'member', 'sub-ui', '/w/ui', 0)"
        )

    lines = verp("_pi", "team_list", lead).stdout.splitlines()
    assert [l.split()[:2] for l in lines] == [
        ["platform/api", "stopped"],
        ["platform/docs", "waiting_prompt"],
        ["platform/user-auth/lead", "stopped"],
    ]
    assert lines[0].endswith("  /w/x")
    assert "ago" in lines[1]

    assert verp("team", "detach", "platform/api").returncode == 0
    assert "platform/api" not in verp("_pi", "team_list", lead).stdout

    result = verp("_pi", "team_list", "abc-1")
    assert result.returncode == 1
    assert "only available to team leads" in result.stderr
    assert verp("_pi", "team_list", "nobody").returncode == 1


def test_attach_and_detach_nudge_the_agent(verp: Verp) -> None:
    import socket
    import threading

    from verp.paths import agent_socket_path

    pid = 2_000_000_000 + os.getpid()
    path = agent_socket_path(pid)
    path.unlink(missing_ok=True)
    received: list[bytes] = []
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen()
    server.settimeout(10)

    def accept(count: int) -> None:
        for _ in range(count):
            conn, _ = server.accept()
            with conn:
                received.append(conn.recv(100))

    thread = threading.Thread(target=accept, args=(2,))
    thread.start()
    try:
        assert verp("team", "new", "platform").returncode == 0
        _start(verp, "abc-1")
        with _db(verp) as conn:
            conn.execute("UPDATE agents SET verp_pid = ?", (pid,))
        assert (
            verp("team", "attach", "platform", "abc", "--name", "x").returncode
            == 0
        )
        assert verp("team", "detach", "platform/x").returncode == 0
        thread.join(timeout=10)
    finally:
        server.close()
        path.unlink(missing_ok=True)
    assert received == [b"check\n", b"check\n"]


def test_team_join_from_pi(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    _start(verp, "abc-1")
    result = verp("_pi", "team_join", "abc-1", "platform/docs")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "joined as platform/docs"
    assert _members(verp)[1][:3] == ("docs", "member", "abc-1")

    _start(verp, "def-2")
    for session, address, error in [
        ("def-2", "docs", "isn't <team>/<name>"),
        ("def-2", "nope/x", "no team 'nope'"),
        ("def-2", "platform/docs", "'platform/docs' already exists"),
        ("abc-1", "platform/x", "already platform/docs"),
    ]:
        result = verp("_pi", "team_join", session, address)
        assert result.returncode == 1
        assert error in result.stderr
    result = verp("_pi", "team_join", "unknown", "platform/x")
    assert "isn't registered with verp" in result.stderr


def test_team_paths(verp: Verp) -> None:
    assert json.loads(verp("_pi", "team_paths").stdout) == []
    assert verp("team", "new", "platform").returncode == 0
    assert verp("team", "new", "infra").returncode == 0
    assert json.loads(verp("_pi", "team_paths").stdout) == ["infra", "platform"]


def test_member_prompt(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    _start(verp, "abc-1")
    assert verp("_pi", "team_join", "abc-1", "platform/docs").returncode == 0
    prompt = json.loads(verp("_pi", "team_state", "abc-1").stdout)["prompt"]
    assert "You are `docs`, a member of the verp team `platform`" in prompt
    assert "Your lead is `platform/lead`" in prompt
    assert "your own verp project at /w/x." in prompt
    assert prompt.startswith("<team>\n") and prompt.endswith("\n</team>")
    assert "without permission" not in prompt
    assert "gh pr create --draft" in prompt
    assert "end each run with a short summary" in prompt
    assert "$" not in prompt


def test_skills_are_deployed(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    skills = work.parent / "data" / "pi_dir" / "skills"
    assert [p.name for p in skills.iterdir()] == [".gitkeep"]


def _inbox(verp: Verp, session_id: str) -> list[dict[str, object]]:
    result = verp("_pi", "inbox", session_id)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)  # type: ignore[no-any-return]


def _send(verp: Verp, session_id: str, to: str, body: str) -> Verp:
    return verp("_pi", "team_send", "--", session_id, to, body)  # type: ignore[no-any-return]


def _team_with_docs(verp: Verp) -> str:
    assert verp("team", "new", "platform").returncode == 0
    _start(verp, "abc-1")
    assert (
        verp("team", "attach", "platform", "abc", "--name", "docs").returncode
        == 0
    )
    return _lead_session(verp)


def test_send_and_reply(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    result = _send(verp, lead, "docs", "- write the docs")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"to": "platform/docs", "id": 1}
    assert (
        "docs  waiting_prompt, on your message"
        in verp("_pi", "team_list", lead).stdout
    )

    # One message at a time.
    again = _send(verp, lead, "platform/docs", "and the tests")
    assert again.returncode == 1
    assert "still working on your previous message" in again.stderr

    inbox = _inbox(verp, "abc-1")
    assert inbox == [
        {
            "id": 1,
            "kind": "send",
            "from": "platform/lead",
            "body": "- write the docs",
            "outcome": None,
            "re": None,
        }
    ]
    assert _inbox(verp, "abc-1") == []

    reply = verp("_pi", "reply", "--", "abc-1", "1", "completed", "-done")
    assert reply.returncode == 0, reply.stderr
    assert (
        verp("_pi", "reply", "--", "abc-1", "1", "completed", "x").returncode
        == 1
    )
    assert _inbox(verp, lead) == [
        {
            "id": 2,
            "kind": "reply",
            "from": "platform/docs",
            "body": "-done",
            "outcome": "completed",
            "re": "- write the docs",
        }
    ]
    assert _send(verp, lead, "docs", "and the tests").returncode == 0


def test_send_errors(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    result = _send(verp, "abc-1", "lead", "hi")
    assert result.returncode == 1
    assert "only available to team leads" in result.stderr
    result = _send(verp, lead, "nobody", "hi")
    assert "isn't one of your members" in result.stderr
    assert "isn't one of your members" in _send(verp, lead, "lead", "hi").stderr
    assert "empty" in _send(verp, lead, "docs", "  ").stderr

    verp("_pi", "hook_session_end", "abc-1", "0")
    result = _send(verp, lead, "docs", "hi")
    assert result.returncode == 1
    assert "platform/docs is stopped" in result.stderr


def test_send_to_subteam_lead(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    with _db(verp) as conn:
        conn.execute(
            "INSERT INTO teams (name, parent_team_id, root_dir, created_at)"
            " VALUES ('user-auth', 1, '/w', 0)"
        )
        conn.execute(
            "INSERT INTO members (team_id, name, role, session_id, cwd,"
            " created_at) VALUES (2, 'lead', 'lead', 'sub-lead', '/w/ua', 0),"
            " (2, 'ui', 'member', 'sub-ui', '/w/ui', 0)"
        )
    _start(verp, "sub-lead")
    _start(verp, "sub-ui")
    result = _send(verp, lead, "user-auth/lead", "plan auth")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["to"] == "platform/user-auth/lead"
    # Grandchildren aren't reachable.
    assert _send(verp, lead, "user-auth/ui", "hi").returncode == 1


def test_stopped_member_resolves_its_message(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    assert _send(verp, lead, "docs", "write the docs").returncode == 0
    # The member stops before the message is delivered.
    verp("_pi", "hook_session_end", "abc-1", "0")
    assert _inbox(verp, lead) == [
        {
            "id": 2,
            "kind": "reply",
            "from": "platform/docs",
            "body": "",
            "outcome": "stopped",
            "re": "write the docs",
        }
    ]
    # Once resumed, the member doesn't get the stale message.
    _start(verp, "abc-1")
    assert _inbox(verp, "abc-1") == []
    assert _send(verp, lead, "docs", "try again").returncode == 0


def test_reply_checks_the_session(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    assert _send(verp, lead, "docs", "write the docs").returncode == 0
    result = verp("_pi", "reply", "--", lead, "1", "completed", "x")
    assert result.returncode == 1
    assert "wasn't sent to this session" in result.stderr
    assert (
        verp("_pi", "reply", "--", "abc-1", "9", "completed", "x").returncode
        == 1
    )


def _take_reply(verp: Verp, session_id: str, message_id: int) -> object:
    result = verp("_pi", "take_reply", "--", session_id, str(message_id))
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_ask_and_take_reply(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    result = verp("_pi", "team_send", "--ask", "--", lead, "docs", "status?")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"to": "platform/docs", "id": 1}
    # Asks count towards the one outstanding message.
    assert "still working" in _send(verp, lead, "docs", "more").stderr

    assert _inbox(verp, "abc-1")[0]["kind"] == "ask"
    assert _take_reply(verp, lead, 1) is None
    assert (
        verp("_pi", "reply", "--", "abc-1", "1", "completed", "fine").returncode
        == 0
    )
    assert _take_reply(verp, lead, 1) == {
        "id": 2,
        "kind": "reply",
        "from": "platform/docs",
        "body": "fine",
        "outcome": "completed",
        "re": "status?",
    }
    # The ask took the reply, so it isn't delivered again.
    assert _inbox(verp, lead) == []

    other = verp("_pi", "take_reply", "--", "abc-1", "1")
    assert other.returncode == 1
    assert "wasn't sent by this session" in other.stderr


def test_ask_reply_when_member_stops(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    assert (
        verp(
            "_pi", "team_send", "--ask", "--", lead, "docs", "status?"
        ).returncode
        == 0
    )
    verp("_pi", "hook_session_end", "abc-1", "0")
    reply = _take_reply(verp, lead, 1)
    assert isinstance(reply, dict) and reply["outcome"] == "stopped"


def test_error_reply(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    assert _send(verp, lead, "docs", "write the docs").returncode == 0
    reply = verp(
        "_pi", "reply", "--", "abc-1", "1", "error", "Error: overloaded"
    )
    assert reply.returncode == 0, reply.stderr
    assert _inbox(verp, lead)[0]["outcome"] == "error"


def test_crashed_pi_resolves_its_message(verp: Verp, tmp_path: Path) -> None:
    import sys
    import time

    lead = _team_with_docs(verp)
    flag = tmp_path / "exit"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # A pi that registers its session, then exits without the extension
    # cleaning up, as if it crashed.
    fake_pi = bin_dir / "pi"
    fake_pi.write_text(
        "#!/bin/sh\n"
        f'"{sys.executable}" -c "from verp.cli import main; main()"'
        " _pi hook_session_start crash-1 /w/y '' startup 0\n"
        f'while [ ! -f "{flag}" ]; do sleep 0.1; done\n'
        "exit 1\n"
    )
    fake_pi.chmod(0o755)
    work: Path = verp.work  # type: ignore[attr-defined]
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    env["VERP_DATA_DIR"] = str(work.parent / "data")
    wrapper = subprocess.Popen(
        [sys.executable, "-c", "from verp.cli import main; main()", "pi"],
        cwd=work,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if (
                verp(
                    "team", "attach", "platform", "crash", "--name", "api"
                ).returncode
                == 0
            ):
                break
            time.sleep(0.1)
        assert _send(verp, lead, "api", "build the api").returncode == 0
        flag.touch()
        assert wrapper.wait(timeout=10) == 1
    finally:
        wrapper.kill()
    # Read the database directly, so verp's own lazy check can't be what
    # resolved it.
    with _db(verp) as conn:
        row = conn.execute(
            "SELECT outcome FROM messages WHERE in_reply_to = 1"
        ).fetchone()
    assert row is not None and row["outcome"] == "stopped"


def _exchange(verp: Verp, lead: str, member: str, session: str) -> None:
    """One send from the lead to `member` and its reply."""
    result = _send(verp, lead, member, f"task for {member}\nwith details")
    assert result.returncode == 0, result.stderr
    message_id = str(json.loads(result.stdout)["id"])
    assert (
        verp(
            "_pi", "reply", "--", session, message_id, "completed", "done"
        ).returncode
        == 0
    )


def test_member_history(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    assert verp("member", "history", "platform/docs").stdout.strip() == (
        "platform/docs has no messages."
    )
    _exchange(verp, lead, "docs", "abc-1")
    lines = verp("member", "history", "platform/docs").stdout.splitlines()
    assert lines[0].endswith("  platform/lead → platform/docs  send #1")
    assert lines[1:3] == ["    task for docs", "    with details"]
    assert lines[3] == ""
    assert lines[4].endswith(
        "  platform/docs → platform/lead  reply to #1 (completed)"
    )
    assert lines[5] == "    done"
    assert verp("member", "history", "platform/nobody").returncode == 1


def test_team_history_tool(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    _start(verp, "def-1")
    assert (
        verp("team", "attach", "platform", "def", "--name", "api").returncode
        == 0
    )
    for _ in range(3):
        _exchange(verp, lead, "docs", "abc-1")
    _exchange(verp, lead, "api", "def-1")

    def history(*args: str) -> str:
        result = verp("_pi", "team_history", "--", lead, *args)
        assert result.returncode == 0, result.stderr
        return result.stdout

    out = history("docs", "10")
    assert out.count("send #") == 3 and "api" not in out
    out = history("platform/docs", "2")
    assert out.count("send #") == 1 and out.count("reply to #") == 1
    assert "You and platform/api" not in history("api", "10")

    # A detached member's history stays readable.
    assert verp("team", "detach", "platform/api").returncode == 0
    assert "send #" in history("api", "10")

    result = verp("_pi", "team_history", "--", "abc-1", "lead", "10")
    assert "only available to team leads" in result.stderr
    result = verp("_pi", "team_history", "--", lead, "nobody", "10")
    assert "isn't one of your members" in result.stderr


def test_run_source(verp: Verp) -> None:
    _start(verp, "abc-1")

    def source() -> tuple[object, object]:
        with _db(verp) as conn:
            row = conn.execute(
                "SELECT run_source, run_peer FROM agents"
            ).fetchone()
        return row["run_source"], row["run_peer"]

    hook = verp(
        "_pi",
        "hook_agent_start",
        "--source",
        "lead",
        "--peer",
        "platform/lead",
        "abc-1",
        "/w/x",
        "1",
    )
    assert hook.returncode == 0, hook.stderr
    assert source() == ("lead", "platform/lead")
    verp("_pi", "hook_agent_settled", "abc-1", "/w/x", "2")
    assert source() == (None, None)
    verp("_pi", "hook_agent_start", "--source", "user", "abc-1", "/w/x", "3")
    assert source() == ("user", None)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )


def test_team_status(verp: Verp, tmp_path: Path) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    assert verp("new", "platform/docs", "origin").returncode == 0
    docs = work / "platform" / "docs"
    verp("_pi", "hook_session_start", "abc-1", str(docs), "", "startup", "0")
    assert (
        verp("team", "attach", "platform", "abc", "--name", "docs").returncode
        == 0
    )

    # One commit on the branch, and one uncommitted file.
    (docs / "origin" / "README.md").write_text("hello\n")
    env_free = {"GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig")}
    _git(docs / "origin", "add", "README.md")
    subprocess.run(
        ["git", "commit", "-qm", "docs"],
        cwd=docs / "origin",
        check=True,
        env={**os.environ, **env_free},
    )
    (docs / "origin" / "notes.txt").write_text("wip\n")

    # A session file with an assistant message.
    sessions = tmp_path / "sessions"
    (sessions / "x").mkdir(parents=True)
    entries = [
        {
            "type": "message",
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "Wrote the intro."}],
                "usage": {"totalTokens": 42_000},
            },
        },
        {
            "type": "message",
            "message": {
                "role": "assistant",
                "content": [{"type": "toolCall"}],
                "usage": {"totalTokens": 43_500},
            },
        },
    ]
    (sessions / "x" / "1_abc-1.jsonl").write_text(
        "\n".join(json.dumps(e) for e in entries) + "\n"
    )
    assert _send(verp, lead, "docs", "write the intro\nmore").returncode == 0

    env = {"PI_CODING_AGENT_SESSION_DIR": str(sessions)}
    result = verp("_pi", "team_status", "--", lead, "docs", extra_env=env)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "platform/docs"
    assert lines[1].startswith("state: waiting_prompt, last active")
    assert lines[2].startswith('your send #1 "write the intro" is waiting')
    assert lines[3] == "project: platform/docs on branch platform/docs"
    assert lines[4].startswith("  origin (1 ahead, 1 untracked")
    assert lines[5] == "    vs main: 1 file changed, 1 insertion(+)"
    assert "context: about 43k tokens, from the session file" in lines
    assert lines[-2:] == ["last message:", "    Wrote the intro."]

    # Once pi reports its context usage, that's shown instead.
    verp(
        "_pi",
        "hook_tool_call",
        "--context-tokens",
        "85000",
        "--context-window",
        "200000",
        "abc-1",
        str(docs),
        "bash",
        "5",
    )
    status = verp(
        "_pi", "team_status", "--", lead, "docs", extra_env=env
    ).stdout
    assert "context: 42% of 200k tokens (85k used)" in status
    verp(
        "_pi",
        "hook_compact_end",
        "--context-window",
        "200000",
        "abc-1",
        str(docs),
        "manual",
        "6",
    )
    status = verp("_pi", "team_status", "--", lead, "docs").stdout
    assert (
        "context: unknown until the next response (window 200k tokens)"
        in status
    )

    # The CLI shows the same, without the lead's messages.
    cli = verp("member", "status", "platform/docs", extra_env=env).stdout
    assert "project: platform/docs" in cli and "your send" not in cli

    verp("_pi", "hook_session_end", "abc-1", "0")
    stopped = verp("_pi", "team_status", "--", lead, "docs").stdout
    assert "state: stopped" in stopped and "last message: none" in stopped

    result = verp("_pi", "team_status", "--", "abc-1", "lead")
    assert "only available to team leads" in result.stderr
    assert verp("member", "status", "platform/nobody").returncode == 1


def test_team_peek(verp: Verp, tmp_path: Path) -> None:
    lead = _team_with_docs(verp)
    sessions = tmp_path / "sessions"
    (sessions / "x").mkdir(parents=True)
    session_file = sessions / "x" / "1_abc-1.jsonl"
    session_file.write_text("{}\n")
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    with _db(verp) as conn:
        conn.execute(
            "UPDATE members SET cwd = ? WHERE name = 'docs'", (str(docs_dir),)
        )

    # A pi that records how it was run and answers.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "record.json"
    fake_pi = bin_dir / "pi"
    fake_pi.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        "session_dir = args[args.index('--session-dir') + 1]\n"
        f"json.dump({{'args': args, 'cwd': os.getcwd(),"
        " 'session_dir_exists': os.path.isdir(session_dir)},"
        f" open({str(record)!r}, 'w'))\n"
        "if 'FAIL' in args[-1]:\n"
        "    print('model exploded', file=sys.stderr); sys.exit(1)\n"
        "print('It is blocked on the schema.')\n"
    )
    fake_pi.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "PI_CODING_AGENT_SESSION_DIR": str(sessions),
    }

    def peek(*args: str) -> subprocess.CompletedProcess[str]:
        return verp("_pi", "team_peek", "--", *args, extra_env=env)

    result = peek(lead, "docs", "What's blocking you?")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "It is blocked on the schema."
    run = json.loads(record.read_text())
    args = run["args"]
    assert args[args.index("--fork") + 1] == str(session_file)
    assert args[args.index("--tools") + 1] == "read,grep,find,ls"
    assert {"--print", "--no-extensions", "--no-skills"} <= set(args)
    assert run["session_dir_exists"]
    assert Path(run["cwd"]).resolve() == docs_dir.resolve()
    prompt = args[-1]
    assert "read-only copy of platform/docs's conversation" in prompt
    assert "state: waiting_prompt" in prompt
    assert prompt.endswith("What's blocking you?")
    # The temporary session directory is gone afterwards.
    session_dir = args[args.index("--session-dir") + 1]
    assert not Path(session_dir).exists()

    failed = peek(lead, "docs", "FAIL")
    assert failed.returncode == 1
    assert "the peek at platform/docs failed: model exploded" in failed.stderr
    assert "empty" in peek(lead, "docs", " ").stderr
    assert "only available to team leads" in peek("abc-1", "lead", "hi").stderr
    session_file.unlink()
    assert "no saved conversation yet" in peek(lead, "docs", "hi").stderr


def test_tasks(verp: Verp) -> None:
    lead = _team_with_docs(verp)

    def pi(*args: str) -> subprocess.CompletedProcess[str]:
        return verp("_pi", *args)

    assert (
        pi("task_list", "--", lead).stdout.strip()
        == "Your team has no open tasks."
    )
    added = pi(
        "task_add",
        "--ref",
        "ENG-1",
        "--url",
        "https://linear.app/x/ENG-1",
        "--",
        lead,
        "Write the docs",
        "## Goal\nDocs exist.",
    )
    assert added.returncode == 0, added.stderr
    assert added.stdout.strip() == "Added task #1."
    assert (
        pi(
            "task_add", "--", lead, "Build the API", "## Goal\nAn API."
        ).returncode
        == 0
    )

    lines = pi("task_list", "--", lead).stdout.splitlines()
    assert lines == [
        "#1  open  Write the docs  unassigned  ENG-1 https://linear.app/x/ENG-1",
        "#2  open  Build the API  unassigned",
    ]

    # Assignment comes with task_assign; set it directly for now.
    with _db(verp) as conn:
        conn.execute("UPDATE tasks SET assignee_member_id = 2 WHERE id = 1")
    assert (
        "#1  open  Write the docs  → platform/docs"
        in pi("task_list", "--", lead).stdout
    )
    got = pi("task_get", "--", "abc-1").stdout
    assert got.startswith(
        "#1 Write the docs (ENG-1 https://linear.app/x/ENG-1)\n\n## Goal"
    )
    assert (
        pi("task_get", "--", lead).stdout.strip()
        == "You have no assigned tasks."
    )

    assert pi("task_close", "--", lead, "1").stdout.strip() == (
        "Closed task #1, Write the docs."
    )
    assert "already closed" in pi("task_close", "--", lead, "1").stderr
    assert pi("task_list", "--", lead).stdout.splitlines() == [
        "#2  open  Build the API  unassigned"
    ]
    assert "#1  closed" in pi("task_list", "--all", "--", lead).stdout
    assert (
        pi("task_get", "--", "abc-1").stdout.strip()
        == "You have no assigned tasks."
    )


def test_task_errors(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    assert verp("team", "new", "infra").returncode == 0
    with _db(verp) as conn:
        infra_lead = str(
            conn.execute(
                "SELECT session_id FROM members WHERE team_id = 2"
            ).fetchone()[0]
        )
    assert (
        verp("_pi", "task_add", "--", infra_lead, "Infra", "body").returncode
        == 0
    )

    def err(*args: str) -> str:
        result = verp("_pi", *args)
        assert result.returncode == 1
        return result.stderr

    assert "only available to team leads" in err(
        "task_add", "--", "abc-1", "t", "b"
    )
    assert "title is empty" in err("task_add", "--", lead, " ", "b")
    assert "body is empty" in err("task_add", "--", lead, "t", " ")
    # Another team's task isn't yours to close.
    assert "no task #1" in err("task_close", "--", lead, "1")
    assert "only available to team members" in err("task_get", "--", "nobody")


def test_task_assign(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    _start(verp, "def-1")
    assert (
        verp("team", "attach", "platform", "def", "--name", "api").returncode
        == 0
    )
    added = verp(
        "_pi",
        "task_add",
        "--ref",
        "ENG-7",
        "--",
        lead,
        "Write the docs",
        "## Goal\nDocs.",
    )
    assert added.returncode == 0, added.stderr

    result = verp("_pi", "task_assign", "--", lead, "1", "docs")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == (
        "Assigned task #1 to platform/docs and sent it the brief."
    )
    brief = _inbox(verp, "abc-1")[0]["body"]
    assert isinstance(brief, str)
    assert brief.startswith(
        "Your task #1: Write the docs (ENG-7)\n\n## Goal\nDocs."
    )
    assert brief.endswith("with task_get.")
    assert verp("_pi", "task_get", "--", "abc-1").stdout.startswith(
        "#1 Write the docs"
    )

    # A member still on the lead's previous message can't be assigned, and
    # nothing changes.
    assert (
        verp("_pi", "task_add", "--", lead, "More docs", "body").returncode == 0
    )
    busy = verp("_pi", "task_assign", "--", lead, "2", "docs")
    assert busy.returncode == 1 and "still working" in busy.stderr
    assert (
        "#2  open  More docs  unassigned"
        in verp("_pi", "task_list", "--", lead).stdout
    )

    # Reassigning says the previous assignee wasn't told.
    moved = verp("_pi", "task_assign", "--", lead, "1", "api")
    assert (
        "It was assigned to platform/docs, who hasn't been told."
        in moved.stdout
    )
    assert verp("_pi", "task_get", "--", "abc-1").stdout.strip() == (
        "You have no assigned tasks."
    )

    assert verp("_pi", "task_close", "--", lead, "2").returncode == 0
    closed = verp("_pi", "task_assign", "--", lead, "2", "api")
    assert closed.returncode == 1 and "is closed" in closed.stderr


def test_team_notes_and_lead_context(verp: Verp) -> None:
    assert (
        verp("team", "new", "platform", "--brief", "Ship teams.").returncode
        == 0
    )
    lead = _lead_session(verp)
    _start(verp, "abc-1")
    assert (
        verp("team", "attach", "platform", "abc", "--name", "docs").returncode
        == 0
    )

    def pi(*args: str) -> str:
        result = verp("_pi", *args)
        assert result.returncode == 0, result.stderr
        return result.stdout

    assert (
        pi("team_notes_get", "--", lead).strip()
        == "Your team has no notes yet."
    )
    first = json.loads(pi("lead_context", lead))
    text = first["text"]
    assert text.startswith("Context for your team `platform`")
    assert "## Brief\n\nShip teams." in text
    assert "No notes yet." in text
    assert "## Open tasks\n\nNone." in text
    assert "platform/docs  waiting_prompt" in text

    # Members' live state doesn't change the digest.
    verp("_pi", "hook_session_end", "abc-1", "0")
    again = json.loads(pi("lead_context", lead))
    assert "platform/docs  stopped" in again["text"]
    assert again["digest"] == first["digest"]

    assert pi("team_notes_set", "--", lead, "- Docs first\n").strip() == (
        "Saved the team notes."
    )
    assert pi("team_notes_get", "--", lead).strip() == "- Docs first"
    assert pi("task_add", "--", lead, "Write docs", "body").startswith("Added")
    after = json.loads(pi("lead_context", lead))
    assert "## Notes\n\n- Docs first" in after["text"]
    assert "#1  open  Write docs  unassigned" in after["text"]
    assert after["digest"] != first["digest"]

    too_long = verp("_pi", "team_notes_set", "--", lead, "x" * 6001)
    assert too_long.returncode == 1
    assert "over the limit of 6000" in too_long.stderr
    assert pi("team_notes_get", "--", lead).strip() == "- Docs first"

    assert json.loads(pi("lead_context", "abc-1")) is None

    # A team created without a brief has no Brief section.
    assert verp("team", "new", "infra").returncode == 0
    with _db(verp) as conn:
        infra_lead = str(
            conn.execute(
                "SELECT session_id FROM members WHERE team_id = 2"
            ).fetchone()[0]
        )
    infra = json.loads(pi("lead_context", infra_lead))["text"]
    assert "## Brief" not in infra and "## Notes" in infra
    result = verp("_pi", "team_notes_set", "--", "abc-1", "x")
    assert "only available to team leads" in result.stderr


def _fake_tmux(
    tmp_path: Path, register: str | None = None
) -> tuple[dict[str, str], Path]:
    """A tmux that records its arguments. With `register`, it also
    registers that session as a running agent, as if the member started."""
    import sys

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    record = tmp_path / "tmux.log"
    register_line = (
        f'"{sys.executable}" -c "from verp.cli import main; main()"'
        f" _pi hook_session_start {register} /w/x '' startup 0\n"
        if register
        else ""
    )
    tmux = bin_dir / "tmux"
    tmux.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> "{record}"\n'
        'case "$3" in\n'
        '  has-session) [ -f "' + str(tmp_path / "has") + '" ]; exit $? ;;\n'
        "  new-session|new-window)\n"
        f'    touch "{tmp_path / "has"}"\n'
        f"    {register_line}"
        '    echo "verp-platform:1" ;;\n'
        "esac\n"
    )
    tmux.chmod(0o755)
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}"}, record


def test_team_resume_in_tmux(verp: Verp, tmp_path: Path) -> None:
    lead = _team_with_docs(verp)
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    with _db(verp) as conn:
        conn.execute(
            "UPDATE members SET cwd = ? WHERE name = 'docs'", (str(docs_dir),)
        )
    env, record = _fake_tmux(tmp_path)

    running = verp("_pi", "team_resume", "--", lead, "docs", extra_env=env)
    assert running.returncode == 1 and "already running" in running.stderr

    verp("_pi", "hook_session_end", "abc-1", "0")
    started = verp("_pi", "team_resume", "--", lead, "docs", extra_env=env)
    assert started.returncode == 0, started.stderr
    assert (
        started.stdout.strip()
        == "Started platform/docs in tmux. The user can watch it with"
        " `tmux -L verp attach -t verp-platform:1`."
    )
    calls = record.read_text().splitlines()
    assert calls[0] == "-L verp has-session -t =verp-platform"
    new = calls[1].split()
    assert new[:5] == ["-L", "verp", "new-session", "-d", "-s"]
    assert new[5] == "verp-platform"
    assert new[new.index("-n") + 1] == "docs"
    assert new[new.index("-c") + 1] == str(docs_dir)
    assert any(a.startswith("VERP_DATA_DIR=") for a in new)
    assert new[-3:] == ["member", "resume", "platform/docs"]

    # The session exists now, so the next member gets a window in it.
    _start(verp, "def-1")
    assert (
        verp("team", "attach", "platform", "def", "--name", "api").returncode
        == 0
    )
    with _db(verp) as conn:
        conn.execute(
            "UPDATE members SET cwd = ? WHERE name = 'api'", (str(docs_dir),)
        )
    verp("_pi", "hook_session_end", "def-1", "0")
    assert (
        verp("_pi", "team_resume", "--", lead, "api", extra_env=env).returncode
        == 0
    )
    assert (
        record.read_text()
        .splitlines()[-1]
        .startswith("-L verp new-window -d -t =verp-platform: -c")
    )

    result = verp("_pi", "team_resume", "--", "abc-1", "lead", extra_env=env)
    assert "only available to team leads" in result.stderr


def test_team_resume_with_message(verp: Verp, tmp_path: Path) -> None:
    lead = _team_with_docs(verp)
    with _db(verp) as conn:
        conn.execute(
            "UPDATE members SET cwd = ? WHERE name = 'docs'", (str(tmp_path),)
        )
    verp("_pi", "hook_session_end", "abc-1", "0")
    env, _ = _fake_tmux(tmp_path, register="abc-1")
    result = verp(
        "_pi",
        "team_resume",
        "--message",
        "carry on",
        "--",
        lead,
        "docs",
        extra_env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "Sent your message." in result.stdout
    assert _inbox(verp, "abc-1")[0]["body"] == "carry on"


def test_team_stop(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    stand_in = subprocess.Popen(["sleep", "60"])
    try:
        # Register docs as running under the stand-in's pid.
        verp(
            "_pi",
            "hook_session_start",
            "def-1",
            "/w/x",
            "",
            "startup",
            "0",
            extra_env={"VERP_PID": str(stand_in.pid)},
        )
        assert (
            verp(
                "team", "attach", "platform", "def", "--name", "api"
            ).returncode
            == 0
        )
        result = verp("_pi", "team_stop", "--", lead, "api")
        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith("Stopped platform/api.")
        assert stand_in.wait(timeout=5) == -15
    finally:
        stand_in.kill()
    stopped = verp("_pi", "team_stop", "--", lead, "api")
    assert stopped.returncode == 1 and "isn't running" in stopped.stderr


def test_verp_team_resume_runs_the_lead(verp: Verp) -> None:
    assert verp("team", "new", "platform").returncode == 0
    with _db(verp) as conn:
        conn.execute("UPDATE members SET cwd = '/nonexistent'")
    result = verp("team", "resume", "platform")
    assert result.returncode == 1
    assert "'platform/lead' works in /nonexistent" in result.stderr


def _spawning_tmux(tmp_path: Path, data_dir: Path) -> dict[str, str]:
    """A tmux that, on starting a window, registers the member it runs
    (`... member resume <address>`) as a running agent."""
    import sys

    bin_dir = tmp_path / "spawnbin"
    bin_dir.mkdir()
    tmux = bin_dir / "tmux"
    tmux.write_text(
        f"#!{sys.executable}\n"
        "import sqlite3, subprocess, sys\n"
        "args = sys.argv[1:]\n"
        "if args[2] == 'has-session':\n"
        "    sys.exit(1)\n"
        "address = args[-1]\n"
        "team, name = address.rsplit('/', 1)\n"
        "team = team.split('/')[-1]\n"
        f"conn = sqlite3.connect({str(data_dir / 'verp.db')!r})\n"
        "session = conn.execute(\n"
        "    'SELECT m.session_id FROM members m JOIN teams t ON t.id = m.team_id'\n"
        "    ' WHERE t.name = ? AND m.name = ? AND m.archived_at IS NULL',\n"
        "    (team, name)).fetchone()[0]\n"
        "subprocess.run([sys.executable, '-c', 'from verp.cli import main; main()',\n"
        "    '_pi', 'hook_session_start', session, '/w/x', '', 'startup', '0'])\n"
        "print('verp-platform:1')\n"
    )
    tmux.chmod(0o755)
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}"}


def test_team_spawn(verp: Verp, tmp_path: Path) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    env = _spawning_tmux(tmp_path, work.parent / "data")

    result = verp(
        "_pi",
        "team_spawn",
        "--repo",
        "origin",
        "--brief",
        "Write the docs.",
        "--",
        lead,
        "docs",
        extra_env=env,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(
        "Created platform/docs in project platform/docs"
    )
    assert result.stdout.strip().endswith("Sent it the brief.")
    assert (work / "platform" / "docs" / "origin").is_dir()
    with _db(verp) as conn:
        docs = conn.execute(
            "SELECT * FROM members WHERE name = 'docs'"
        ).fetchone()
    assert docs["cwd"] == str((work / "platform" / "docs").resolve())
    assert _inbox(verp, docs["session_id"])[0]["body"] == "Write the docs."

    # With a task, the task is assigned.
    assert (
        verp(
            "_pi", "task_add", "--", lead, "Build the API", "## Goal\nAPI"
        ).returncode
        == 0
    )
    result = verp(
        "_pi", "team_spawn", "--task", "1", "--", lead, "api", extra_env=env
    )
    assert result.returncode == 0, result.stderr
    assert "Assigned task #1 to platform/api" in result.stdout
    assert "→ platform/api" in verp("_pi", "task_list", "--", lead).stdout


def test_team_spawn_errors(verp: Verp, tmp_path: Path) -> None:
    lead = _team_with_docs(verp)

    def spawn(*args: str) -> str:
        result = verp("_pi", "team_spawn", *args)
        assert result.returncode == 1
        return result.stderr

    assert "only available to team leads" in spawn(
        "--brief", "x", "--", "abc-1", "x"
    )
    assert "either a task or a brief" in spawn("--", lead, "new")
    assert "either a task or a brief" in spawn(
        "--task", "1", "--brief", "x", "--", lead, "new"
    )
    assert "already exists" in spawn("--brief", "x", "--", lead, "docs")
    assert "invalid member name" in spawn("--brief", "x", "--", lead, "_x")
    assert "no open task #9" in spawn("--task", "9", "--", lead, "new")
    assert "repos not cloned: nope" in spawn(
        "--repo", "nope", "--brief", "x", "--", lead, "new"
    )
    with _db(verp) as conn:
        assert conn.execute("SELECT count(*) FROM members").fetchone()[0] == 2


def test_ui_prompt_status(verp: Verp) -> None:
    _start(verp, "abc-1")

    def status() -> str:
        with _db(verp) as conn:
            return str(conn.execute("SELECT status FROM agents").fetchone()[0])

    verp("_pi", "hook_ui_prompt", "abc-1", "/w/x", "start", "1")
    assert status() == "waiting_confirmation"
    verp("_pi", "hook_ui_prompt", "abc-1", "/w/x", "end", "2")
    assert status() == "working"
    verp("_pi", "hook_ui_prompt", "abc-1", "/w/x", "start", "3")
    verp("_pi", "hook_ui_prompt", "abc-1", "/w/x", "end-idle", "4")
    assert status() == "waiting_prompt"


def test_team_create_subteam(verp: Verp, tmp_path: Path) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    env = _spawning_tmux(tmp_path, work.parent / "data")

    result = verp(
        "_pi",
        "team_create_subteam",
        "--repo",
        "origin",
        "--",
        lead,
        "user-auth",
        "Build sign-in.",
        extra_env=env,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(
        "Created subteam platform/user-auth, with its lead platform/user-auth/lead"
    )
    assert result.stdout.strip().endswith("Its reply will arrive as a message.")
    assert (work / "platform" / "user-auth" / "_" / "origin").is_dir()
    with _db(verp) as conn:
        team = conn.execute(
            "SELECT * FROM teams WHERE name = 'user-auth'"
        ).fetchone()
        sub_lead = conn.execute(
            "SELECT * FROM members WHERE team_id = ?", (team["id"],)
        ).fetchone()
    assert team["parent_team_id"] == 1 and team["brief"] == "Build sign-in."
    assert sub_lead["name"] == "lead" and sub_lead["role"] == "lead"
    assert _inbox(verp, sub_lead["session_id"])[0]["body"] == "Build sign-in."
    tree = verp("team", "tree").stdout
    assert "    user-auth/" in tree

    def err(*args: str) -> str:
        result = verp("_pi", "team_create_subteam", *args, extra_env=env)
        assert result.returncode == 1
        return result.stderr

    assert "already exists" in err("--", lead, "user-auth", "again")
    assert "invalid team name" in err("--", lead, "_x", "b")
    assert "brief is empty" in err("--", lead, "infra", " ")
    assert "repos not cloned: nope" in err(
        "--repo", "nope", "--", lead, "infra", "b"
    )
    assert "only available to team leads" in err(
        "--", sub_lead["session_id"] + "x", "infra", "b"
    )


def test_team_retire(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    assert (
        verp("_pi", "task_add", "--", lead, "Write docs", "b").returncode == 0
    )
    assert verp("_pi", "task_assign", "--", lead, "1", "docs").returncode == 0
    stand_in = subprocess.Popen(["sleep", "60"])
    try:
        # docs runs under the stand-in's pid.
        with _db(verp) as conn:
            conn.execute("UPDATE agents SET verp_pid = ?", (stand_in.pid,))
        result = verp("_pi", "team_retire", "--", lead, "docs")
        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith(
            "Retired platform/docs. Its project /w/x stays"
        )
        assert (
            "It still has open tasks #1. Reassign or close them."
            in result.stdout
        )
        assert stand_in.wait(timeout=5) == -15
    finally:
        stand_in.kill()
    with _db(verp) as conn:
        row = conn.execute(
            "SELECT archived_at FROM members WHERE name = 'docs'"
        ).fetchone()
    assert row["archived_at"] is not None
    assert (
        "isn't one of your members"
        in verp("_pi", "team_retire", "--", lead, "docs").stderr
    )


def test_team_delete(verp: Verp, tmp_path: Path) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("team", "new", "platform", "origin").returncode == 0
    lead = _lead_session(verp)
    env = _spawning_tmux(tmp_path, work.parent / "data")
    assert (
        verp(
            "_pi",
            "team_spawn",
            "--repo",
            "origin",
            "--brief",
            "b",
            "--",
            lead,
            "docs",
            extra_env=env,
        ).returncode
        == 0
    )
    assert (
        verp(
            "_pi", "team_create_subteam", "--", lead, "ua", "b", extra_env=env
        ).returncode
        == 0
    )
    assert verp("team", "new", "infra").returncode == 0

    running = verp("team", "delete", "platform")
    assert running.returncode == 1
    assert (
        "stop these members first: platform/docs, platform/ua/lead"
        in running.stderr
    )
    with _db(verp) as conn:
        conn.execute("DELETE FROM agents")

    aborted = verp("team", "delete", "platform", input="n\n")
    assert aborted.returncode == 1
    assert "team 'platform': 1 subteam, 3 members, 0 tasks" in aborted.stdout

    # Yes to the records, then for each project: no to platform/_, yes to
    # the others.
    done = verp("team", "delete", "platform", input="y\nn\ny\ny\n")
    assert done.returncode == 0, done.stderr
    assert "deleted team 'platform'" in done.stdout
    with _db(verp) as conn:
        assert [r[0] for r in conn.execute("SELECT name FROM teams")] == [
            "infra"
        ]
        assert conn.execute("SELECT count(*) FROM members").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    assert (work / "platform" / "_").is_dir()
    assert not (work / "platform" / "docs").exists()
    assert not (work / "platform" / "ua").exists()
    assert verp("team", "delete", "nope").returncode == 1


def test_team_compact(verp: Verp) -> None:
    import socket
    import threading

    from verp.paths import agent_socket_path

    lead = _team_with_docs(verp)
    # A live process stands in for docs' verp, so docs counts as running.
    stand_in = subprocess.Popen(["sleep", "60"])
    pid = stand_in.pid
    path = agent_socket_path(pid)
    path.unlink(missing_ok=True)
    with _db(verp) as conn:
        conn.execute(
            "UPDATE agents SET verp_pid = ? WHERE session_id = 'abc-1'", (pid,)
        )
    answers = [
        {"tokensBefore": 120_000, "tokensAfter": 15_000},
        {"error": "busy"},
        {"error": "Nothing to compact"},
    ]
    requests: list[dict[str, str]] = []
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen()

    def serve() -> None:
        for answer in answers:
            conn, _ = server.accept()
            with conn:
                requests.append(json.loads(conn.makefile().readline()))
                conn.sendall((json.dumps(answer) + "\n").encode())

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        env: dict[str, str] = {}
        result = verp(
            "_pi",
            "team_compact",
            "--focus",
            "the docs task",
            "--",
            lead,
            "docs",
            extra_env=env,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == (
            "Compacted platform/docs. Its context was 120k tokens, and is about"
            " 15k now."
        )
        busy = verp("_pi", "team_compact", "--", lead, "docs", extra_env=env)
        assert busy.returncode == 1 and "platform/docs is busy" in busy.stderr
        failed = verp("_pi", "team_compact", "--", lead, "docs", extra_env=env)
        assert (
            "compacting platform/docs failed: Nothing to compact"
            in failed.stderr
        )
        assert requests == [
            {"compact": "the docs task"},
            {"compact": ""},
            {"compact": ""},
        ]
    finally:
        server.close()
        path.unlink(missing_ok=True)
        stand_in.kill()


def test_team_handoff_errors(verp: Verp) -> None:
    lead = _team_with_docs(verp)
    result = verp("_pi", "team_handoff", "--", "abc-1", "lead")
    assert "only available to team leads" in result.stderr
    assert (
        "isn't one of your members"
        in verp("_pi", "team_handoff", "--", lead, "x").stderr
    )
    # A member already working on the lead's message can't be asked for a
    # summary.
    assert _send(verp, lead, "docs", "busy work").returncode == 0
    busy = verp("_pi", "team_handoff", "--", lead, "docs")
    assert busy.returncode == 1 and "still working" in busy.stderr
    verp("_pi", "hook_session_end", "abc-1", "0")
    stopped = verp("_pi", "team_handoff", "--", lead, "docs")
    assert (
        stopped.returncode == 1
        and "is stopped. Resume it first." in stopped.stderr
    )


def test_config_and_confirm_spawn(verp: Verp) -> None:
    listing = verp("config")
    assert listing.returncode == 0
    assert listing.stdout.startswith("team.confirm_spawn = true  # Ask before")
    assert verp("config", "team.confirm_spawn").stdout.strip() == "true"

    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    assert (
        json.loads(verp("_pi", "team_state", lead).stdout)["confirm_spawn"]
        is True
    )

    result = verp("config", "team.confirm_spawn", "off")
    assert result.returncode == 0
    assert result.stdout.strip() == "team.confirm_spawn = false"
    assert verp("config", "team.confirm_spawn").stdout.strip() == "false"
    assert (
        json.loads(verp("_pi", "team_state", lead).stdout)["confirm_spawn"]
        is False
    )

    bad = verp("config", "team.confirm_spawn", "maybe")
    assert bad.returncode == 1 and "isn't true or false" in bad.stderr
    unknown = verp("config", "nope")
    assert (
        unknown.returncode == 1 and "unknown setting 'nope'" in unknown.stderr
    )


def test_retire_subteam(verp: Verp, tmp_path: Path) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    env = _spawning_tmux(tmp_path, work.parent / "data")
    assert (
        verp(
            "_pi", "team_create_subteam", "--", lead, "ua", "b", extra_env=env
        ).returncode
        == 0
    )
    with _db(verp) as conn:
        ua_lead = str(
            conn.execute(
                "SELECT session_id FROM members WHERE team_id = 2"
            ).fetchone()[0]
        )
    # A subteam below it, with a member, created by the subteam's lead.
    assert (
        verp(
            "_pi",
            "team_create_subteam",
            "--",
            ua_lead,
            "ui",
            "b",
            extra_env=env,
        ).returncode
        == 0
    )
    assert (
        verp(
            "_pi",
            "team_spawn",
            "--brief",
            "b",
            "--",
            ua_lead,
            "api",
            extra_env=env,
        ).returncode
        == 0
    )

    result = verp("_pi", "team_retire", "--", lead, "ua/lead")
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(
        "Retired the subteam platform/ua, with its 3 members and 1 subteam below it."
    )
    with _db(verp) as conn:
        teams = conn.execute(
            "SELECT name, archived_at FROM teams ORDER BY id"
        ).fetchall()
        members = conn.execute(
            "SELECT name, archived_at FROM members WHERE team_id != 1"
        ).fetchall()
    assert [(t[0], t[1] is not None) for t in teams] == [
        ("platform", False),
        ("ua", True),
        ("ui", True),
    ]
    assert all(m[1] is not None for m in members) and len(members) == 3

    assert "ua/" not in verp("team", "tree").stdout
    assert json.loads(verp("_pi", "team_paths").stdout) == ["platform"]
    assert "ua" not in verp("_pi", "team_list", lead).stdout
    # Its name stays taken until the team is deleted.
    taken = verp(
        "_pi", "team_create_subteam", "--", lead, "ua", "b", extra_env=env
    )
    assert (
        taken.returncode == 1
        and "retired team is still named 'platform/ua'" in taken.stderr
    )
    deleted = verp("team", "delete", "platform/ua", input="y\nn\nn\nn\n")
    assert deleted.returncode == 0, deleted.stderr
    assert "team 'platform/ua': 1 subteam, 3 members" in deleted.stdout


def test_members_and_subteams_cannot_share_an_address(
    verp: Verp, tmp_path: Path
) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    env = _spawning_tmux(tmp_path, work.parent / "data")
    assert (
        verp(
            "_pi", "team_create_subteam", "--", lead, "logs", "b", extra_env=env
        ).returncode
        == 0
    )
    _start(verp, "abc-1")

    joined = verp("_pi", "team_join", "abc-1", "platform/logs")
    assert joined.returncode == 1
    assert (
        "'platform/logs' is a team. To add a member to it, give the member's name too, eg. 'platform/logs/<name>'."
        in joined.stderr
    )
    attached = verp("team", "attach", "platform", "abc-1", "--name", "logs")
    assert (
        attached.returncode == 1
        and "'platform/logs' is a team" in attached.stderr
    )
    assert (
        verp("_pi", "team_join", "abc-1", "platform/logs/flag").returncode == 0
    )

    # The other way round.
    assert (
        verp(
            "_pi",
            "team_spawn",
            "--brief",
            "b",
            "--",
            lead,
            "docs",
            extra_env=env,
        ).returncode
        == 0
    )
    sub = verp(
        "_pi", "team_create_subteam", "--", lead, "docs", "b", extra_env=env
    )
    assert sub.returncode == 1
    assert "'platform/docs' is already a member of platform" in sub.stderr


def test_team_retire_deletes_the_project(verp: Verp, tmp_path: Path) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("team", "new", "platform").returncode == 0
    lead = _lead_session(verp)
    env = _spawning_tmux(tmp_path, work.parent / "data")
    assert (
        verp(
            "_pi",
            "team_spawn",
            "--brief",
            "b",
            "--",
            lead,
            "api",
            extra_env=env,
        ).returncode
        == 0
    )
    project = work / "platform" / "api"
    check = json.loads(
        verp("_pi", "team_retire", "--check", "--", lead, "api").stdout
    )
    assert check["project"] == "platform/api"
    assert check["path"] == str(project)

    # Anything that would be lost keeps the project.
    (project / "notes.txt").write_text("x")
    check = json.loads(
        verp("_pi", "team_retire", "--check", "--", lead, "api").stdout
    )
    assert check == {
        "problem": "platform/api has work that would be lost: non-repo file: notes.txt"
    }
    (project / "notes.txt").unlink()

    # So does sharing it with another member.
    _start(verp, "abc-1")
    with _db(verp) as conn:
        conn.execute(
            "UPDATE agents SET directory = ? WHERE session_id = 'abc-1'",
            (str(project),),
        )
    assert (
        verp("team", "attach", "platform", "abc-1", "--name", "pair").returncode
        == 0
    )
    with _db(verp) as conn:
        conn.execute(
            "UPDATE members SET cwd = ? WHERE name = 'pair'", (str(project),)
        )
    check = json.loads(
        verp("_pi", "team_retire", "--check", "--", lead, "api").stdout
    )
    assert check == {"problem": "other members work in platform/api"}
    assert verp("team", "detach", "platform/pair").returncode == 0

    result = verp("_pi", "team_retire", "--delete-project", "--", lead, "api")
    assert result.returncode == 0, result.stderr
    assert (
        result.stdout.strip()
        == "Retired platform/api and deleted its project platform/api."
    )
    assert not project.exists()
    assert "platform/api" not in verp("list").stdout

    # Leads' projects and subteams are never deleted this way.
    assert (
        verp(
            "_pi", "team_create_subteam", "--", lead, "ua", "b", extra_env=env
        ).returncode
        == 0
    )
    refused = verp(
        "_pi", "team_retire", "--delete-project", "--", lead, "ua/lead"
    )
    assert refused.returncode == 1 and "`verp team delete`" in refused.stderr
    with _db(verp) as conn:
        conn.execute(
            "UPDATE members SET cwd = ? WHERE name = 'pair'",
            (str(work / "platform" / "_"),),
        )
        conn.execute(
            "UPDATE members SET archived_at = NULL WHERE name = 'pair'"
        )
    check = json.loads(
        verp("_pi", "team_retire", "--check", "--", lead, "pair").stdout
    )
    assert check == {"problem": "platform/_ is a lead's project"}
