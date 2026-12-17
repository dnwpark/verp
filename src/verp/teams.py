"""Teams of agents: `verp team` and `verp member` commands."""

import json
import os
import socket
import sqlite3
import string
import uuid
from datetime import datetime
from pathlib import Path

from verp.agent import format_age, short_id
from verp.commands import (
    err,
    find_one_agent,
    new_project,
    project_name_error,
    resolve_new_project,
)
from verp.db import (
    AgentInfo,
    MemberInfo,
    MemberRole,
    MessageInfo,
    MessageKind,
    Outcome,
    TeamInfo,
    add_member,
    add_message,
    add_team,
    archive_member,
    all_members,
    all_teams,
    get_all_agents,
    get_message,
    member_messages,
    outstanding_messages,
    remove_agent,
    take_reply,
    take_undelivered_messages,
)
from verp.paths import agent_socket_path
from verp.settings import get_setting
from verp.pi_terminal import cmd_pi
from verp.status import console
from verp.time import now_ms

LEAD_NAME = "lead"
LEAD_PROJECT_SEGMENT = "_"


def team_paths(teams: list[TeamInfo]) -> dict[int, str]:
    """Each team's path, eg. `platform/user-auth`, keyed by team id."""
    by_id = {t.id: t for t in teams}
    paths: dict[int, str] = {}

    def path(team: TeamInfo) -> str:
        if team.id not in paths:
            parent = (
                None
                if team.parent_team_id is None
                else by_id[team.parent_team_id]
            )
            paths[team.id] = (
                team.name if parent is None else f"{path(parent)}/{team.name}"
            )
        return paths[team.id]

    for team in teams:
        path(team)
    return paths


def active_teams() -> list[TeamInfo]:
    return [t for t in all_teams() if t.archived_at is None]


def find_team(path: str, include_archived: bool = False) -> TeamInfo | None:
    teams = all_teams()
    paths = team_paths(teams)
    return next(
        (
            t
            for t in teams
            if paths[t.id] == path.strip("/")
            and (include_archived or t.archived_at is None)
        ),
        None,
    )


def subteam_ids(team: TeamInfo, teams: list[TeamInfo]) -> list[int]:
    """`team` and every team below it."""
    paths = team_paths(teams)
    path = paths[team.id]
    return [
        t.id
        for t in teams
        if paths[t.id] == path or paths[t.id].startswith(f"{path}/")
    ]


def team_name_error(name: str) -> str | None:
    if "/" in name:
        return "must be a single segment"
    return project_name_error(name)


def create_team(
    name: str,
    parent: TeamInfo | None,
    root_dir: Path,
    repos: list[str],
    brief: str,
) -> str | None:
    """Create team `name`, under `parent` if given, with its lead project
    `<team path>/_` and its lead. Returns why it can't, if so. The project's
    output goes to stdout and errors to stderr."""
    problem = team_name_error(name)
    if problem is not None:
        return f"invalid team name '{name}': {problem}"
    path = (
        name
        if parent is None
        else f"{team_paths(all_teams())[parent.id]}/{name}"
    )
    existing = find_team(path, include_archived=True)
    if existing is not None and existing.archived_at is not None:
        return (
            f"a retired team is still named '{path}'. `verp team delete {path}`"
            " frees the name."
        )
    if existing is not None:
        return f"team '{path}' already exists"
    # A subteam and a member with the same name would share an address.
    if parent is not None and any(
        m.team_id == parent.id and m.name == name for m in all_members()
    ):
        return f"'{path}' is already a member of {team_paths(all_teams())[parent.id]}"
    if not root_dir.is_dir():
        return f"root {root_dir} is not a directory"

    # The lead's project is `<team>/_`, a sibling of its members' projects.
    lead_project = f"{path}/{LEAD_PROJECT_SEGMENT}"
    resolved = resolve_new_project(lead_project, root_dir)
    if isinstance(resolved, str):
        return resolved
    project_name, project_dir = resolved
    if project_name != lead_project:
        # The root is inside a folder of a nested project, so the lead's
        # project would be named relative to that project's root instead.
        outer = project_dir.parents[len(project_name.split("/")) - 1]
        return f"{root_dir} is inside projects rooted at {outer}; use that root"

    if new_project(project_name, project_dir, repos) != 0:
        return f"couldn't create the project {project_name}"

    add_team(
        name=name,
        parent_team_id=None if parent is None else parent.id,
        root_dir=str(root_dir),
        lead_name=LEAD_NAME,
        lead_session_id=str(uuid.uuid4()),
        lead_cwd=str(project_dir),
        created_at=now_ms(),
        brief=brief.strip(),
    )
    return None


