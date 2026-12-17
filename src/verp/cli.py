#!/usr/bin/env python3
import argparse
import signal
import sys
import textwrap

import argcomplete

from verp.commands import (
    cmd_add,
    cmd_agent_clear,
    cmd_agent_focus,
    cmd_agent_list,
    cmd_agent_monitor,
    cmd_delete,
    cmd_list,
    cmd_new,
    cmd_pull,
    cmd_push,
    cmd_ff,
    cmd_rebase,
    cmd_remove,
    cmd_repo_clone,
    cmd_repo_list,
    cmd_repo_remove,
    cmd_repo_unclone,
    cmd_status,
    cmd_where,
)
from verp.db import all_project_infos, init_db
from verp.git import REPO_DIR
from verp.paths import DATA_DIR
from verp.project import init_project
from verp.pi_terminal import cmd_pi
from verp.teams import (
    cmd_member_new,
    cmd_member_history,
    cmd_member_resume,
    cmd_team_attach,
    cmd_team_delete,
    cmd_team_detach,
    cmd_team_list,
    cmd_team_new,
    cmd_team_tree,
)
from verp.pi_hooks import (
    cmd_internal_hook_pi_agent_settled,
    cmd_internal_hook_pi_agent_start,
    cmd_internal_hook_pi_compact_end,
    cmd_internal_hook_pi_compact_start,
    cmd_internal_hook_pi_ui_prompt,
    cmd_internal_hook_pi_jump,
    cmd_internal_hook_pi_session_end,
    cmd_internal_hook_pi_session_start,
    cmd_internal_pi_team_join,
    cmd_internal_pi_team_list,
    cmd_internal_pi_team_send,
    cmd_internal_pi_take_reply,
    cmd_internal_pi_team_handoff,
    cmd_internal_pi_team_compact,
    cmd_internal_pi_team_retire,
    cmd_internal_pi_team_create_subteam,
    cmd_internal_pi_team_spawn,
    cmd_internal_pi_team_resume,
    cmd_internal_pi_team_stop,
    cmd_internal_pi_team_notes_get,
    cmd_internal_pi_team_notes_set,
    cmd_internal_pi_lead_context,
    cmd_internal_pi_task_add,
    cmd_internal_pi_task_assign,
    cmd_internal_pi_task_close,
    cmd_internal_pi_task_link,
    cmd_internal_pi_task_get,
    cmd_internal_pi_task_list,
    cmd_internal_pi_team_peek,
    cmd_internal_pi_team_status,
    cmd_internal_pi_team_history,
    cmd_internal_pi_inbox,
    cmd_internal_pi_reply,
    cmd_internal_pi_team_paths,
    cmd_internal_pi_repos,
    cmd_internal_pi_team_state,
    cmd_internal_hook_pi_tool_call,
    cmd_internal_hook_pi_tool_result,
)


