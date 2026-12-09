from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from verp.time import now_ms


class AgentKind(StrEnum):
    PI = "pi"


AGENT_KIND_PREFIX: dict[AgentKind, str] = {
    AgentKind.PI: "pi",
}


SHORT_ID_LENGTH = 8


def short_id(session_id: str) -> str:
    """The displayed form of a session ID: its first 8 characters."""
    return session_id[:SHORT_ID_LENGTH]


class DirectoryParts(NamedTuple):
    project_name: str | None  # highlighted portion, None if not under a project
    suffix: str  # greyed portion (relative path, ~/path, or full path)


def directory_parts(directory: str) -> DirectoryParts:
    """Compute the display parts of a directory path for agent list rendering."""
    from verp.db import project_name_at

    path = Path(directory)
    name = project_name_at(path)
    if name is not None:
        return DirectoryParts(project_name=name, suffix="")
    for p in path.parents:
        name = project_name_at(p)
        if name is not None:
            return DirectoryParts(
                project_name=name, suffix=f"/{path.relative_to(p)}"
            )
    home = Path.home()
    try:
        return DirectoryParts(
            project_name=None, suffix=f"~/{path.relative_to(home)}"
        )
    except ValueError:
        return DirectoryParts(project_name=None, suffix=directory)


def format_age(updated_at: int) -> str:
    secs = (now_ms() - updated_at) // 1000
    if secs < 60:
        return f"{secs}s ago"
    if secs < 3600:
        return f"{secs // 60}m ago"
    if secs < 86400:
        return f"{secs // 3600}h ago"
    return f"{secs // 86400}d ago"