def cmd_team_new(
    name: str, repos: list[str], root: str | None, brief: str = ""
) -> int:
    root_dir = Path(root).resolve() if root else Path.cwd().resolve()
    problem = create_team(name, None, root_dir, repos, brief)
    if problem is not None:
        err(problem)
        return 1
    print(f"created team '{name}' with lead {name}/{LEAD_NAME}")
    return 0


def cmd_team_delete(path: str) -> int:
    """Delete a team, its subteams and their records, then offer to delete
    each of their projects."""
    from verp.commands import delete_project_interactively
    from verp.db import all_project_infos, delete_team_records, team_tasks

    team = find_team(path, include_archived=True)
    if team is None:
        err(f"no team '{path}'")
        return 1
    teams = all_teams()
    paths = team_paths(teams)
    path = paths[team.id]
    ids = subteam_ids(team, teams)
    members = [
        m for m in all_members(include_archived=True) if m.team_id in ids
    ]
    running = [
        f"{paths[m.team_id]}/{m.name}"
        for m in members
        if m.archived_at is None and running_agent(m) is not None
    ]
    if running:
        err(f"stop these members first: {', '.join(running)}")
        return 1

    tasks = sum(len(team_tasks(i)) for i in ids)
    subteams = len(ids) - 1
    print(
        f"team '{path}': {subteams} subteam{'s' if subteams != 1 else ''},"
        f" {len(members)} member{'s' if len(members) != 1 else ''},"
        f" {tasks} task{'s' if tasks != 1 else ''}, and their messages"
    )
    if input("delete these records? [y/N] ").strip().lower() != "y":
        print("aborted")
        return 1
    delete_team_records(ids)
    print(f"deleted team '{path}'")

    root = Path(team.root_dir)
    projects = [p for p in all_project_infos() if p.name.startswith(f"{path}/")]
    for project in projects:
        print()
        delete_project_interactively(project)
    # Remove the team's folders that are now empty.
    for folder in sorted(
        (d for d in (root / path).rglob("*") if d.is_dir()),
        key=lambda d: len(d.parts),
        reverse=True,
    ):
        try:
            folder.rmdir()
        except OSError:
            pass
    try:
        (root / path).rmdir()
    except OSError:
        pass
    return 0


def _member_state(
    member: MemberInfo, agents: dict[str, AgentInfo]
) -> tuple[str, str]:
    """(state, age) for display. A member is stopped unless an agent has
    its session."""
    agent = agents.get(member.session_id)
    if agent is None:
        return "stopped", ""
    status = f"{agent.status} ({agent.tool})" if agent.tool else agent.status
    return status, format_age(agent.updated_at)


def cmd_team_list() -> int:
    teams = active_teams()
    if not teams:
        print("no teams")
        return 0
    paths = team_paths(all_teams())
    members = all_members()
    for team in sorted(teams, key=lambda t: paths[t.id]):
        count = sum(1 for m in members if m.team_id == team.id)
        noun = "member" if count == 1 else "members"
        console.print(
            f"  [bold]{paths[team.id]}[/bold]  [grey70]{team.root_dir}"
            f"  {count} {noun}[/grey70]",
            soft_wrap=True,
        )
    return 0


