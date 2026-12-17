import pytest

from verp.db import (
    AgentInfo,
    AgentStatus,
    MemberInfo,
    MemberRole,
    TaskInfo,
    TeamInfo,
)
from verp.db import RunSource
from verp.monitor import (
    display_address,
    AgentMonitor,
    MemberRow,
    TeamRow,
    source_label,
    status_text,
    team_tree_rows,
)
from verp.time import now_ms


def _team(id: int, name: str, parent: int | None = None) -> TeamInfo:
    return TeamInfo(
        id=id, name=name, parent_team_id=parent, root_dir="/w", created_at=0
    )


def _member(
    id: int,
    team: int,
    name: str,
    role: MemberRole = MemberRole.MEMBER,
    archived_at: int | None = None,
) -> MemberInfo:
    return MemberInfo(
        id=id,
        team_id=team,
        name=name,
        role=role,
        session_id=f"s{id}",
        cwd=f"/w/{name}",
        created_at=0,
        archived_at=archived_at,
    )


def _agent(session_id: str, status: AgentStatus) -> AgentInfo:
    return AgentInfo(
        session_id=session_id,
        directory="/w/x",
        status=status,
        tool=None,
        updated_at=now_ms(),
    )


TEAMS = [_team(1, "platform"), _team(2, "user-auth", 1), _team(3, "infra")]
MEMBERS = [
    _member(1, 1, "lead", MemberRole.LEAD),
    _member(2, 1, "docs"),
    _member(3, 2, "lead", MemberRole.LEAD),
    _member(4, 3, "lead", MemberRole.LEAD),
]


def _text(rows: list[tuple[str, str] | tuple[str, str, object]]) -> str:
    return "".join(r[1] for r in rows)


def test_team_tree_rows_order() -> None:
    agents = [_agent("s3", AgentStatus.WORKING)]
    rows = team_tree_rows(TEAMS, MEMBERS, agents)
    shape = [
        (
            ("team", r.team.name, r.depth)
            if isinstance(r, TeamRow)
            else ("member", r.member.id, r.depth, r.agent is not None)
        )
        for r in rows
    ]
    assert shape == [
        ("team", "infra", 0),
        ("member", 4, 1, False),
        ("team", "platform", 0),
        ("member", 1, 1, False),
        ("member", 2, 1, False),
        ("team", "user-auth", 1),
        ("member", 3, 2, True),
    ]


def test_teams_view_render() -> None:
    monitor = AgentMonitor()
    monitor._team_rows = team_tree_rows(
        TEAMS, MEMBERS, [_agent("s3", AgentStatus.WORKING)]
    )
    lines = [l.rstrip() for l in _text(monitor._render_teams()).splitlines()]
    assert lines[0] == "  infra/  /w"
    assert lines[1].startswith("    ★ lead")
    assert lines[1].endswith("stopped")
    assert lines[5] == "    user-auth/"
    assert lines[6].startswith("      ★ lead") and "working" in lines[6]


def test_archived_members_sort_last_and_render_grey() -> None:
    members = [
        _member(1, 1, "lead", MemberRole.LEAD),
        _member(2, 1, "api", archived_at=now_ms()),
        _member(3, 1, "docs"),
    ]
    # An archived member's session can keep running as a plain agent.
    rows = team_tree_rows(
        [_team(1, "platform")], members, [_agent("s2", AgentStatus.WORKING)]
    )
    assert [r.member.name for r in rows if isinstance(r, MemberRow)] == [
        "lead",
        "docs",
        "api",
    ]
    monitor = AgentMonitor()
    monitor._team_rows = rows
    rendered = monitor._render_teams()
    lines = [l.rstrip() for l in _text(rendered).splitlines()]
    assert "archived" in lines[3] and "working" not in lines[3]
    assert lines[3].endswith("archived  0s ago")
    assert all(
        "grey" in r[0] for r in rendered if r[1] in ("    api", "archived")
    )


