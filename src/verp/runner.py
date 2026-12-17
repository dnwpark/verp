"""Running members in tmux: one session per top-level team (`verp-<team>`),
one window per member, on verp's own tmux server (`tmux -L verp`) so they
stay apart from your own tmux sessions."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from verp.db import (
    AgentInfo,
    MemberInfo,
    ProjectInfo,
    TeamInfo,
    TerminalInfo,
    all_members,
    all_teams,
)
from verp.teams import (
    _addresses,
    _find_reachable,
    _new_member_error,
    _session_lead,
    ask_agent,
    running_agent,
    send_message,
    team_paths,
)

_START_TIMEOUT = 20.0
TMUX_SERVER = "verp"


def _top_team(team_id: int, teams: list[TeamInfo]) -> TeamInfo:
    by_id = {t.id: t for t in teams}
    team = by_id[team_id]
    while team.parent_team_id is not None:
        team = by_id[team.parent_team_id]
    return team


def _verp_command() -> list[str]:
    """How to run this same verp from a new tmux window."""
    script = Path(sys.argv[0])
    if script.is_file():
        return [str(script.resolve())]
    return [sys.executable, "-c", "from verp.cli import main; main()"]


def _tmux(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["tmux", "-L", TMUX_SERVER, *args], capture_output=True, text=True
    )


def attach_command(window: str) -> str:
    """The command to watch a member's window, eg. `verp-platform:2`."""
    return f"tmux -L {TMUX_SERVER} attach -t {window}"


def start_in_tmux(member: MemberInfo) -> str:
    """Start `member` in a window of its top-level team's tmux session.
    Returns the window as a tmux target, eg. `verp-platform:2`.

    Raises ValueError if it can't be started.
    """
    if shutil.which("tmux") is None:
        raise ValueError("tmux isn't installed")
    address = _addresses()[member.id]
    if running_agent(member) is not None:
        raise ValueError(f"{address} is already running")
    if not Path(member.cwd).is_dir():
        raise ValueError(
            f"{address} works in {member.cwd}, which no longer exists"
        )

    teams = all_teams()
    top = _top_team(member.team_id, teams)
    session = f"verp-{top.name}"
    window = address.removeprefix(f"{team_paths(teams)[top.id]}/")
    # A tmux window gets the tmux server's environment, not this process's.
    env = []
    for key in ("PATH", "VERP_DATA_DIR"):
        if key in os.environ:
            env += ["-e", f"{key}={os.environ[key]}"]
    command = [*_verp_command(), "member", "resume", address]
    where = [
        "-c",
        member.cwd,
        "-n",
        window,
        "-P",
        "-F",
        "#{session_name}:#{window_index}",
    ]
    if _tmux("has-session", "-t", f"={session}").returncode == 0:
        result = _tmux(
            "new-window", "-d", "-t", f"={session}:", *where, *env, *command
        )
    else:
        result = _tmux(
            "new-session", "-d", "-s", session, *where, *env, *command
        )
    if result.returncode != 0:
        raise ValueError(
            f"couldn't start {address} in tmux: {result.stderr.strip()}"
        )
    return result.stdout.strip()


def wait_until_running(
    member: MemberInfo, timeout: float = _START_TIMEOUT
) -> AgentInfo | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        agent = running_agent(member)
        if agent is not None:
            return agent
        time.sleep(0.5)
    return None


def team_resume(session_id: str, member: str, message: str | None) -> str:
    """Start a stopped member in tmux, for the `team_resume` tool. With
    `message`, send it once the member is running."""
    lead = _session_lead(session_id, "team_resume")
    target = _find_reachable(lead, member, all_members())
    address = _addresses()[target.id]
    window = start_in_tmux(target)
    started = (
        f"Started {address} in tmux. The user can watch it with"
        f" `{attach_command(window)}`."
    )
    if not message or not message.strip():
        return started
    if wait_until_running(target) is None:
        return (
            f"{started} It hadn't registered after {_START_TIMEOUT:.0f}"
            " seconds, so your message wasn't sent. Send it once team_list"
            " shows it running."
        )
    send_message(session_id, address, message)
    return f"{started} Sent your message. Its reply will arrive as a message."


def stop_member(member: MemberInfo) -> bool:
    """Ask the pi process running `member` to shut down. Returns False if
    it isn't running."""
    agent = running_agent(member)
    if agent is None or agent.verp_pid is None:
        return False
    children = subprocess.run(
        ["pgrep", "-P", str(agent.verp_pid)], capture_output=True, text=True
    ).stdout.split()
    # pi aborts any run and shuts down cleanly on SIGTERM. If it isn't
    # there, stop the verp wrapper instead.
    targets = [int(pid) for pid in children] or [agent.verp_pid]
    for pid in targets:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    return True