def cmd_team_tree() -> int:
    teams = active_teams()
    if not teams:
        print("no teams")
        return 0
    members = all_members()
    agents = {a.session_id: a for a in get_all_agents()}

    def show(team: TeamInfo, depth: int) -> None:
        indent = "  " * depth
        console.print(f"{indent}[bold]{team.name}/[/bold]")
        team_members = sorted(
            (m for m in members if m.team_id == team.id),
            key=lambda m: (m.role != MemberRole.LEAD, m.name),
        )
        for member in team_members:
            state, age = _member_state(member, agents)
            mark = "★ " if member.role == MemberRole.LEAD else "  "
            style = "grey70" if state == "stopped" else "green"
            console.print(
                f"{indent}  {mark}{member.name}  [{style}]{state}[/{style}]"
                + (f"  [grey70]{age}[/grey70]" if age else "")
            )
        for child in sorted(
            (t for t in teams if t.parent_team_id == team.id),
            key=lambda t: t.name,
        ):
            show(child, depth + 1)

    for i, team in enumerate(
        sorted(
            (t for t in teams if t.parent_team_id is None),
            key=lambda t: t.name,
        )
    ):
        if i:
            print()
        console.print(f"[grey70]{team.root_dir}[/grey70]", soft_wrap=True)
        show(team, 1)
    return 0


_PROMPTS_DIR = Path(__file__).parent / "_prompts"


def team_prompt(member: MemberInfo, team_path: str) -> str:
    """System prompt section for a team agent, added on every run."""
    name = "team_lead" if member.role == MemberRole.LEAD else "team_member"
    template = string.Template((_PROMPTS_DIR / f"{name}.md").read_text())
    return template.substitute(
        team_path=team_path, name=member.name, cwd=member.cwd
    ).rstrip()


def team_tools(member: MemberInfo) -> list[str]:
    """The team tools the pi extension activates for `member`."""
    if member.role == MemberRole.LEAD:
        return [
            "team_list",
            "team_status",
            "team_peek",
            "team_send",
            "team_ask",
            "team_history",
            "task_add",
            "task_list",
            "task_close",
            "task_link",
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
    return ["task_get"]


def team_state(session_id: str) -> dict[str, str | list[str] | bool] | None:
    """The membership of `session_id`, as the pi extension sees it."""
    teams = all_teams()
    paths = team_paths(teams)
    member = next(
        (m for m in all_members() if m.session_id == session_id), None
    )
    if member is None:
        return None
    return {
        "team": paths[member.team_id],
        "name": member.name,
        "role": member.role,
        "prompt": team_prompt(member, paths[member.team_id]),
        "tools": team_tools(member),
        "confirm_spawn": get_setting("team.confirm_spawn"),
    }


def nudge(session_id: str) -> None:
    """Tell the pi process running `session_id`, if any, to refetch its
    team state."""
    agent = next(
        (a for a in get_all_agents() if a.session_id == session_id), None
    )
    if agent is None or agent.verp_pid is None:
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            s.connect(str(agent_socket_path(agent.verp_pid)))
            s.sendall(b"check\n")
    except OSError:
        pass


def ask_agent(
    agent: AgentInfo, request: dict[str, str], timeout: float
) -> dict[str, object]:
    """Send `request` to the pi process running `agent` and wait for its
    answer. Raises ValueError if it can't be reached or doesn't answer."""
    if agent.verp_pid is None:
        raise ValueError("the agent has no verp process recorded")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(agent_socket_path(agent.verp_pid)))
            s.sendall((json.dumps(request) + "\n").encode())
            data = b""
            while chunk := s.recv(4096):
                data += chunk
    except OSError as e:
        raise ValueError(f"couldn't reach the agent: {e}")
    try:
        answer = json.loads(data)
    except ValueError:
        raise ValueError("the agent didn't answer")
    if not isinstance(answer, dict):
        raise ValueError("the agent didn't answer")
    return answer