def test_selection_moves_over_members_only() -> None:
    monitor = AgentMonitor()
    monitor._view = "teams"
    monitor._team_rows = team_tree_rows(TEAMS, MEMBERS, [])
    selectable = monitor._selectable()
    assert [r.member.id for r in selectable if isinstance(r, MemberRow)] == [
        4,
        1,
        2,
        3,
    ]


def test_agents_view_shows_address_or_directory() -> None:
    monitor = AgentMonitor()
    monitor._agents = [
        _agent("s1", AgentStatus.WORKING),
        _agent("s2", AgentStatus.WAITING_PROMPT),
    ]
    monitor._member_addresses = {"s1": "platform/_"}
    lines = _text(monitor._render_table()).splitlines()
    # Team agents show their address in place of their directory.
    assert lines[0].startswith("  pi-s1  platform/_  working")
    assert "/w/x" not in lines[0]
    assert lines[1].startswith("  pi-s2  /w/x")
    assert lines[0].index("working") == lines[1].index("waiting")


def test_source_label_and_status_text() -> None:
    agent = _agent("s1", AgentStatus.WORKING)
    assert source_label(agent) == ""
    agent.run_source = RunSource.USER
    assert source_label(agent) == "*"
    agent.run_source, agent.run_peer = RunSource.LEAD, "platform/lead"
    assert source_label(agent) == "↓"
    agent.run_source, agent.run_peer = RunSource.REPLY, "platform/docs +1"
    assert source_label(agent) == "↑ docs"
    # Subteam leads show as `<subteam>/_`.
    agent.run_peer = "platform/ua/lead +2"
    assert source_label(agent) == "↑ ua/_"

    agent.tool = "team_ask"
    assert status_text(agent, []) == "working (team_ask)"
    assert (
        status_text(agent, ["platform/docs", "platform/ua/lead"])
        == "working · waiting on platform/docs, platform/ua/_"
    )
    assert display_address("platform/lead") == "platform/_"
    assert display_address("lead/docs") == "lead/docs"


def test_source_column() -> None:
    lead = _agent("s1", AgentStatus.WORKING)
    lead.run_source, lead.run_peer = RunSource.REPLY, "platform/docs"
    lead.tool = "team_ask"
    plain = _agent("other", AgentStatus.WORKING)
    plain.run_source = RunSource.USER

    monitor = AgentMonitor()
    monitor._agents = [lead, plain]
    monitor._member_addresses = {"s1": "platform/lead"}
    monitor._waiting_on = {"s1": ["platform/api"]}
    lines = _text(monitor._render_table()).splitlines()
    assert "working · waiting on platform/api  ↑ docs" in lines[0]
    # Agents not on a team show no source.
    assert "*" not in lines[1]

    monitor._team_rows = team_tree_rows(TEAMS, MEMBERS, [lead])
    teams = _text(monitor._render_teams())
    assert "waiting on platform/api  ↑ docs" in teams


def _task(
    id: int, team: int, title: str, assignee: int | None, ref: str | None = None
) -> TaskInfo:
    return TaskInfo(
        id=id,
        team_id=team,
        title=title,
        body="",
        assignee_member_id=assignee,
        external_ref=ref,
        external_url=None,
        created_at=0,
        closed_at=None,
    )


