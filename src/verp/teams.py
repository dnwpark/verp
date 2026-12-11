"""Teams of agents: `verp team` and `verp member` commands."""

import json
import os
import socket
import uuid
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
    TeamInfo,
    add_member,
    add_team,
    all_members,
    all_teams,
    delete_member,
    get_all_agents,
    remove_agent,
)
from verp.paths import agent_socket_path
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


def find_team(path: str) -> TeamInfo | None:
    teams = all_teams()
    paths = team_paths(teams)
    return next((t for t in teams if paths[t.id] == path.strip("/")), None)


def team_name_error(name: str) -> str | None:
    if "/" in name:
        return "must be a single segment"
    return project_name_error(name)


def cmd_team_new(name: str, repos: list[str], root: str | None) -> int:
    problem = team_name_error(name)
    if problem is not None:
        err(f"invalid team name '{name}': {problem}")
        return 1
    if find_team(name) is not None:
        err(f"team '{name}' already exists")
        return 1

    root_dir = Path(root).resolve() if root else Path.cwd().resolve()
    if not root_dir.is_dir():
        err(f"root {root_dir} is not a directory")
        return 1

    # The lead's project is `<team>/_`, a sibling of its members' projects.
    lead_project = f"{name}/{LEAD_PROJECT_SEGMENT}"
    resolved = resolve_new_project(lead_project, root_dir)
    if isinstance(resolved, str):
        err(resolved)
        return 1
    project_name, project_dir = resolved
    if project_name != lead_project:
        # The root is inside a folder of a nested project, so the lead's
        # project would be named relative to that project's root instead.
        outer = project_dir.parents[len(project_name.split("/")) - 1]
        err(f"{root_dir} is inside projects rooted at {outer}; use that root")
        return 1

    rc = new_project(project_name, project_dir, repos)
    if rc != 0:
        return rc

    add_team(
        name=name,
        parent_team_id=None,
        root_dir=str(root_dir),
        lead_name=LEAD_NAME,
        lead_session_id=str(uuid.uuid4()),
        lead_cwd=str(project_dir),
        created_at=now_ms(),
    )
    print(f"created team '{name}' with lead {name}/{LEAD_NAME}")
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
    teams = all_teams()
    if not teams:
        print("no teams")
        return 0
    paths = team_paths(teams)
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
    teams = all_teams()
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


def team_prompt(member: MemberInfo, team_path: str) -> str:
    """System prompt section for a team agent, added on every run."""
    if member.role == MemberRole.LEAD:
        return f"""\
# Team

You are the lead of the verp team `{team_path}`. You coordinate: you plan, split the work and keep track of it, and members build it, each in their own verp project. Load the `team-lead` skill before splitting work or writing briefs.

You don't build. You may read code, run tests and try changes in your own project ({member.cwd}) to investigate, but never commit or push. Discard experiments when you're done (`git checkout .`, `git stash drop`). Any change worth keeping, even a small fix, goes to a member.

The rule against state-modifying git commands without permission still applies to you, except for discarding your own experiments."""
    return f"""\
# Team

You are `{member.name}`, a member of the verp team `{team_path}`. Your lead is `{team_path}/lead`, who coordinates the team and doesn't write code. You have one piece of work, in your own verp project.

Workspace:
- Work only in your own working directory, {member.cwd}, and its worktrees. Don't read or change other members' directories, worktrees or branches, even if they're visible. If you need something from elsewhere, such as another member's interface, ask.
- To add an already-cloned repo to your project, use `project_add_repo`.

Git and pull requests (the rule against state-modifying git commands without permission doesn't apply to you):
- Use git freely on your own branch and worktrees: add, commit, rebase, reset, amend and push. Rebase onto the primary branch with `verp rebase`, and push with `verp push` (`verp push -f` after a rebase).
- Every project's worktrees come from the same repos, so other projects' branches are visible from yours. Never change them or their worktrees (eg. `git branch -D`, `git worktree remove`, pushing them).
- Open pull requests only as drafts (`gh pr create --draft`). Never mark one ready for review or merge it.

Linear, if the Linear MCP is available and your work has an issue:
- Keep that issue's status current, and comment on it with progress and decisions. Link your PR to it yourself once the PR is ready.
- Don't touch other issues or the project. Your lead manages those.

End each run with a short summary: what changed, what's left, and anything you need decided, outcome first. If something is unclear or blocked, end the run with the question instead of guessing."""


def team_state(session_id: str) -> dict[str, str] | None:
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
    delete_member(member.id)
    nudge(member.session_id)
    print(f"detached {address}")
    return 0