def team_stop(session_id: str, member: str) -> str:
    lead = _session_lead(session_id, "team_stop")
    target = _find_reachable(lead, member, all_members())
    address = _addresses()[target.id]
    if not stop_member(target):
        raise ValueError(f"{address} isn't running")
    return (
        f"Stopped {address}. If it was working on your message, its reply"
        " says it was interrupted."
    )


def _tmux_window_for_tty(tty: str) -> str | None:
    """The verp tmux window whose pane has `tty`, eg. `verp-platform:2`."""
    result = _tmux(
        "list-panes", "-a", "-F", "#{pane_tty} #{session_name}:#{window_index}"
    )
    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        pane_tty, _, window = line.partition(" ")
        if pane_tty == tty:
            return window
    return None


# tmux knows each attached terminal by its terminfo name, which some
# terminals set to their own.
_TERMNAME_APPS = {"xterm-ghostty": "ghostty", "xterm-kitty": "kitty"}


def _attached_client(session: str) -> tuple[str, TerminalInfo | None] | None:
    """The TTY of the most recently active terminal attached to `session`,
    and which terminal app it is, if tmux can tell."""
    result = _tmux(
        "list-clients",
        "-t",
        f"={session}",
        "-F",
        "#{client_activity} #{client_tty} #{client_termname}",
    )
    if result.returncode != 0:
        return None
    clients = [line.split(" ") for line in result.stdout.splitlines()]
    clients = [c for c in clients if len(c) >= 2]
    if not clients:
        return None
    latest = max(clients, key=lambda c: int(c[0]) if c[0].isdigit() else 0)
    app = _TERMNAME_APPS.get(latest[2]) if len(latest) > 2 else None
    return latest[1], None if app is None else TerminalInfo(app=app, data={})


def _attach_argv(window: str) -> list[str]:
    """The attach command for a new terminal window, which may not have the
    user's PATH, and may be opened from inside tmux."""
    tmux = shutil.which("tmux") or "tmux"
    return [
        "env",
        "-u",
        "TMUX",
        tmux,
        "-L",
        TMUX_SERVER,
        "attach",
        "-t",
        window,
    ]


def focus_agent(
    agent: AgentInfo, opener: TerminalInfo | None = None
) -> str | None:
    """Bring forward the terminal showing `agent`. Returns why it couldn't,
    for the user, eg. the command to attach to its tmux window.

    An agent in verp's tmux has a pane's TTY, which no terminal focuser
    knows. Its window is selected instead, and the terminal attached to its
    session is focused. If none is attached, a new window of `opener`, the
    caller's terminal app, is opened on it where verp knows how.
    """
    from verp.focus import focus_by_tty, open_terminal, pid_to_tty

    if agent.verp_pid is None:
        return "the agent has no verp process recorded"
    tty = pid_to_tty(agent.verp_pid)
    if tty is None:
        return "couldn't find the agent's terminal"
    window = _tmux_window_for_tty(tty)
    if window is None:
        if focus_by_tty(tty, terminal=agent.terminal):
            return None
        return "couldn't focus the agent's terminal"
    client = _attached_client(window.split(":", 1)[0])
    if client is None:
        if open_terminal(_attach_argv(window), opener, agent.directory):
            return None
        return f"not open in a terminal: {attach_command(window)}"
    _tmux("select-window", "-t", window)
    if focus_by_tty(client[0], terminal=client[1]):
        return None
    return f"couldn't focus the terminal attached to {window}"