def find_member(address: str) -> tuple[TeamInfo, MemberInfo] | None:
    """Find a member by `<team path>/<member>`, eg. `platform/lead`."""
    team_path, _, name = address.strip("/").rpartition("/")
    team = find_team(team_path) if team_path else None
    if team is None:
        return None
    member = next(
        (m for m in all_members() if m.team_id == team.id and m.name == name),
        None,
    )
    return None if member is None else (team, member)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def running_agent(member: MemberInfo) -> AgentInfo | None:
    """The agent running `member`'s session, if any.

    Rows left behind by a `verp pi` that died without cleaning up are
    removed.
    """
    agent = next(
        (a for a in get_all_agents() if a.session_id == member.session_id),
        None,
    )
    if agent is None:
        return None
    if agent.verp_pid is not None and not _pid_alive(agent.verp_pid):
        remove_agent(agent.session_id)
        return None
    return agent


def _reachable(
    lead: MemberInfo, members: list[MemberInfo], teams: list[TeamInfo]
) -> list[MemberInfo]:
    """Who `lead` can see and message: the other members of its team, and
    the leads of its direct subteams."""
    subteams = {t.id for t in teams if t.parent_team_id == lead.team_id}
    return [
        m
        for m in members
        if (m.team_id == lead.team_id and m.id != lead.id)
        or (m.team_id in subteams and m.role == MemberRole.LEAD)
    ]


def _session_lead(session_id: str, tool: str) -> MemberInfo:
    """The lead on `session_id`. Raises ValueError if it isn't one."""
    member = next(
        (m for m in all_members() if m.session_id == session_id), None
    )
    if member is None or member.role != MemberRole.LEAD:
        raise ValueError(f"{tool} is only available to team leads")
    return member


def _find_reachable(
    lead: MemberInfo, name: str, members: list[MemberInfo]
) -> MemberInfo:
    """The member of `members` that `lead` can reach by `name`, a name
    relative to the lead's team or a full address. Active members win over
    archived ones with the same address. Raises ValueError if there's none.
    """
    teams = all_teams()
    paths = team_paths(teams)
    own = paths[lead.team_id]
    wanted = name.strip().strip("/")
    matches = [
        m
        for m in _reachable(lead, members, teams)
        if f"{paths[m.team_id]}/{m.name}" in (wanted, f"{own}/{wanted}")
    ]
    if not matches:
        raise ValueError(
            f"'{name}' isn't one of your members or subteam leads."
            " Use team_list to see them."
        )
    return min(matches, key=lambda m: (m.archived_at is not None, -m.id))


def resolve_stopped() -> None:
    """Give a `stopped` reply to every outstanding send whose receiver has
    no live agent, so its lead isn't left waiting."""
    members = {m.id: m for m in all_members(include_archived=True)}
    for message in outstanding_messages():
        receiver = members.get(message.to_member_id)
        if receiver is not None and running_agent(receiver) is not None:
            continue
        try:
            add_message(
                from_member_id=message.to_member_id,
                to_member_id=message.from_member_id,
                kind=MessageKind.REPLY,
                body="",
                created_at=now_ms(),
                in_reply_to=message.id,
                outcome=Outcome.STOPPED,
            )
        except sqlite3.IntegrityError:
            continue
        sender = members.get(message.from_member_id)
        if sender is not None:
            nudge(sender.session_id)


def send_message(
    session_id: str, to: str, body: str, kind: MessageKind = MessageKind.SEND
) -> tuple[str, int]:
    """Send `body` from the lead on `session_id` to `to`, a member's name
    or address. `kind` is `send` or `ask`. Returns the receiver's address
    and the message's ID.

    Raises ValueError if the message can't be sent.
    """
    lead = _session_lead(session_id, f"team_{kind}")
    target = _find_reachable(lead, to, all_members())
    address = _addresses()[target.id]
    if not body.strip():
        raise ValueError("the message is empty")
    resolve_stopped()
    if running_agent(target) is None:
        raise ValueError(
            f"{address} is stopped. Ask the user to resume it, and don't"
            " try to work around this."
        )
    if any(
        m.from_member_id == lead.id and m.to_member_id == target.id
        for m in outstanding_messages()
    ):
        raise ValueError(
            f"{address} is still working on your previous message. Wait for"
            " its reply before sending another."
        )
    message_id = add_message(
        from_member_id=lead.id,
        to_member_id=target.id,
        kind=kind,
        body=body,
        created_at=now_ms(),
    )
    nudge(target.session_id)
    return address, message_id


