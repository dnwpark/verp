import json
import sys
from collections.abc import Callable

from verp.agent import AgentKind
from verp.db import (
    AgentStatus,
    _verp_pid,
    has_agent_by_verp_pid,
    move_member_session,
    set_agent_ephemeral,
    RunSource,
    remove_agent,
    reset_agent_tool,
    set_agent_run_source,
    set_agent_status,
    set_agent_tool,
)


def cmd_internal_hook_pi_session_start(
    session_id: str,
    directory: str,
    previous_session_id: str,
    reason: str,
    ephemeral: bool,
    timestamp: int,
) -> int:
    """A session started: at startup, reload, or when the process replaced
    its session (`/new`, `/resume`, fork).

    Registers the agent so an idle session shows as running, and moves a
    team member on the previous session to the new one.
    """
    if previous_session_id and reason in ("new", "resume", "fork"):
        move_member_session(previous_session_id, session_id)
    if directory:
        set_agent_status(
            session_id,
            directory,
            AgentStatus.WAITING_PROMPT,
            timestamp,
            AgentKind.PI,
            only_if_new=True,
        )
        set_agent_ephemeral(session_id, ephemeral)
    return 0


def cmd_internal_hook_pi_session_end(session_id: str, timestamp: int) -> int:
    remove_agent(session_id)
    return 0


def cmd_internal_hook_pi_agent_start(
    session_id: str,
    directory: str,
    timestamp: int,
    source: str | None = None,
    peer: str | None = None,
) -> int:
    if not directory:
        return 0
    set_agent_status(
        session_id, directory, AgentStatus.WORKING, timestamp, AgentKind.PI
    )
    if source is not None:
        set_agent_run_source(session_id, RunSource(source), peer)
    return 0


def cmd_internal_hook_pi_agent_settled(
    session_id: str, directory: str, timestamp: int
) -> int:
    if not directory:
        return 0
    set_agent_status(
        session_id,
        directory,
        AgentStatus.WAITING_PROMPT,
        timestamp,
        AgentKind.PI,
    )
    set_agent_run_source(session_id, None, None)
    return 0


def cmd_internal_hook_pi_tool_call(
    session_id: str, directory: str, tool: str, timestamp: int
) -> int:
    if not directory:
        return 0
    set_agent_status(
        session_id, directory, AgentStatus.WORKING, timestamp, AgentKind.PI
    )
    set_agent_tool(session_id, tool)
    return 0


def cmd_internal_hook_pi_tool_result(
    session_id: str, directory: str, tool: str, timestamp: int
) -> int:
    if not directory:
        return 0
    set_agent_status(
        session_id, directory, AgentStatus.WORKING, timestamp, AgentKind.PI
    )
    reset_agent_tool(session_id)
    return 0


def cmd_internal_hook_pi_ui_prompt(
    session_id: str, directory: str, waiting: bool, idle: bool, timestamp: int
) -> int:
    """An extension dialog opened (`waiting`) or closed, in a session that
    was busy or `idle` behind it."""
    if not directory:
        return 0
    if waiting:
        status = AgentStatus.WAITING_CONFIRMATION
    else:
        status = AgentStatus.WAITING_PROMPT if idle else AgentStatus.WORKING
    set_agent_status(session_id, directory, status, timestamp, AgentKind.PI)
    return 0


def cmd_internal_hook_pi_compact_start(
    session_id: str, directory: str, timestamp: int
) -> int:
    if not directory:
        return 0
    set_agent_status(
        session_id, directory, AgentStatus.COMPACTING, timestamp, AgentKind.PI
    )
    reset_agent_tool(session_id)
    return 0


def cmd_internal_hook_pi_compact_end(
    session_id: str, directory: str, reason: str, timestamp: int
) -> int:
    if not directory:
        return 0
    # Manual `/compact` runs while idle; auto-compaction (threshold/overflow)
    # runs mid-turn and continues working afterward.
    status = (
        AgentStatus.WAITING_PROMPT
        if reason == "manual"
        else AgentStatus.WORKING
    )
    set_agent_status(session_id, directory, status, timestamp, AgentKind.PI)
    return 0


