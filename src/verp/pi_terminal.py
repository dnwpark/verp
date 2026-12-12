import os
import subprocess
import uuid

from verp.agent import SHORT_ID_LENGTH, short_id
from verp.agent_launch import agent_env, get_project_system_prompt
from verp.db import all_members, get_all_agents, remove_agents_by_pid
from verp.paths import DATA_DIR

# pi subcommands, which don't start a session.
_SUBCOMMANDS = {
    "install",
    "remove",
    "uninstall",
    "update",
    "list",
    "config",
    "auth",
    "mcp",
}

# Options that choose a session themselves, or don't start one.
_SESSION_OPTIONS = {
    "--continue",
    "-c",
    "--resume",
    "-r",
    "--session",
    "--session-id",
    "--no-session",
    "--export",
    "--list-models",
    "--help",
    "-h",
}


def _starts_new_session(args: list[str]) -> bool:
    if args and args[0] in _SUBCOMMANDS:
        return False
    for arg in args:
        if arg == "--":
            break
        if arg.split("=", 1)[0] in _SESSION_OPTIONS:
            return False
    return True


def new_session_id() -> str:
    """A random session ID whose short form isn't used by a live agent or a
    member, current or archived.

    pi's own IDs are UUIDv7, whose first characters are a timestamp, so
    sessions started around the same time would share a short ID.
    """
    taken = {short_id(a.session_id) for a in get_all_agents()} | {
        short_id(m.session_id) for m in all_members(include_archived=True)
    }
    while True:
        session_id = str(uuid.uuid4())
        if session_id[:SHORT_ID_LENGTH] not in taken:
            return session_id


def _build_pi_cmd(args: list[str]) -> list[str]:
    ext_path = DATA_DIR / "pi-extension.ts"
    system_prompt = get_project_system_prompt()
    append_system = (
        ["--append-system-prompt", system_prompt] if system_prompt else []
    )
    return ["pi", "--extension", str(ext_path)] + append_system + args


def cmd_pi(args: list[str]) -> int:
    if _starts_new_session(args):
        args = ["--session-id", new_session_id(), *args]
    cmd = _build_pi_cmd(args)
    env = agent_env()
    env["VERP_PID"] = str(os.getpid())
    try:
        result = subprocess.run(cmd, env=env)
        return result.returncode
    finally:
        try:
            remove_agents_by_pid(os.getpid())
            # If pi crashed partway through a team message, its lead hears
            # about it now rather than at the next lazy check.
            from verp.teams import resolve_stopped

            resolve_stopped()
        except Exception:
            pass