def _message_json(
    message: MessageInfo, addresses: dict[int, str]
) -> dict[str, str | int | None]:
    original = (
        None
        if message.in_reply_to is None
        else get_message(message.in_reply_to)
    )
    re = None
    if original is not None:
        # The first line of the message a reply answers.
        line = original.body.strip().split("\n")[0]
        re = line if len(line) <= 80 else line[:79] + "…"
    return {
        "id": message.id,
        "kind": message.kind,
        "from": addresses.get(message.from_member_id, "unknown"),
        "body": message.body,
        "outcome": message.outcome,
        "re": re,
    }


def _addresses() -> dict[int, str]:
    """Every member's address, including archived members."""
    paths = team_paths(all_teams())
    return {
        m.id: f"{paths[m.team_id]}/{m.name}"
        for m in all_members(include_archived=True)
    }


def take_ask_reply(
    session_id: str, message_id: int
) -> dict[str, str | int | None] | None:
    """The reply to the lead's message `message_id`, marked delivered, or
    None if there's none yet.

    Raises ValueError if the message wasn't sent by `session_id`.
    """
    message = get_message(message_id)
    sender = next(
        (
            m
            for m in all_members(include_archived=True)
            if message is not None and m.id == message.from_member_id
        ),
        None,
    )
    if message is None or sender is None or sender.session_id != session_id:
        raise ValueError(f"message {message_id} wasn't sent by this session")
    resolve_stopped()
    reply = take_reply(message_id, now_ms())
    return None if reply is None else _message_json(reply, _addresses())


def take_inbox(session_id: str) -> list[dict[str, str | int | None]]:
    """Messages waiting for the member on `session_id`, marked delivered."""
    member = next(
        (m for m in all_members() if m.session_id == session_id), None
    )
    if member is None:
        return []
    resolve_stopped()
    messages = take_undelivered_messages(member.id, now_ms())
    if not messages:
        return []
    addresses = _addresses()
    return [_message_json(m, addresses) for m in messages]


def record_reply(
    session_id: str, message_id: int, outcome: Outcome, body: str
) -> None:
    """Record the reply to message `message_id` from the member on
    `session_id`, and nudge the sender.

    Raises ValueError if the message isn't an unanswered send or ask to
    this session.
    """
    message = get_message(message_id)
    members = {m.id: m for m in all_members(include_archived=True)}
    receiver = None if message is None else members.get(message.to_member_id)
    if (
        message is None
        or message.kind == MessageKind.REPLY
        or receiver is None
        or receiver.session_id != session_id
    ):
        raise ValueError(f"message {message_id} wasn't sent to this session")
    try:
        add_message(
            from_member_id=message.to_member_id,
            to_member_id=message.from_member_id,
            kind=MessageKind.REPLY,
            body=body,
            created_at=now_ms(),
            in_reply_to=message.id,
            outcome=outcome,
        )
    except sqlite3.IntegrityError:
        raise ValueError(f"message {message_id} already has a reply")
    sender = members.get(message.from_member_id)
    if sender is not None:
        nudge(sender.session_id)


def format_history(
    messages: list[MessageInfo],
    addresses: dict[int, str],
    max_body: int | None = None,
) -> str:
    """Messages as text, one block each: when, who to whom, what kind, and
    the body indented below. Bodies longer than `max_body` are cut."""
    blocks = []
    for m in messages:
        when = datetime.fromtimestamp(m.created_at / 1000).strftime(
            "%Y-%m-%d %H:%M"
        )
        sender = addresses.get(m.from_member_id, "unknown")
        receiver = addresses.get(m.to_member_id, "unknown")
        if m.kind == MessageKind.REPLY:
            what = f"reply to #{m.in_reply_to} ({m.outcome})"
        else:
            what = f"{m.kind} #{m.id}"
        body = m.body
        if max_body is not None and len(body) > max_body:
            body = (
                body[:max_body]
                + f"\n[{len(m.body) - max_body} more characters]"
            )
        lines = [f"{when}  {sender} → {receiver}  {what}"]
        lines += [f"    {line}" for line in body.splitlines()]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def member_history(address: str) -> str:
    """Every message to or from the member at `address`. Raises
    ValueError if there's no such member."""
    found = find_member(address)
    if found is None:
        raise ValueError(f"no member '{address}'")
    return history_text(found[1])