def cmd_internal_hook_pi_jump(
    session_id: str, directory: str, timestamp: int
) -> int:
    r"""Handle Ctrl+\ jump-to-monitor from within a pi session.

    Only registers the agent as WAITING_PROMPT if it is not already present in
    the agents table.  If already registered, the existing status is left
    unchanged.
    """
    pid = _verp_pid()
    if pid is None:
        return 0
    if not has_agent_by_verp_pid(pid):
        if not directory:
            return 0
        set_agent_status(
            session_id,
            directory,
            AgentStatus.WAITING_PROMPT,
            timestamp,
            AgentKind.PI,
        )
    return 0


def cmd_internal_pi_repos() -> int:
    """Cloned repos, for completion in pi."""
    from verp.git import REPO_DIR, is_git_repo

    repos = (
        sorted(
            d.name for d in REPO_DIR.iterdir() if d.is_dir() and is_git_repo(d)
        )
        if REPO_DIR.exists()
        else []
    )
    print(json.dumps(repos))
    return 0


def cmd_internal_pi_team_state(session_id: str) -> int:
    from verp.teams import team_state

    print(json.dumps(team_state(session_id)))
    return 0


def cmd_internal_pi_team_list(session_id: str) -> int:
    from verp.teams import team_list

    try:
        print(team_list(session_id))
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def cmd_internal_pi_team_send(
    session_id: str, to: str, body: str, ask: bool
) -> int:
    from verp.db import MessageKind
    from verp.teams import send_message

    kind = MessageKind.ASK if ask else MessageKind.SEND
    try:
        address, message_id = send_message(session_id, to, body, kind)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps({"to": address, "id": message_id}))
    return 0


def cmd_internal_pi_team_history(
    session_id: str, member: str, limit: int
) -> int:
    from verp.teams import team_history

    try:
        print(team_history(session_id, member, limit))
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def cmd_internal_pi_team_status(session_id: str, member: str) -> int:
    from verp.member_status import team_status

    try:
        print(team_status(session_id, member))
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def cmd_internal_pi_team_peek(
    session_id: str, member: str, question: str
) -> int:
    from verp.member_status import team_peek

    try:
        print(team_peek(session_id, member, question))
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def _task_command(run: "Callable[[], str]") -> int:
    try:
        print(run())
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def cmd_internal_pi_task_add(
    session_id: str,
    title: str,
    body: str,
    external_ref: str | None,
    external_url: str | None,
) -> int:
    from verp import tasks

    return _task_command(
        lambda: "Added task #%d."
        % tasks.task_add(session_id, title, body, external_ref, external_url)
    )


def cmd_internal_pi_task_list(session_id: str, include_closed: bool) -> int:
    from verp import tasks

    return _task_command(lambda: tasks.task_list(session_id, include_closed))


def cmd_internal_pi_task_link(
    session_id: str, task_id: int, external_ref: str, external_url: str | None
) -> int:
    from verp import tasks

    return _task_command(
        lambda: tasks.task_link(session_id, task_id, external_ref, external_url)
    )


def cmd_internal_pi_task_close(session_id: str, task_id: int) -> int:
    from verp import tasks

    return _task_command(lambda: tasks.task_close(session_id, task_id))


def cmd_internal_pi_task_assign(
    session_id: str, task_id: int, member: str
) -> int:
    from verp import tasks

    return _task_command(lambda: tasks.task_assign(session_id, task_id, member))


def cmd_internal_pi_task_get(session_id: str) -> int:
    from verp import tasks

    return _task_command(lambda: tasks.task_get(session_id))


def cmd_internal_pi_team_notes_get(session_id: str) -> int:
    from verp import team_context

    return _task_command(lambda: team_context.notes_get(session_id))


def cmd_internal_pi_team_notes_set(session_id: str, notes: str) -> int:
    from verp import team_context

    return _task_command(lambda: team_context.notes_set(session_id, notes))


def cmd_internal_pi_lead_context(session_id: str) -> int:
    from verp.team_context import lead_context

    print(json.dumps(lead_context(session_id)))
    return 0


def cmd_internal_pi_team_resume(
    session_id: str, member: str, message: str | None
) -> int:
    from verp.runner import team_resume

    return _task_command(lambda: team_resume(session_id, member, message))


def cmd_internal_pi_team_stop(session_id: str, member: str) -> int:
    from verp.runner import team_stop

    return _task_command(lambda: team_stop(session_id, member))