def team_spawn(
    session_id: str,
    name: str,
    repos: list[str],
    task_id: int | None,
    brief: str | None,
) -> str:
    """Create the project `<team>/<name>` and a member working in it, start
    it in tmux, and give it a task or a brief. Everything is checked before
    anything is created."""
    import contextlib
    import io
    import uuid

    from verp.commands import new_project, resolve_new_project
    from verp.db import MemberRole, add_member, team_tasks
    from verp.git import REPO_DIR
    from verp.tasks import task_assign
    from verp.time import now_ms

    lead = _session_lead(session_id, "team_spawn")
    teams = all_teams()
    team = next(t for t in teams if t.id == lead.team_id)
    path = team_paths(teams)[team.id]
    problem = _new_member_error(path, name)
    if isinstance(problem, str):
        raise ValueError(problem)
    if (task_id is None) == (not brief or not brief.strip()):
        raise ValueError("give either a task or a brief")
    if task_id is not None:
        task = next((t for t in team_tasks(team.id) if t.id == task_id), None)
        if task is None or task.closed_at is not None:
            raise ValueError(f"your team has no open task #{task_id}")
    missing = [r for r in repos if not (REPO_DIR / r).is_dir()]
    if missing:
        raise ValueError(
            f"repos not cloned: {', '.join(missing)}. Ask the user to clone them."
        )

    resolved = resolve_new_project(f"{path}/{name}", Path(team.root_dir))
    if isinstance(resolved, str):
        raise ValueError(resolved)
    project_name, project_dir = resolved
    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        rc = new_project(project_name, project_dir, repos)
    if rc != 0:
        raise ValueError(
            f"couldn't create the project: {output.getvalue().strip()}"
        )

    add_member(
        team_id=team.id,
        name=name,
        role=MemberRole.MEMBER,
        session_id=str(uuid.uuid4()),
        cwd=str(project_dir),
        created_at=now_ms(),
    )
    member = next(
        m for m in all_members() if m.team_id == team.id and m.name == name
    )
    address = f"{path}/{name}"
    window = start_in_tmux(member)
    created = (
        f"Created {address} in project {project_name} ({project_dir}) and"
        f" started it in tmux. The user can watch it with"
        f" `{attach_command(window)}`."
    )
    if wait_until_running(member) is None:
        return (
            f"{created} It hadn't registered after {_START_TIMEOUT:.0f}"
            " seconds, so it has no work yet. Give it its task or brief once"
            " team_list shows it running."
        )
    if task_id is not None:
        return f"{created} {task_assign(session_id, task_id, name)}"
    send_message(session_id, name, brief or "")
    return f"{created} Sent it the brief."


def team_create_subteam(
    session_id: str, name: str, repos: list[str], brief: str
) -> str:
    """Create subteam `name` under the lead's team, with its lead project
    and lead, start the lead in tmux and send it `brief`."""
    import contextlib
    import io

    from verp.git import REPO_DIR
    from verp.teams import LEAD_NAME, create_team, find_team

    lead = _session_lead(session_id, "team_create_subteam")
    teams = all_teams()
    parent = next(t for t in teams if t.id == lead.team_id)
    if not brief.strip():
        raise ValueError("the brief is empty")
    missing = [r for r in repos if not (REPO_DIR / r).is_dir()]
    if missing:
        raise ValueError(
            f"repos not cloned: {', '.join(missing)}. Ask the user to clone them."
        )
    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        problem = create_team(name, parent, Path(parent.root_dir), repos, brief)
    if problem is not None:
        detail = output.getvalue().strip()
        raise ValueError(problem + (f": {detail}" if detail else ""))

    path = f"{team_paths(all_teams())[parent.id]}/{name}"
    team = find_team(path)
    assert team is not None
    sub_lead = next(
        m for m in all_members() if m.team_id == team.id and m.name == LEAD_NAME
    )
    address = f"{path}/{LEAD_NAME}"
    window = start_in_tmux(sub_lead)
    created = (
        f"Created subteam {path}, with its lead {address} in"
        f" {sub_lead.cwd}, and started the lead in tmux. The user can watch"
        f" it with `{attach_command(window)}`."
    )
    if wait_until_running(sub_lead) is None:
        return (
            f"{created} It hadn't registered after {_START_TIMEOUT:.0f}"
            " seconds, so it hasn't had the brief. Send it once team_list"
            " shows it running."
        )
    send_message(session_id, f"{name}/{LEAD_NAME}", brief)
    return f"{created} Sent it the brief. Its reply will arrive as a message."


def _deletable_project(target: MemberInfo) -> ProjectInfo | str:
    """The project `target` works in, if deleting it loses nothing and
    takes nothing from anyone else, or why it can't be deleted."""
    from verp.commands import project_loss_warnings
    from verp.member_status import _project_for
    from verp.teams import LEAD_PROJECT_SEGMENT

    project = _project_for(Path(target.cwd))
    if project is None:
        return f"{target.cwd} isn't in a verp project"
    if project.name.rsplit("/", 1)[-1] == LEAD_PROJECT_SEGMENT:
        return f"{project.name} is a lead's project"
    others = [
        m
        for m in all_members()
        if m.id != target.id
        and (
            Path(m.cwd) == Path(project.path)
            or Path(m.cwd).is_relative_to(project.path)
        )
    ]
    if others:
        return f"other members work in {project.name}"
    warnings = project_loss_warnings(project)
    if warnings:
        return f"{project.name} has work that would be lost: " + "; ".join(
            warnings
        )
    return project