def history_text(member: MemberInfo) -> str:
    """Every message to or from `member`."""
    addresses = _addresses()
    messages = member_messages(member.id)
    if not messages:
        return f"{addresses[member.id]} has no messages."
    return format_history(messages, addresses)


def team_history(session_id: str, member: str, limit: int) -> str:
    """The last `limit` messages between the lead on `session_id` and
    `member`, for the `team_history` tool. Raises ValueError if the lead
    can't see that member."""
    lead = _session_lead(session_id, "team_history")
    # Archived members' history stays readable.
    target = _find_reachable(lead, member, all_members(include_archived=True))
    messages = [
        m
        for m in member_messages(target.id)
        if lead.id in (m.from_member_id, m.to_member_id)
    ][-limit:]
    address = _addresses()[target.id]
    if not messages:
        return f"You and {address} haven't exchanged any messages."
    return format_history(messages, _addresses(), max_body=4000)


def team_list(session_id: str) -> str:
    """The `team_list` tool's output for the lead on `session_id`: its
    team's members and its subteams' leads, with their state.

    Raises ValueError if the session isn't a lead.
    """
    lead = _session_lead(session_id, "team_list")
    resolve_stopped()
    members = all_members()
    teams = all_teams()
    paths = team_paths(teams)
    waiting = {
        m.to_member_id
        for m in outstanding_messages()
        if m.from_member_id == lead.id
    }
    listed = sorted(
        _reachable(lead, members, teams),
        key=lambda m: (m.team_id != lead.team_id, paths[m.team_id], m.name),
    )
    if not listed:
        return (
            "No members yet. The user adds them, eg. with"
            f" `/team join {paths[lead.team_id]}/<name>` in a pi session, so"
            " ask the user when you need one."
        )
    rows = []
    for member in listed:
        agent = running_agent(member)
        if agent is None:
            state, age = "stopped", ""
        else:
            state, age = _member_state(member, {agent.session_id: agent})
        if member.id in waiting:
            state += ", on your message"
        address = f"{paths[member.team_id]}/{member.name}"
        rows.append((address, state, age, member.cwd))
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    return "\n".join(
        "  ".join(
            [*(cell.ljust(w) for cell, w in zip(row[:3], widths)), row[3]]
        )
        for row in rows
    )


def cmd_member_history(address: str) -> int:
    try:
        print(member_history(address))
    except ValueError as e:
        err(str(e))
        return 1
    return 0


def cmd_member_resume(address: str) -> int:
    found = find_member(address)
    if found is None:
        err(f"no member '{address}'")
        return 1
    _, member = found
    if running_agent(member) is not None:
        err(f"'{address}' is already running")
        return 1
    cwd = Path(member.cwd)
    if not cwd.is_dir():
        err(f"'{address}' works in {cwd}, which no longer exists")
        return 1

    # `--session-id` opens the session with this ID in the cwd, or creates
    # it if the member was never started.
    os.chdir(cwd)
    return cmd_pi(["--session-id", member.session_id])


def _new_member_error(team_path: str, name: str) -> TeamInfo | str:
    """The team to add member `name` to, or why it can't be added."""
    team = find_team(team_path)
    if team is None:
        return f"no team '{team_path}'"
    problem = team_name_error(name)
    if problem is not None:
        return f"invalid member name '{name}': {problem}"
    if any(m.team_id == team.id and m.name == name for m in all_members()):
        return f"'{team_path}/{name}' already exists"
    # A member and a subteam with the same name would share an address.
    if find_team(f"{team_path}/{name}", include_archived=True) is not None:
        return (
            f"'{team_path}/{name}' is a team. To add a member to it, give the"
            f" member's name too, eg. '{team_path}/{name}/<name>'."
        )
    return team