def cmd_internal_pi_team_spawn(
    session_id: str,
    name: str,
    repos: list[str],
    task: int | None,
    brief: str | None,
) -> int:
    from verp.runner import team_spawn

    return _task_command(
        lambda: team_spawn(session_id, name, repos, task, brief)
    )


def cmd_internal_pi_team_create_subteam(
    session_id: str, name: str, repos: list[str], brief: str
) -> int:
    from verp.runner import team_create_subteam

    return _task_command(
        lambda: team_create_subteam(session_id, name, repos, brief)
    )


def cmd_internal_pi_team_retire(session_id: str, member: str) -> int:
    from verp.runner import team_retire

    return _task_command(lambda: team_retire(session_id, member))


def cmd_internal_pi_team_compact(
    session_id: str, member: str, focus: str | None
) -> int:
    from verp.runner import team_compact

    return _task_command(lambda: team_compact(session_id, member, focus))


def cmd_internal_pi_team_handoff(
    session_id: str, member: str, brief: str | None, message: str | None
) -> int:
    from verp.runner import team_handoff

    return _task_command(
        lambda: team_handoff(session_id, member, brief, message)
    )


def cmd_internal_pi_take_reply(session_id: str, message_id: int) -> int:
    from verp.teams import take_ask_reply

    try:
        print(json.dumps(take_ask_reply(session_id, message_id)))
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def cmd_internal_pi_inbox(session_id: str) -> int:
    from verp.teams import take_inbox

    print(json.dumps(take_inbox(session_id)))
    return 0


def cmd_internal_pi_reply(
    session_id: str, message_id: int, outcome: str, body: str
) -> int:
    from verp.db import Outcome
    from verp.teams import record_reply

    try:
        record_reply(session_id, message_id, Outcome(outcome), body)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def cmd_internal_pi_team_join(session_id: str, address: str) -> int:
    """`/team join <team>/<name>` from inside pi."""
    from verp.teams import join_team

    problem = join_team(session_id, address)
    if problem is not None:
        print(problem, file=sys.stderr)
        return 1
    print(f"joined as {address.strip('/')}")
    return 0


def cmd_internal_pi_team_paths() -> int:
    from verp.db import all_teams
    from verp.teams import team_paths

    paths = team_paths(all_teams())
    active = [paths[t.id] for t in all_teams() if t.archived_at is None]
    print(json.dumps(sorted(active)))
    return 0


__all__ = [
    "cmd_internal_pi_team_join",
    "cmd_internal_pi_team_list",
    "cmd_internal_pi_team_send",
    "cmd_internal_pi_take_reply",
    "cmd_internal_pi_team_handoff",
    "cmd_internal_pi_team_compact",
    "cmd_internal_pi_team_retire",
    "cmd_internal_pi_team_create_subteam",
    "cmd_internal_pi_team_spawn",
    "cmd_internal_pi_team_resume",
    "cmd_internal_pi_team_stop",
    "cmd_internal_pi_team_notes_get",
    "cmd_internal_pi_team_notes_set",
    "cmd_internal_pi_lead_context",
    "cmd_internal_pi_task_add",
    "cmd_internal_pi_task_list",
    "cmd_internal_pi_task_close",
    "cmd_internal_pi_task_link",
    "cmd_internal_pi_task_get",
    "cmd_internal_pi_task_assign",
    "cmd_internal_pi_team_peek",
    "cmd_internal_pi_team_status",
    "cmd_internal_pi_team_history",
    "cmd_internal_pi_inbox",
    "cmd_internal_pi_reply",
    "cmd_internal_pi_team_paths",
    "cmd_internal_pi_repos",
    "cmd_internal_pi_team_state",
    "cmd_internal_hook_pi_session_start",
    "cmd_internal_hook_pi_session_end",
    "cmd_internal_hook_pi_agent_start",
    "cmd_internal_hook_pi_agent_settled",
    "cmd_internal_hook_pi_tool_call",
    "cmd_internal_hook_pi_tool_result",
    "cmd_internal_hook_pi_compact_start",
    "cmd_internal_hook_pi_ui_prompt",
    "cmd_internal_hook_pi_compact_end",
    "cmd_internal_hook_pi_jump",
]