def team_retire_check(session_id: str, member: str) -> str:
    """Whether team_retire can delete the member's project, as JSON: the
    project, for the user to confirm, or the problem."""
    from verp.db import MemberRole

    lead = _session_lead(session_id, "team_retire")
    target = _find_reachable(lead, member, all_members())
    if target.role == MemberRole.LEAD:
        raise ValueError(
            f"{_addresses()[target.id]} leads a subteam, and team_retire"
            " doesn't delete subteams' projects. Ask the user to use"
            " `verp team delete`."
        )
    project = _deletable_project(target)
    if isinstance(project, str):
        return json.dumps({"problem": project})
    return json.dumps(
        {
            "project": project.name,
            "path": project.path,
            "branch": project.branch,
            "repos": project.repos,
        }
    )


def team_retire(
    session_id: str, member: str, delete_project: bool = False
) -> str:
    """Stop a member if it's running and archive it. Its project stays,
    unless `delete_project` and deleting it loses nothing."""
    from verp.commands import remove_project
    from verp.db import MemberRole, archive_member, team_tasks
    from verp.time import now_ms

    lead = _session_lead(session_id, "team_retire")
    target = _find_reachable(lead, member, all_members())
    address = _addresses()[target.id]
    if target.role == MemberRole.LEAD:
        if delete_project:
            raise ValueError(
                f"{address} leads a subteam, and team_retire doesn't delete"
                " subteams' projects. Ask the user to use `verp team delete`."
            )
        return _retire_subteam(target, address)
    if stop_member(target):
        # Give pi a moment to shut down and reply to any open message.
        deadline = time.monotonic() + 10
        while running_agent(target) is not None and time.monotonic() < deadline:
            time.sleep(0.3)
    archive_member(target.id, now_ms())
    result = f"Retired {address}. Its project {target.cwd} stays for review or merge."
    if delete_project:
        # Checked again now that the member has stopped, in case it wrote
        # something on the way out.
        project = _deletable_project(target)
        errors: list[str] = []

        def stop(error: str) -> bool:
            errors.append(error)
            return False

        if isinstance(project, str):
            result = (
                f"Retired {address}, but kept its project, since {project}."
            )
        elif remove_project(project, stop):
            result = (
                f"Retired {address} and deleted its project {project.name}."
            )
        else:
            result = (
                f"Retired {address}, but deleting its project {project.name}"
                f" failed: {errors[0]}"
            )
    open_tasks = [
        t
        for t in team_tasks(lead.team_id)
        if t.assignee_member_id == target.id and t.closed_at is None
    ]
    if open_tasks:
        ids = ", ".join(f"#{t.id}" for t in open_tasks)
        result += f" It still has open tasks {ids}. Reassign or close them."
    return result


_COMPACT_TIMEOUT = 9 * 60


def team_compact(session_id: str, member: str, focus: str | None) -> str:
    """Compact a member's conversation, waiting until it's done."""
    from verp.member_status import _tokens

    lead = _session_lead(session_id, "team_compact")
    target = _find_reachable(lead, member, all_members())
    address = _addresses()[target.id]
    agent = running_agent(target)
    if agent is None:
        raise ValueError(f"{address} is stopped")
    answer = ask_agent(agent, {"compact": focus or ""}, _COMPACT_TIMEOUT)
    error = answer.get("error")
    if error == "busy":
        raise ValueError(
            f"{address} is busy. Compact it once team_status shows it idle."
        )
    if error:
        raise ValueError(f"compacting {address} failed: {error}")
    before = answer.get("tokensBefore")
    after = answer.get("tokensAfter")
    result = f"Compacted {address}."
    if isinstance(before, int):
        result += f" Its context was {_tokens(before)} tokens"
        result += (
            f", and is about {_tokens(after)} now."
            if isinstance(after, int)
            else "."
        )
    return result


_HANDOFF_PROMPT = """\
Your lead is moving you to a fresh session to free up context. Write a \
handoff summary for your next session. Cover what you're working on, what's \
done and what's left, key decisions and why, anything that tripped you up, \
the state of your branches and pull requests, and what you were about to do \
next. Besides your task, it's all your next session will know, so be \
complete but concise. Reply with only the summary."""
_SUMMARY_TIMEOUT = 10 * 60
_SWITCH_TIMEOUT = 30.0