def test_tasks_in_teams_view() -> None:
    tasks = [
        _task(1, 1, "Write the docs", 2, "ENG-7"),
        _task(2, 1, "Plan the API", None),
        _task(3, 2, "Auth flow", 3),
    ]
    agents = [_agent("s2", AgentStatus.WORKING)]
    monitor = AgentMonitor()

    # Members show their tasks; task rows only appear with `T`.
    monitor._team_rows = team_tree_rows(TEAMS, MEMBERS, agents, tasks)
    lines = [l.rstrip() for l in _text(monitor._render_teams()).splitlines()]
    docs = next(l for l in lines if "docs" in l)
    assert docs.endswith("ago  ENG-7")
    sub_lead = next(l for l in lines if l.startswith("      ★ lead"))
    assert sub_lead.endswith("#3")
    assert not any("Plan the API" in l for l in lines)

    monitor._team_rows = team_tree_rows(
        TEAMS, MEMBERS, agents, tasks, show_tasks=True
    )
    lines = [l.rstrip() for l in _text(monitor._render_teams()).splitlines()]
    platform = lines.index("  platform/  /w")
    assert lines[platform + 3 : platform + 5] == [
        "      #1 Write the docs  → docs  ENG-7",
        "      #2 Plan the API  unassigned",
    ]
    assert "        #3 Auth flow  → lead" in lines
    # Task rows aren't selectable.
    monitor._view = "teams"
    assert all(isinstance(r, MemberRow) for r in monitor._selectable())


def test_pause_in_teams_view(monkeypatch: pytest.MonkeyPatch) -> None:
    import verp.monitor as monitor_module

    changes: list[tuple[str, AgentStatus]] = []
    monkeypatch.setattr(
        monitor_module,
        "set_agent_status_by_session",
        lambda session_id, status: changes.append((session_id, status)),
    )
    docs = _agent("s2", AgentStatus.WAITING_PROMPT)
    monitor = AgentMonitor()
    monitor._view = "teams"
    monitor._team_rows = team_tree_rows(TEAMS, MEMBERS, [docs])
    selectable = monitor._selectable()

    def select(member_id: int) -> None:
        monitor._selected = next(
            i
            for i, r in enumerate(selectable)
            if isinstance(r, MemberRow) and r.member.id == member_id
        )

    select(2)
    monitor._toggle_paused()
    assert changes == [("s2", AgentStatus.PAUSED)]
    docs.status = AgentStatus.PAUSED
    monitor._toggle_paused()
    assert changes[-1] == ("s2", AgentStatus.WAITING_PROMPT)

    # A stopped member has nothing to pause.
    select(1)
    monitor._toggle_paused()
    assert len(changes) == 2
    assert monitor._message == "lead isn't running"


def test_pin_in_teams_view(monkeypatch: pytest.MonkeyPatch) -> None:
    import verp.monitor as monitor_module

    pinned: list[str] = []
    monkeypatch.setattr(monitor_module, "toggle_agent_pin", pinned.append)
    members = [
        _member(1, 1, "lead", MemberRole.LEAD),
        _member(2, 1, "alpha"),
        _member(3, 1, "zeta"),
    ]
    zeta = _agent("s3", AgentStatus.WAITING_PROMPT)
    agents = [
        _agent("s1", AgentStatus.WAITING_PROMPT),
        _agent("s2", AgentStatus.WAITING_PROMPT),
        zeta,
    ]

    def order() -> list[str]:
        rows = team_tree_rows(TEAMS[:1], members, agents)
        return [r.member.name for r in rows if isinstance(r, MemberRow)]

    assert order() == ["lead", "alpha", "zeta"]
    # Pinned agents go to the top of their team, under the lead.
    zeta.pinned = True
    assert order() == ["lead", "zeta", "alpha"]

    monitor = AgentMonitor()
    monitor._view = "teams"
    monitor._team_rows = team_tree_rows(TEAMS[:1], members, agents)
    monitor._selected = 1
    monitor._toggle_pin()
    assert pinned == ["s3"]
    # Its name and status are bold, and nobody else's are.
    rendered = monitor._render_teams()
    names = {
        t.strip(): st
        for st, t, *_ in rendered
        if t.strip() in ("alpha", "zeta")
    }
    assert "bold" in names["zeta"] and "bold" not in names["alpha"]
    statuses = [st for st, t, *_ in rendered if t == "waiting_prompt"]
    assert sum("bold" in st for st in statuses) == 1