def _member_with_session(session_id: str) -> str | None:
    """Address of the member on `session_id`, if any."""
    paths = team_paths(all_teams())
    return next(
        (
            f"{paths[m.team_id]}/{m.name}"
            for m in all_members()
            if m.session_id == session_id
        ),
        None,
    )


def attach_agent(agent: AgentInfo, team_path: str, name: str) -> str | None:
    """Add a running agent to a team as member `name`. Returns why it
    can't be added, if so."""
    if agent.ephemeral:
        return "this session isn't saved, so it can't join a team"
    existing = _member_with_session(agent.session_id)
    if existing is not None:
        return f"this session is already {existing}"
    team = _new_member_error(team_path, name)
    if isinstance(team, str):
        return team
    add_member(
        team_id=team.id,
        name=name,
        role=MemberRole.MEMBER,
        session_id=agent.session_id,
        cwd=agent.directory,
        created_at=now_ms(),
    )
    nudge(agent.session_id)
    return None


def join_team(session_id: str, address: str) -> str | None:
    """Attach the agent on `session_id` as `<team>/<name>`. Returns why it
    can't be attached, if so."""
    team_path, _, name = address.strip().strip("/").rpartition("/")
    if not team_path or not name:
        return f"'{address}' isn't <team>/<name>"
    agent = next(
        (a for a in get_all_agents() if a.session_id == session_id), None
    )
    if agent is None:
        return "this session isn't registered with verp"
    return attach_agent(agent, team_path, name)


def cmd_team_attach(team_path: str, fragment: str, name: str) -> int:
    agent = find_one_agent(fragment)
    if isinstance(agent, str):
        err(agent)
        return 1
    problem = attach_agent(agent, team_path, name)
    if problem is not None:
        err(problem)
        return 1
    print(f"attached {short_id(agent.session_id)} as {team_path}/{name}")
    return 0


def pi_sessions_dir() -> Path:
    if "PI_CODING_AGENT_SESSION_DIR" in os.environ:
        return Path(os.environ["PI_CODING_AGENT_SESSION_DIR"])
    agent_dir = os.environ.get("PI_CODING_AGENT_DIR")
    if agent_dir:
        return Path(agent_dir) / "sessions"
    return Path.home() / ".pi" / "agent" / "sessions"


def find_session(fragment: str) -> tuple[str, str] | str:
    """(session id, cwd) of the saved pi session whose ID starts with
    `fragment`, or an error message.

    Session files are `<sessions dir>/<cwd>/<timestamp>_<id>.jsonl`, and
    their first line is a header with the session's `id` and `cwd`.
    """
    matches = sorted(pi_sessions_dir().glob(f"*/*_{fragment}*.jsonl"))
    if not matches:
        return f"no saved pi session '{fragment}'"
    if len(matches) > 1:
        return f"'{fragment}' matches {len(matches)} sessions"
    try:
        with matches[0].open() as f:
            header = json.loads(f.readline())
        return str(header["id"]), str(header["cwd"])
    except (OSError, ValueError, KeyError):
        return f"can't read session header in {matches[0]}"


def cmd_member_new(team_path: str, session_prefix: str, name: str) -> int:
    found = find_session(session_prefix)
    if isinstance(found, str):
        err(found)
        return 1
    session_id, cwd = found
    existing = _member_with_session(session_id)
    if existing is not None:
        err(f"this session is already {existing}")
        return 1
    team = _new_member_error(team_path, name)
    if isinstance(team, str):
        err(team)
        return 1
    add_member(
        team_id=team.id,
        name=name,
        role=MemberRole.MEMBER,
        session_id=session_id,
        cwd=cwd,
        created_at=now_ms(),
    )
    nudge(session_id)
    print(f"added {short_id(session_id)} as {team_path}/{name}")
    return 0


def cmd_team_detach(address: str) -> int:
    found = find_member(address)
    if found is None:
        err(f"no member '{address}'")
        return 1
    _, member = found
    if member.role == MemberRole.LEAD:
        err("leads can't be detached")
        return 1
    archive_member(member.id, now_ms())
    nudge(member.session_id)
    print(f"detached {address}")
    return 0