def team_handoff(
    session_id: str, member: str, brief: str | None, message: str | None
) -> str:
    """Move a member to a fresh session that starts from its own handoff
    summary and its task or `brief`. With `message`, send it once the new
    session runs."""
    from verp.agent import short_id
    from verp.db import MessageKind, Outcome, assigned_tasks, take_reply
    from verp.time import now_ms

    lead = _session_lead(session_id, "team_handoff")
    target = _find_reachable(lead, member, all_members())
    address = _addresses()[target.id]
    agent = running_agent(target)
    if agent is None:
        raise ValueError(f"{address} is stopped. Resume it first.")

    _, ask_id = send_message(
        session_id, address, _HANDOFF_PROMPT, MessageKind.ASK
    )
    deadline = time.monotonic() + _SUMMARY_TIMEOUT
    reply = None
    while reply is None and time.monotonic() < deadline:
        time.sleep(1)
        reply = take_reply(ask_id, now_ms())
    if reply is None:
        raise ValueError(
            f"{address} hasn't written its handoff summary after"
            f" {_SUMMARY_TIMEOUT // 60} minutes. Its reply will arrive as a"
            " message, and the handoff didn't happen."
        )
    if reply.outcome != Outcome.COMPLETED or not reply.body.strip():
        raise ValueError(
            f"{address}'s summary run ended {reply.outcome}, so the handoff"
            " didn't happen."
        )

    work = brief.strip() if brief and brief.strip() else ""
    if not work:
        tasks = assigned_tasks(target.id)
        work = "\n\n".join(
            f"### Task #{t.id}: {t.title}\n\n{t.body}" for t in tasks
        )
    sections = [
        f"This session continues the work of {address}, handed off from"
        " a previous session to free up context.",
        "## Handoff summary\n\n" + reply.body.strip(),
    ]
    if work:
        sections.append("## Your work\n\n" + work)
    text = "\n\n".join(sections)

    agent = running_agent(target)
    if agent is None:
        raise ValueError(f"{address} stopped before the handoff")
    answer = ask_agent(agent, {"handoff": text}, 30)
    if answer.get("error") == "busy":
        raise ValueError(
            f"{address} got busy before the handoff. Try again later."
        )
    if answer.get("error"):
        raise ValueError(f"the handoff failed: {answer['error']}")

    old_session = target.session_id
    deadline = time.monotonic() + _SWITCH_TIMEOUT
    moved = target
    while moved.session_id == old_session and time.monotonic() < deadline:
        time.sleep(0.5)
        moved = next(m for m in all_members() if m.id == target.id)
    if moved.session_id == old_session:
        raise ValueError(f"{address} didn't switch to a new session")

    result = (
        f"Handed {address} off to a fresh session"
        f" ({short_id(moved.session_id)}), starting from its summary"
        + (
            " and your brief."
            if brief and brief.strip()
            else " and its tasks." if work else "."
        )
    )
    if not message or not message.strip():
        return result + " It's idle. Send it a message to carry on."
    if wait_until_running(moved) is None:
        return (
            result
            + " Its new session hasn't registered, so your message wasn't sent."
        )
    send_message(session_id, address, message)
    return result + " Sent your message. Its reply will arrive as a message."


def _retire_subteam(sub_lead: MemberInfo, address: str) -> str:
    """Stop every running member of the subteam `sub_lead` leads and of
    the teams below it, and archive them all. Their projects stay."""
    from verp.db import archive_teams
    from verp.teams import subteam_ids
    from verp.time import now_ms

    teams = all_teams()
    team = next(t for t in teams if t.id == sub_lead.team_id)
    ids = subteam_ids(team, teams)
    members = [m for m in all_members() if m.team_id in ids]
    stopping = [m for m in members if stop_member(m)]
    deadline = time.monotonic() + 10
    while (
        any(running_agent(m) is not None for m in stopping)
        and time.monotonic() < deadline
    ):
        time.sleep(0.3)
    archive_teams(ids, now_ms())
    path = team_paths(teams)[team.id]
    count = len(members)
    return (
        f"Retired the subteam {path}, with its {count}"
        f" member{'s' if count != 1 else ''} and"
        f" {len(ids) - 1} subteam{'s' if len(ids) != 2 else ''} below it."
        " Their projects stay for review or merge. Its messages with you stay"
        f" readable with team_history on {team.name}/lead."
    )