def main() -> None:
    # Ensure that we don't exit before the hook is fully processed.
    if len(sys.argv) > 1 and sys.argv[1] == "_pi":
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    from contextlib import closing
    from verp.pi_dir import init_pi_dir

    with closing(init_db(DATA_DIR)) as conn:
        init_pi_dir(conn)
    for project_info in all_project_infos():
        init_project(project_info)

    if len(sys.argv) > 1 and sys.argv[1] == "pi":
        sys.exit(cmd_pi(sys.argv[2:]))

    description = textwrap.dedent("""\
        global:
          new <name> [repos...]    create a new project in the current directory
          list                     list all projects
          pull                     pull repos and fetch worktrees
          repo                     manage git repos
          agent                    manage agents
          team                     manage teams of agents
          member                   manage team members
          config [key] [value]     show or change settings
          pi [args...]             launch pi with verp hooks

        project:
          status                   show git status of each worktree
          add <repo>...            add repos to the current project
          remove <repo>            remove a repo from the current project
          delete                   delete the current project and its worktrees

        worktree/project:
          ff                       fast-forward worktrees onto primary branch

        worktree:
          rebase [-i]              rebase onto the primary branch
          push [-f]                push the current branch to origin
        """)

    parser = argparse.ArgumentParser(
        prog="verp",
        usage="verp <command> [args]",
        description=description,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(
        dest="command", required=True, title="_commands_"
    )
    # Remove the subparsers group from help — the description above already lists them
    parser._action_groups = [
        g for g in parser._action_groups if g.title != "_commands_"
    ]

    def repo_completer(**kwargs: object) -> list[str]:
        return [d.name for d in REPO_DIR.iterdir() if d.is_dir()]

    p_new = sub.add_parser("new", help="create a new project")
    p_new.add_argument("name", help="project name")
    p_new.add_argument("repos", nargs="*", help="repos to include")

    sub.add_parser("list", help="list all projects")
    p_pull = sub.add_parser("pull", help="pull repos and fetch worktrees")
    p_pull_scope = p_pull.add_mutually_exclusive_group()
    p_pull_scope.add_argument(
        "--all",
        action="store_true",
        help="pull all repos regardless of location",
    )
    p_pull_scope.add_argument(
        "--project",
        action="store_true",
        help="pull all repos for the current project",
    )
    sub.add_parser("status", help="show git status of current project")
    sub.add_parser("where", help="show current verp project and location")

    sub.add_parser(
        "delete", help="delete the current project and its worktrees"
    )

    sub.add_parser("ff", help="fast-forward worktrees onto primary branch")

    p_rebase = sub.add_parser(
        "rebase", help="rebase current worktree onto primary branch"
    )
    p_rebase.add_argument("-i", "--interactive", action="store_true")

    p_push = sub.add_parser(
        "push", help="push current worktree branch to origin"
    )
    p_push.add_argument("-f", action="store_true")

    p_add = sub.add_parser("add", help="add repos to the current project")
    p_add.add_argument("repos", nargs="+", help="repos to add").completer = repo_completer  # type: ignore[attr-defined]

    p_remove = sub.add_parser(
        "remove", help="remove a repo from the current project"
    )
    p_remove.add_argument("repo", help="repo to remove")

    p_repo = sub.add_parser("repo", help="manage repos")
    repo_sub = p_repo.add_subparsers(dest="repo_command", required=True)
    repo_sub.add_parser("list", help="list all repos")
    p_repo_clone = repo_sub.add_parser("clone", help="clone a repo")
    p_repo_clone.add_argument("url", help="git URL to clone")
    p_repo_remove = repo_sub.add_parser(
        "remove", help="remove a repo from all projects"
    )
    p_repo_remove.add_argument("repo", help="repo name")
    p_repo_unclone = repo_sub.add_parser(
        "unclone", help="delete a local repo clone"
    )
    p_repo_unclone.add_argument("repo", help="repo name to remove")

    p_agent = sub.add_parser("agent", help="manage agents")
    agent_sub = p_agent.add_subparsers(dest="agent_command", required=True)
    agent_sub.add_parser("list", help="list all agents")
    agent_sub.add_parser("monitor", help="live-updating agent monitor")
    p_agent_clear = agent_sub.add_parser("clear", help="clear an agent entry")
    p_agent_clear.add_argument("id", help="session ID or prefix")
    p_agent_focus = agent_sub.add_parser(
        "focus", help="focus terminal window of an agent"
    )
    p_agent_focus.add_argument("id", help="session ID or prefix")

    p_config = sub.add_parser("config", help="show or change settings")
    p_config.add_argument(
        "key", nargs="?", help="setting, eg. team.confirm_spawn"
    )
    p_config.add_argument("value", nargs="?", help="new value")

    p_team = sub.add_parser("team", help="manage teams of agents")
    team_sub = p_team.add_subparsers(dest="team_command", required=True)
    p_team_new = team_sub.add_parser(
        "new", help="create a team with a lead project <name>/_"
    )
    p_team_new.add_argument("name", help="team name")
    p_team_new.add_argument("repos", nargs="*", help="repos for the lead project").completer = repo_completer  # type: ignore[attr-defined]
    p_team_new.add_argument(
        "--root", help="directory for the team's projects (default: cwd)"
    )
    p_team_new.add_argument(
        "--brief", default="", help="what the team is for, shown to its lead"
    )
    p_team_attach = team_sub.add_parser(
        "attach", help="add a running agent to a team"
    )
    p_team_attach.add_argument("team", help="team path, eg. platform")
    p_team_attach.add_argument("agent", help="agent session ID or prefix")
    p_team_attach.add_argument("--name", required=True, help="member name")
    p_team_detach = team_sub.add_parser(
        "detach", help="take a member out of its team"
    )
    p_team_detach.add_argument("member", help="<team path>/<member>")
    p_team_resume = team_sub.add_parser(
        "resume", help="resume a team's lead in this terminal"
    )
    p_team_resume.add_argument("team", help="team path, eg. platform")
    p_team_delete = team_sub.add_parser(
        "delete", help="delete a team, its subteams and their records"
    )
    p_team_delete.add_argument("team", help="team path, eg. platform")
    team_sub.add_parser("list", help="list teams")
    team_sub.add_parser("tree", help="show teams and their members")

    p_member = sub.add_parser("member", help="manage team members")
    member_sub = p_member.add_subparsers(dest="member_command", required=True)
    p_member_new = member_sub.add_parser(
        "new", help="add a saved pi session to a team"
    )
    p_member_new.add_argument("team", help="team path, eg. platform")
    p_member_new.add_argument(
        "--session", required=True, help="pi session ID or prefix"
    )
    p_member_new.add_argument("--name", required=True, help="member name")
    p_member_resume = member_sub.add_parser(
        "resume", help="start a member's pi session in this terminal"
    )
    p_member_resume.add_argument("member", help="<team path>/<member>")
    p_member_status = member_sub.add_parser(
        "status", help="show a member's state, git status and last message"
    )
    p_member_status.add_argument("member", help="<team path>/<member>")
    p_member_history = member_sub.add_parser(
        "history", help="show a member's messages"
    )
    p_member_history.add_argument("member", help="<team path>/<member>")

    p_verp_pi = sub.add_parser("pi", help="launch pi with verp hooks")
    p_verp_pi.add_argument("args", nargs=argparse.REMAINDER)

    p_pi_hooks = sub.add_parser("_pi")
    pi_sub = p_pi_hooks.add_subparsers(dest="pi_command", required=True)
    p_pi_team_join = pi_sub.add_parser("team_join")
    p_pi_team_join.add_argument("session_id")
    p_pi_team_join.add_argument("address")
    pi_sub.add_parser("team_paths")
    pi_sub.add_parser("repos")
    p_pi_team_list = pi_sub.add_parser("team_list")
    p_pi_team_list.add_argument("session_id")
    p_pi_team_send = pi_sub.add_parser("team_send")
    p_pi_team_send.add_argument("session_id")
    p_pi_team_send.add_argument("to")
    p_pi_team_send.add_argument("body")
    p_pi_team_send.add_argument("--ask", action="store_true")
    p_pi_team_history = pi_sub.add_parser("team_history")
    p_pi_team_history.add_argument("session_id")
    p_pi_team_history.add_argument("member")
    p_pi_team_history.add_argument("limit", type=int)
    p_pi_team_status = pi_sub.add_parser("team_status")
    p_pi_team_status.add_argument("session_id")
    p_pi_team_status.add_argument("member")
    p_pi_team_peek = pi_sub.add_parser("team_peek")
    p_pi_team_peek.add_argument("session_id")
    p_pi_team_peek.add_argument("member")
    p_pi_team_peek.add_argument("question")
    p_pi_task_add = pi_sub.add_parser("task_add")
    p_pi_task_add.add_argument("session_id")
    p_pi_task_add.add_argument("title")
    p_pi_task_add.add_argument("body")
    p_pi_task_add.add_argument("--ref")
    p_pi_task_add.add_argument("--url")
    p_pi_task_list = pi_sub.add_parser("task_list")
    p_pi_task_list.add_argument("session_id")
    p_pi_task_list.add_argument("--all", action="store_true")
    p_pi_task_link = pi_sub.add_parser("task_link")
    p_pi_task_link.add_argument("session_id")
    p_pi_task_link.add_argument("task_id", type=int)
    p_pi_task_link.add_argument("external_ref")
    p_pi_task_link.add_argument("--external-url")
    p_pi_task_close = pi_sub.add_parser("task_close")
    p_pi_task_close.add_argument("session_id")
    p_pi_task_close.add_argument("task_id", type=int)
    p_pi_task_assign = pi_sub.add_parser("task_assign")
    p_pi_task_assign.add_argument("session_id")
    p_pi_task_assign.add_argument("task_id", type=int)
    p_pi_task_assign.add_argument("member")
    p_pi_task_get = pi_sub.add_parser("task_get")
    p_pi_task_get.add_argument("session_id")
    p_pi_team_notes_get = pi_sub.add_parser("team_notes_get")
    p_pi_team_notes_get.add_argument("session_id")
    p_pi_team_notes_set = pi_sub.add_parser("team_notes_set")
    p_pi_team_notes_set.add_argument("session_id")
    p_pi_team_notes_set.add_argument("notes")
    p_pi_lead_context = pi_sub.add_parser("lead_context")
    p_pi_lead_context.add_argument("session_id")
    p_pi_team_resume = pi_sub.add_parser("team_resume")
    p_pi_team_resume.add_argument("session_id")
    p_pi_team_resume.add_argument("member")
    p_pi_team_resume.add_argument("--message")
    p_pi_team_stop = pi_sub.add_parser("team_stop")
    p_pi_team_stop.add_argument("session_id")
    p_pi_team_stop.add_argument("member")
    p_pi_team_spawn = pi_sub.add_parser("team_spawn")
    p_pi_team_spawn.add_argument("session_id")
    p_pi_team_spawn.add_argument("name")
    p_pi_team_spawn.add_argument("--repo", action="append", default=[])
    p_pi_team_spawn.add_argument("--task", type=int)
    p_pi_team_spawn.add_argument("--brief")
    p_pi_team_create_subteam = pi_sub.add_parser("team_create_subteam")
    p_pi_team_create_subteam.add_argument("session_id")
    p_pi_team_create_subteam.add_argument("name")
    p_pi_team_create_subteam.add_argument("brief")
    p_pi_team_create_subteam.add_argument("--repo", action="append", default=[])
    p_pi_team_retire = pi_sub.add_parser("team_retire")
    p_pi_team_retire.add_argument("session_id")
    p_pi_team_retire.add_argument("member")
    p_pi_team_compact = pi_sub.add_parser("team_compact")
    p_pi_team_compact.add_argument("session_id")
    p_pi_team_compact.add_argument("member")
    p_pi_team_compact.add_argument("--focus")
    p_pi_team_handoff = pi_sub.add_parser("team_handoff")
    p_pi_team_handoff.add_argument("session_id")
    p_pi_team_handoff.add_argument("member")
    p_pi_team_handoff.add_argument("--brief")
    p_pi_team_handoff.add_argument("--message")
    p_pi_take_reply = pi_sub.add_parser("take_reply")
    p_pi_take_reply.add_argument("session_id")
    p_pi_take_reply.add_argument("message_id", type=int)
    p_pi_inbox = pi_sub.add_parser("inbox")
    p_pi_inbox.add_argument("session_id")
    p_pi_reply = pi_sub.add_parser("reply")
    p_pi_reply.add_argument("session_id")
    p_pi_reply.add_argument("message_id", type=int)
    p_pi_reply.add_argument(
        "outcome", choices=["completed", "interrupted", "error", "stopped"]
    )
    p_pi_reply.add_argument("body")
    p_pi_team_state = pi_sub.add_parser("team_state")
    p_pi_team_state.add_argument("session_id")
    p_pi_hook_session_start = pi_sub.add_parser("hook_session_start")
    p_pi_hook_session_start.add_argument("session_id")
    p_pi_hook_session_start.add_argument("directory")
    p_pi_hook_session_start.add_argument("previous_session_id")
    p_pi_hook_session_start.add_argument("reason")
    p_pi_hook_session_start.add_argument("--ephemeral", action="store_true")
    p_pi_hook_session_start.add_argument("timestamp", type=int)
    p_pi_hook_session_end = pi_sub.add_parser("hook_session_end")
    p_pi_hook_session_end.add_argument("session_id")
    p_pi_hook_session_end.add_argument("timestamp", type=int)
    p_pi_hook_agent_start = pi_sub.add_parser("hook_agent_start")
    p_pi_hook_agent_start.add_argument("session_id")
    p_pi_hook_agent_start.add_argument("directory")
    p_pi_hook_agent_start.add_argument("timestamp", type=int)
    p_pi_hook_agent_start.add_argument(
        "--source", choices=["user", "lead", "reply"]
    )
    p_pi_hook_agent_start.add_argument("--peer")
    p_pi_hook_agent_settled = pi_sub.add_parser("hook_agent_settled")
    p_pi_hook_agent_settled.add_argument("session_id")
    p_pi_hook_agent_settled.add_argument("directory")
    p_pi_hook_agent_settled.add_argument("timestamp", type=int)
    p_pi_hook_agent_settled.add_argument("--context-tokens", type=int)
    p_pi_hook_agent_settled.add_argument("--context-window", type=int)
    p_pi_hook_tool_call = pi_sub.add_parser("hook_tool_call")
    p_pi_hook_tool_call.add_argument("session_id")
    p_pi_hook_tool_call.add_argument("directory")
    p_pi_hook_tool_call.add_argument("tool")
    p_pi_hook_tool_call.add_argument("timestamp", type=int)
    p_pi_hook_tool_call.add_argument("--context-tokens", type=int)
    p_pi_hook_tool_call.add_argument("--context-window", type=int)
    p_pi_hook_tool_result = pi_sub.add_parser("hook_tool_result")
    p_pi_hook_tool_result.add_argument("session_id")
    p_pi_hook_tool_result.add_argument("directory")
    p_pi_hook_tool_result.add_argument("tool")
    p_pi_hook_tool_result.add_argument("timestamp", type=int)
    p_pi_hook_ui_prompt = pi_sub.add_parser("hook_ui_prompt")
    p_pi_hook_ui_prompt.add_argument("session_id")
    p_pi_hook_ui_prompt.add_argument("directory")
    p_pi_hook_ui_prompt.add_argument(
        "state", choices=["start", "end", "end-idle"]
    )
    p_pi_hook_ui_prompt.add_argument("timestamp", type=int)
    p_pi_hook_compact_start = pi_sub.add_parser("hook_compact_start")
    p_pi_hook_compact_start.add_argument("session_id")
    p_pi_hook_compact_start.add_argument("directory")
    p_pi_hook_compact_start.add_argument("timestamp", type=int)
    p_pi_hook_compact_end = pi_sub.add_parser("hook_compact_end")
    p_pi_hook_compact_end.add_argument("session_id")
    p_pi_hook_compact_end.add_argument("directory")
    p_pi_hook_compact_end.add_argument("reason")
    p_pi_hook_compact_end.add_argument("timestamp", type=int)
    p_pi_hook_compact_end.add_argument("--context-tokens", type=int)
    p_pi_hook_compact_end.add_argument("--context-window", type=int)
    p_pi_hook_jump = pi_sub.add_parser("hook_jump")
    p_pi_hook_jump.add_argument("session_id")
    p_pi_hook_jump.add_argument("directory")
    p_pi_hook_jump.add_argument("timestamp", type=int)

    argcomplete.autocomplete(parser, always_complete_options=False)
    args = parser.parse_args()

    if args.command == "new":
        sys.exit(cmd_new(args.name, args.repos))
    elif args.command == "list":
        sys.exit(cmd_list())
    elif args.command == "pull":
        sys.exit(cmd_pull(all=args.all, project=args.project))
    elif args.command == "add":
        sys.exit(cmd_add(args.repos))
    elif args.command == "remove":
        sys.exit(cmd_remove(args.repo))
    elif args.command == "where":
        sys.exit(cmd_where())
    elif args.command == "status":
        sys.exit(cmd_status())
    elif args.command == "delete":
        sys.exit(cmd_delete())
    elif args.command == "ff":
        sys.exit(cmd_ff())
    elif args.command == "rebase":
        sys.exit(cmd_rebase(args.interactive))
    elif args.command == "push":
        sys.exit(cmd_push(args.f))
    elif args.command == "repo":
        if args.repo_command == "list":
            sys.exit(cmd_repo_list())
        elif args.repo_command == "clone":
            sys.exit(cmd_repo_clone(args.url))
        elif args.repo_command == "remove":
            sys.exit(cmd_repo_remove(args.repo))
        elif args.repo_command == "unclone":
            sys.exit(cmd_repo_unclone(args.repo))
    elif args.command == "agent":
        if args.agent_command == "list":
            sys.exit(cmd_agent_list())
        elif args.agent_command == "monitor":
            sys.exit(cmd_agent_monitor())
        elif args.agent_command == "clear":
            sys.exit(cmd_agent_clear(args.id))
        elif args.agent_command == "focus":
            sys.exit(cmd_agent_focus(args.id))
    elif args.command == "team":
        if args.team_command == "new":
            sys.exit(cmd_team_new(args.name, args.repos, args.root, args.brief))
        elif args.team_command == "attach":
            sys.exit(cmd_team_attach(args.team, args.agent, args.name))
        elif args.team_command == "detach":
            sys.exit(cmd_team_detach(args.member))
        elif args.team_command == "resume":
            sys.exit(cmd_member_resume(f"{args.team.strip('/')}/lead"))
        elif args.team_command == "delete":
            sys.exit(cmd_team_delete(args.team))
        elif args.team_command == "list":
            sys.exit(cmd_team_list())
        elif args.team_command == "tree":
            sys.exit(cmd_team_tree())
    elif args.command == "member":
        if args.member_command == "new":
            sys.exit(cmd_member_new(args.team, args.session, args.name))
        elif args.member_command == "status":
            from verp.member_status import cmd_member_status

            sys.exit(cmd_member_status(args.member))
        elif args.member_command == "history":
            sys.exit(cmd_member_history(args.member))
        elif args.member_command == "resume":
            sys.exit(cmd_member_resume(args.member))
    elif args.command == "config":
        from verp.settings import cmd_config

        sys.exit(cmd_config(args.key, args.value))
    elif args.command == "pi":
        sys.exit(cmd_pi(args.args))
    elif args.command == "_pi":
        if getattr(args, "context_window", None) is not None:
            from verp.db import set_agent_context

            set_agent_context(
                args.session_id, args.context_tokens, args.context_window
            )
        if args.pi_command == "team_join":
            sys.exit(cmd_internal_pi_team_join(args.session_id, args.address))
        elif args.pi_command == "team_paths":
            sys.exit(cmd_internal_pi_team_paths())
        elif args.pi_command == "repos":
            sys.exit(cmd_internal_pi_repos())
        elif args.pi_command == "team_send":
            sys.exit(
                cmd_internal_pi_team_send(
                    args.session_id, args.to, args.body, args.ask
                )
            )
        elif args.pi_command == "team_history":
            sys.exit(
                cmd_internal_pi_team_history(
                    args.session_id, args.member, args.limit
                )
            )
        elif args.pi_command == "team_status":
            sys.exit(cmd_internal_pi_team_status(args.session_id, args.member))
        elif args.pi_command == "team_peek":
            sys.exit(
                cmd_internal_pi_team_peek(
                    args.session_id, args.member, args.question
                )
            )
        elif args.pi_command == "task_add":
            sys.exit(
                cmd_internal_pi_task_add(
                    args.session_id, args.title, args.body, args.ref, args.url
                )
            )
        elif args.pi_command == "task_list":
            sys.exit(cmd_internal_pi_task_list(args.session_id, args.all))
        elif args.pi_command == "task_link":
            sys.exit(
                cmd_internal_pi_task_link(
                    args.session_id,
                    args.task_id,
                    args.external_ref,
                    args.external_url,
                )
            )
        elif args.pi_command == "task_close":
            sys.exit(cmd_internal_pi_task_close(args.session_id, args.task_id))
        elif args.pi_command == "task_assign":
            sys.exit(
                cmd_internal_pi_task_assign(
                    args.session_id, args.task_id, args.member
                )
            )
        elif args.pi_command == "task_get":
            sys.exit(cmd_internal_pi_task_get(args.session_id))
        elif args.pi_command == "team_notes_get":
            sys.exit(cmd_internal_pi_team_notes_get(args.session_id))
        elif args.pi_command == "team_notes_set":
            sys.exit(
                cmd_internal_pi_team_notes_set(args.session_id, args.notes)
            )
        elif args.pi_command == "lead_context":
            sys.exit(cmd_internal_pi_lead_context(args.session_id))
        elif args.pi_command == "team_resume":
            sys.exit(
                cmd_internal_pi_team_resume(
                    args.session_id, args.member, args.message
                )
            )
        elif args.pi_command == "team_stop":
            sys.exit(cmd_internal_pi_team_stop(args.session_id, args.member))
        elif args.pi_command == "team_spawn":
            sys.exit(
                cmd_internal_pi_team_spawn(
                    args.session_id, args.name, args.repo, args.task, args.brief
                )
            )
        elif args.pi_command == "team_create_subteam":
            sys.exit(
                cmd_internal_pi_team_create_subteam(
                    args.session_id, args.name, args.repo, args.brief
                )
            )
        elif args.pi_command == "team_retire":
            sys.exit(cmd_internal_pi_team_retire(args.session_id, args.member))
        elif args.pi_command == "team_compact":
            sys.exit(
                cmd_internal_pi_team_compact(
                    args.session_id, args.member, args.focus
                )
            )
        elif args.pi_command == "team_handoff":
            sys.exit(
                cmd_internal_pi_team_handoff(
                    args.session_id, args.member, args.brief, args.message
                )
            )
        elif args.pi_command == "take_reply":
            sys.exit(
                cmd_internal_pi_take_reply(args.session_id, args.message_id)
            )
        elif args.pi_command == "inbox":
            sys.exit(cmd_internal_pi_inbox(args.session_id))
        elif args.pi_command == "reply":
            sys.exit(
                cmd_internal_pi_reply(
                    args.session_id, args.message_id, args.outcome, args.body
                )
            )
        elif args.pi_command == "team_list":
            sys.exit(cmd_internal_pi_team_list(args.session_id))
        elif args.pi_command == "team_state":
            sys.exit(cmd_internal_pi_team_state(args.session_id))
        elif args.pi_command == "hook_session_start":
            sys.exit(
                cmd_internal_hook_pi_session_start(
                    args.session_id,
                    args.directory,
                    args.previous_session_id,
                    args.reason,
                    args.ephemeral,
                    args.timestamp,
                )
            )
        elif args.pi_command == "hook_session_end":
            sys.exit(
                cmd_internal_hook_pi_session_end(
                    args.session_id, args.timestamp
                )
            )
        elif args.pi_command == "hook_agent_start":
            sys.exit(
                cmd_internal_hook_pi_agent_start(
                    args.session_id,
                    args.directory,
                    args.timestamp,
                    args.source,
                    args.peer,
                )
            )
        elif args.pi_command == "hook_agent_settled":
            sys.exit(
                cmd_internal_hook_pi_agent_settled(
                    args.session_id, args.directory, args.timestamp
                )
            )
        elif args.pi_command == "hook_tool_call":
            sys.exit(
                cmd_internal_hook_pi_tool_call(
                    args.session_id, args.directory, args.tool, args.timestamp
                )
            )
        elif args.pi_command == "hook_tool_result":
            sys.exit(
                cmd_internal_hook_pi_tool_result(
                    args.session_id, args.directory, args.tool, args.timestamp
                )
            )
        elif args.pi_command == "hook_ui_prompt":
            sys.exit(
                cmd_internal_hook_pi_ui_prompt(
                    args.session_id,
                    args.directory,
                    args.state == "start",
                    args.state == "end-idle",
                    args.timestamp,
                )
            )
        elif args.pi_command == "hook_compact_start":
            sys.exit(
                cmd_internal_hook_pi_compact_start(
                    args.session_id, args.directory, args.timestamp
                )
            )
        elif args.pi_command == "hook_compact_end":
            sys.exit(
                cmd_internal_hook_pi_compact_end(
                    args.session_id,
                    args.directory,
                    args.reason,
                    args.timestamp,
                )
            )
        elif args.pi_command == "hook_jump":
            sys.exit(
                cmd_internal_hook_pi_jump(
                    args.session_id, args.directory, args.timestamp
                )
            )
