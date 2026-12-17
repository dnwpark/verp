import json
import shutil
import sqlite3
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from verp.agent import AgentKind
from verp.paths import DATA_DIR


class AgentStatus(StrEnum):
    WORKING = "working"
    WAITING_PROMPT = "waiting_prompt"
    COMPACTING = "compacting"
    WAITING_CONFIRMATION = "waiting_confirmation"
    PAUSED = "paused"


class RunSource(StrEnum):
    """What started an agent's current run."""

    USER = "user"
    LEAD = "lead"
    REPLY = "reply"


class MemberRole(StrEnum):
    LEAD = "lead"
    MEMBER = "member"


class MessageKind(StrEnum):
    SEND = "send"
    ASK = "ask"
    REPLY = "reply"


class Outcome(StrEnum):
    """How the run that answers a message ended."""

    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    ERROR = "error"
    STOPPED = "stopped"


@dataclass
class MessageInfo:
    id: int
    from_member_id: int
    to_member_id: int
    kind: MessageKind
    body: str
    in_reply_to: int | None
    outcome: Outcome | None
    created_at: int
    delivered_at: int | None


@dataclass
class TaskInfo:
    id: int
    team_id: int
    title: str
    body: str
    assignee_member_id: int | None
    external_ref: str | None
    external_url: str | None
    created_at: int
    closed_at: int | None


@dataclass
class TeamInfo:
    id: int
    name: str
    parent_team_id: int | None
    root_dir: str
    created_at: int
    # What the team is for, as given when it was created.
    brief: str = ""
    # The lead's plan and decisions, kept across compaction and sessions.
    notes: str = ""
    archived_at: int | None = None


@dataclass
class MemberInfo:
    id: int
    team_id: int
    name: str
    role: MemberRole
    session_id: str
    cwd: str
    created_at: int
    archived_at: int | None = None


@dataclass
class ProjectInfo:
    name: str
    path: str
    branch: str
    repos: list[str]
    version: int


@dataclass
class TerminalInfo:
    app: str
    data: dict[str, Any]


@dataclass
class AgentInfo:
    session_id: str
    directory: str
    status: AgentStatus
    tool: str | None
    updated_at: int
    verp_pid: int | None = None
    terminal: TerminalInfo | None = None
    agent_type: AgentKind = AgentKind.PI
    pinned: bool = False
    ephemeral: bool = False
    run_source: RunSource | None = None
    # The lead whose message started the run, or the member whose reply
    # did ("platform/tests +1" when several replies were combined).
    run_peer: str | None = None
    # pi's own context usage, as of the last hook that reported it. Tokens
    # are unknown right after a compaction.
    context_tokens: int | None = None
    context_window: int | None = None


_VERSIONS_DIR = Path(__file__).parent / "_versions"
SCHEMA_VERSION = 33


def _db_path(data_dir: Path) -> Path:
    return data_dir / "verp.db"


def _make_connection(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    # timeout=5.0 (the default, made explicit) waits on locks held by other
    # verp processes instead of failing immediately.
    conn = sqlite3.connect(_db_path(data_dir), timeout=5.0)
    # WAL lets readers (e.g. the monitor) proceed while hooks write. The mode
    # is persistent, so this only changes anything on the first connection.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def _db(data_dir: Path = DATA_DIR) -> Generator[sqlite3.Connection, None, None]:
    conn = _make_connection(data_dir)
    try:
        yield conn
    finally:
        conn.close()


def _migrate_to_v1(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS projects (
            name TEXT PRIMARY KEY,
            path TEXT NOT NULL,
            branch TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS project_repos (
            project_name TEXT NOT NULL
                REFERENCES projects(name) ON DELETE CASCADE,
            repo TEXT NOT NULL,
            PRIMARY KEY (project_name, repo)
        )
    """)


def _migrate_to_v2(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute(
        "ALTER TABLE projects ADD COLUMN version INTEGER NOT NULL DEFAULT 0"
    )


def _migrate_to_v4(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS agents (
            session_id   TEXT PRIMARY KEY,
            project_name TEXT NOT NULL REFERENCES projects(name) ON DELETE CASCADE,
            status       TEXT NOT NULL,
            tool         TEXT,
            updated_at   INTEGER NOT NULL
        )
    """)


def _migrate_to_v6(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute("UPDATE agents SET updated_at = updated_at * 1000")


def _migrate_to_v11(conn: sqlite3.Connection, data_dir: Path) -> None:
    v11 = _VERSIONS_DIR / "11"

    track = data_dir / "track.sh"
    shutil.copy2(v11 / "track.sh", track)
    track.chmod(0o755)

    shutil.copy2(
        v11 / "claude_settings.json", data_dir / "claude-settings.json"
    )


def _migrate_to_v14(conn: sqlite3.Connection, data_dir: Path) -> None:
    track = data_dir / "track.sh"
    shutil.copy2(_VERSIONS_DIR / "14" / "track.sh", track)
    track.chmod(0o755)


def _migrate_to_v15(conn: sqlite3.Connection, data_dir: Path) -> None:
    track = data_dir / "track.sh"
    shutil.copy2(_VERSIONS_DIR / "15" / "track.sh", track)
    track.chmod(0o755)


def _migrate_to_v13(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute("DROP TABLE IF EXISTS agents")
    conn.execute("""
        CREATE TABLE agents (
            session_id  TEXT PRIMARY KEY,
            directory   TEXT NOT NULL,
            status      TEXT NOT NULL,
            tool        TEXT,
            updated_at  INTEGER NOT NULL
        )
    """)


def _migrate_to_v16(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute("ALTER TABLE agents ADD COLUMN verp_pid INTEGER")


def _migrate_to_v17(conn: sqlite3.Connection, data_dir: Path) -> None:
    shutil.copy2(
        _VERSIONS_DIR / "17" / "claude_settings.json",
        data_dir / "claude-settings.json",
    )


def _migrate_to_v18(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS config (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)
    conn.execute(
        "INSERT OR IGNORE INTO config (key, value) VALUES ('claude_dir_version', '0')"
    )


def _migrate_to_v19(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            verp_pid   INTEGER PRIMARY KEY,
            session_id TEXT NOT NULL
        )
    """)


def _migrate_to_v20(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute("ALTER TABLE agents ADD COLUMN terminal_app  TEXT")
    conn.execute("ALTER TABLE agents ADD COLUMN terminal_data TEXT")
    kitty_dir = data_dir / "kitty"
    kitty_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        _VERSIONS_DIR / "20" / "kitty" / "verp.conf", kitty_dir / "verp.conf"
    )


def _migrate_to_v21(conn: sqlite3.Connection, data_dir: Path) -> None:
    # Make Stop and UserPromptSubmit async — synchronous hooks with the
    # default 600s timeout caused Claude to hang after each response.
    shutil.copy2(
        _VERSIONS_DIR / "21" / "claude_settings.json",
        data_dir / "claude-settings.json",
    )


def _migrate_to_v22(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute(
        "ALTER TABLE agents ADD COLUMN agent_type TEXT NOT NULL DEFAULT 'claude'"
    )


def _migrate_to_v23(conn: sqlite3.Connection, data_dir: Path) -> None:
    conn.execute(
        "ALTER TABLE agents ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0"
    )


def _migrate_to_v24(conn: sqlite3.Connection, data_dir: Path) -> None:
    # Remove Claude support: drop Claude agents and Claude-only state.
    conn.execute("DELETE FROM agents WHERE agent_type != 'pi'")
    conn.execute(
        "DELETE FROM agents"
        " WHERE status IN ('waiting_permission', 'asking_question')"
    )
    conn.execute("DELETE FROM config WHERE key = 'claude_dir_version'")
    conn.execute("DROP TABLE IF EXISTS sessions")
    for name in ("track.sh", "claude-settings.json"):
        (data_dir / name).unlink(missing_ok=True)
    for name in ("claude_dir", "debug"):
        shutil.rmtree(data_dir / name, ignore_errors=True)


def _migrate_to_v25(conn: sqlite3.Connection, data_dir: Path) -> None:
    # Teams and their members.
    conn.execute("""
        CREATE TABLE teams (
            id             INTEGER PRIMARY KEY,
            name           TEXT NOT NULL,
            parent_team_id INTEGER REFERENCES teams(id),
            root_dir       TEXT NOT NULL,
            created_at     INTEGER NOT NULL,
            UNIQUE (parent_team_id, name)
        )
    """)
    # UNIQUE treats NULL parents as distinct, so top-level names need their
    # own index. They must be unique across roots: the lead project
    # `<team>/_` would collide otherwise.
    conn.execute(
        "CREATE UNIQUE INDEX teams_top_level_name ON teams(name)"
        " WHERE parent_team_id IS NULL"
    )
    conn.execute("""
        CREATE TABLE members (
            id         INTEGER PRIMARY KEY,
            team_id    INTEGER NOT NULL REFERENCES teams(id),
            name       TEXT NOT NULL,
            role       TEXT NOT NULL,
            session_id TEXT NOT NULL UNIQUE,
            cwd        TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            UNIQUE (team_id, name)
        )
    """)
    conn.execute(
        "CREATE UNIQUE INDEX members_one_lead ON members(team_id)"
        " WHERE role = 'lead'"
    )


def _migrate_to_v26(conn: sqlite3.Connection, data_dir: Path) -> None:
    # Sessions started with --no-session, which can't be resumed.
    conn.execute(
        "ALTER TABLE agents ADD COLUMN ephemeral INTEGER NOT NULL DEFAULT 0"
    )


def _migrate_to_v27(conn: sqlite3.Connection, data_dir: Path) -> None:
    # Detached members are archived instead of deleted. Names and sessions
    # only need to be unique among active members, so a session or name
    # can be reused after detach.
    conn.execute("""
        CREATE TABLE members_new (
            id          INTEGER PRIMARY KEY,
            team_id     INTEGER NOT NULL REFERENCES teams(id),
            name        TEXT NOT NULL,
            role        TEXT NOT NULL,
            session_id  TEXT NOT NULL,
            cwd         TEXT NOT NULL,
            created_at  INTEGER NOT NULL,
            archived_at INTEGER
        )
    """)
    conn.execute(
        "INSERT INTO members_new"
        " (id, team_id, name, role, session_id, cwd, created_at)"
        " SELECT id, team_id, name, role, session_id, cwd, created_at"
        " FROM members"
    )
    conn.execute("DROP TABLE members")
    conn.execute("ALTER TABLE members_new RENAME TO members")
    conn.execute(
        "CREATE UNIQUE INDEX members_active_name ON members(team_id, name)"
        " WHERE archived_at IS NULL"
    )
    conn.execute(
        "CREATE UNIQUE INDEX members_active_session ON members(session_id)"
        " WHERE archived_at IS NULL"
    )
    conn.execute(
        "CREATE UNIQUE INDEX members_one_lead ON members(team_id)"
        " WHERE role = 'lead' AND archived_at IS NULL"
    )


def _migrate_to_v28(conn: sqlite3.Connection, data_dir: Path) -> None:
    # Messages between a lead and its members. A `send` is outstanding
    # until a `reply` points at it with `in_reply_to`.
    conn.execute("""
        CREATE TABLE messages (
            id             INTEGER PRIMARY KEY,
            from_member_id INTEGER NOT NULL REFERENCES members(id),
            to_member_id   INTEGER NOT NULL REFERENCES members(id),
            kind           TEXT NOT NULL,
            body           TEXT NOT NULL,
            in_reply_to    INTEGER REFERENCES messages(id),
            outcome        TEXT,
            created_at     INTEGER NOT NULL,
            delivered_at   INTEGER
        )
    """)
    conn.execute(
        "CREATE INDEX messages_undelivered ON messages(to_member_id)"
        " WHERE delivered_at IS NULL"
    )
    conn.execute(
        "CREATE UNIQUE INDEX messages_one_reply ON messages(in_reply_to)"
        " WHERE in_reply_to IS NOT NULL"
    )


def _migrate_to_v29(conn: sqlite3.Connection, data_dir: Path) -> None:
    # What started each agent's current run, for the monitor.
    conn.execute("ALTER TABLE agents ADD COLUMN run_source TEXT")
    conn.execute("ALTER TABLE agents ADD COLUMN run_peer TEXT")


def _migrate_to_v30(conn: sqlite3.Connection, data_dir: Path) -> None:
    # Context usage as pi reports it, for team_status.
    conn.execute("ALTER TABLE agents ADD COLUMN context_tokens INTEGER")
    conn.execute("ALTER TABLE agents ADD COLUMN context_window INTEGER")


def _migrate_to_v31(conn: sqlite3.Connection, data_dir: Path) -> None:
    # A team's tasks: what the work is and who's doing it. A task is open
    # until `closed_at` is set.
    conn.execute("""
        CREATE TABLE tasks (
            id                 INTEGER PRIMARY KEY,
            team_id            INTEGER NOT NULL REFERENCES teams(id),
            title              TEXT NOT NULL,
            body               TEXT NOT NULL,
            assignee_member_id INTEGER REFERENCES members(id),
            external_ref       TEXT,
            external_url       TEXT,
            created_at         INTEGER NOT NULL,
            closed_at          INTEGER
        )
    """)


def _migrate_to_v32(conn: sqlite3.Connection, data_dir: Path) -> None:
    # A team's brief and its lead's notes.
    conn.execute("ALTER TABLE teams ADD COLUMN brief TEXT NOT NULL DEFAULT ''")
    conn.execute("ALTER TABLE teams ADD COLUMN notes TEXT NOT NULL DEFAULT ''")


def _migrate_to_v33(conn: sqlite3.Connection, data_dir: Path) -> None:
    # Retired subteams are archived. Their names stay taken, since the
    # unique constraints are part of the table.
    conn.execute("ALTER TABLE teams ADD COLUMN archived_at INTEGER")


_MIGRATIONS: dict[int, Callable[[sqlite3.Connection, Path], None]] = {
    1: _migrate_to_v1,
    2: _migrate_to_v2,
    3: lambda conn, _: None,
    4: _migrate_to_v4,
    5: lambda conn, _: None,
    6: _migrate_to_v6,
    7: lambda conn, _: None,
    8: lambda conn, _: None,
    9: lambda conn, _: None,
    10: lambda conn, _: None,
    11: _migrate_to_v11,
    12: lambda conn, _: None,
    13: _migrate_to_v13,
    14: _migrate_to_v14,
    15: _migrate_to_v15,
    16: _migrate_to_v16,
    17: _migrate_to_v17,
    18: _migrate_to_v18,
    19: _migrate_to_v19,
    20: _migrate_to_v20,
    21: _migrate_to_v21,
    22: _migrate_to_v22,
    23: _migrate_to_v23,
    24: _migrate_to_v24,
    25: _migrate_to_v25,
    26: _migrate_to_v26,
    27: _migrate_to_v27,
    28: _migrate_to_v28,
    29: _migrate_to_v29,
    30: _migrate_to_v30,
    31: _migrate_to_v31,
    32: _migrate_to_v32,
    33: _migrate_to_v33,
}


def get_config_value(conn: sqlite3.Connection, key: str) -> int:
    row = conn.execute(
        "SELECT value FROM config WHERE key = ?", (key,)
    ).fetchone()
    return int(row["value"]) if row is not None else 0


def set_config_value(conn: sqlite3.Connection, key: str, version: int) -> None:
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
            (key, str(version)),
        )


def init_db(data_dir: Path) -> sqlite3.Connection:
    conn = _make_connection(data_dir)
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current < SCHEMA_VERSION:
        for version in range(current + 1, SCHEMA_VERSION + 1):
            with conn:
                _MIGRATIONS[version](conn, data_dir)
            conn.execute(f"PRAGMA user_version = {version}")
    from verp.focus._focusers._kitty import ensure_kitty_config

    ensure_kitty_config()
    return conn


def project_exists(name: str) -> bool:
    if not _db_path(DATA_DIR).exists():
        return False
    with _db() as conn:
        row = conn.execute(
            "SELECT 1 FROM projects WHERE name = ?", (name,)
        ).fetchone()
    return row is not None


def get_project(name: str) -> ProjectInfo | None:
    if not _db_path(DATA_DIR).exists():
        return None
    with _db() as conn:
        row = conn.execute(
            "SELECT name, path, branch, version FROM projects WHERE name = ?",
            (name,),
        ).fetchone()
        if row is None:
            return None
        repos = [
            str(r[0])
            for r in conn.execute(
                "SELECT repo FROM project_repos"
                " WHERE project_name = ? ORDER BY rowid",
                (name,),
            ).fetchall()
        ]
    return ProjectInfo(
        name=str(row["name"]),
        path=str(row["path"]),
        branch=str(row["branch"]),
        repos=repos,
        version=int(row["version"]),
    )


def add_project(name: str, project_info: ProjectInfo) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO projects (name, path, branch, version) VALUES (?, ?, ?, ?)",
                (
                    name,
                    project_info.path,
                    project_info.branch,
                    project_info.version,
                ),
            )
            conn.execute(
                "DELETE FROM project_repos WHERE project_name = ?", (name,)
            )
            for repo in project_info.repos:
                conn.execute(
                    "INSERT INTO project_repos (project_name, repo) VALUES (?, ?)",
                    (name, repo),
                )


def set_project_version(name: str, version: int) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE projects SET version = ? WHERE name = ?",
                (version, name),
            )


def delete_project(name: str) -> None:
    with _db() as conn:
        with conn:
            conn.execute("DELETE FROM projects WHERE name = ?", (name,))


def all_project_infos() -> list[ProjectInfo]:
    if not _db_path(DATA_DIR).exists():
        return []
    with _db() as conn:
        rows = conn.execute(
            "SELECT name, path, branch, version FROM projects ORDER BY name"
        ).fetchall()
        result = []
        for row in rows:
            repos = [
                str(r[0])
                for r in conn.execute(
                    "SELECT repo FROM project_repos"
                    " WHERE project_name = ? ORDER BY rowid",
                    (row["name"],),
                ).fetchall()
            ]
            result.append(
                ProjectInfo(
                    name=str(row["name"]),
                    path=str(row["path"]),
                    branch=str(row["branch"]),
                    repos=repos,
                    version=int(row["version"]),
                )
            )
    return result


def get_project_branch(name: str) -> str | None:
    if not _db_path(DATA_DIR).exists():
        return None
    with _db() as conn:
        row = conn.execute(
            "SELECT branch FROM projects WHERE name = ?", (name,)
        ).fetchone()
    return str(row["branch"]) if row is not None else None


def is_repo_in_project(project_name: str, repo: str) -> bool:
    if not _db_path(DATA_DIR).exists():
        return False
    with _db() as conn:
        row = conn.execute(
            "SELECT 1 FROM project_repos WHERE project_name = ? AND repo = ?",
            (project_name, repo),
        ).fetchone()
    return row is not None


def projects_using_repo(repo: str) -> list[str]:
    if not _db_path(DATA_DIR).exists():
        return []
    with _db() as conn:
        rows = conn.execute(
            "SELECT project_name FROM project_repos WHERE repo = ? ORDER BY project_name",
            (repo,),
        ).fetchall()
    return [str(row["project_name"]) for row in rows]


def add_repo_to_project(project_name: str, repo: str) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "INSERT INTO project_repos (project_name, repo) VALUES (?, ?)",
                (project_name, repo),
            )


def remove_repo_from_project(project_name: str, repo: str) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "DELETE FROM project_repos WHERE project_name = ? AND repo = ?",
                (project_name, repo),
            )


def project_name_at(path: Path) -> str | None:
    """Name of the project whose directory is exactly `path`, if any."""
    if not _db_path(DATA_DIR).exists():
        return None
    with _db() as conn:
        row = conn.execute(
            "SELECT name FROM projects WHERE path = ?", (str(path),)
        ).fetchone()
    return None if row is None else str(row["name"])


def is_project_dir(path: Path) -> bool:
    return project_name_at(path) is not None


def _verp_pid() -> int | None:
    import os

    pid_str = os.environ.get("VERP_PID", "")
    if pid_str:
        try:
            return int(pid_str)
        except ValueError:
            return None
    return None


def _terminal_info() -> TerminalInfo | None:
    import os

    if listen_on := os.environ.get("KITTY_LISTEN_ON"):
        return TerminalInfo(app="kitty", data={"listen_on": listen_on})
    if os.environ.get("KITTY_WINDOW_ID"):
        return TerminalInfo(app="kitty", data={})
    if term_program := os.environ.get("TERM_PROGRAM"):
        return TerminalInfo(app=term_program, data={})
    return None


def set_agent_status(
    session_id: str,
    directory: str,
    status: AgentStatus,
    timestamp: int,
    agent_type: AgentKind,
    only_if_new: bool = False,
) -> None:
    """Create agent if needed and set status. Uses timestamp guard.

    With `only_if_new`, an existing agent is left unchanged.
    """
    on_conflict = (
        " ON CONFLICT(session_id) DO NOTHING"
        if only_if_new
        else " ON CONFLICT(session_id) DO UPDATE SET"
        "     status = excluded.status,"
        "     updated_at = excluded.updated_at"
        " WHERE excluded.updated_at >= agents.updated_at"
    )
    pid = _verp_pid()
    terminal = _terminal_info()
    terminal_app = terminal.app if terminal else None
    terminal_data = json.dumps(terminal.data) if terminal else None
    with _db() as conn:
        with conn:
            conn.execute(
                "INSERT INTO agents"
                " (session_id, directory, status, tool, updated_at, verp_pid, terminal_app, terminal_data, agent_type)"
                " VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?)" + on_conflict,
                (
                    session_id,
                    directory,
                    status,
                    timestamp,
                    pid,
                    terminal_app,
                    terminal_data,
                    agent_type,
                ),
            )


def set_agent_run_source(
    session_id: str, source: RunSource | None, peer: str | None
) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE agents SET run_source = ?, run_peer = ?"
                " WHERE session_id = ?",
                (source, peer, session_id),
            )


def set_agent_context(session_id: str, tokens: int | None, window: int) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE agents SET context_tokens = ?, context_window = ?"
                " WHERE session_id = ?",
                (tokens, window, session_id),
            )


def set_agent_status_by_session(session_id: str, status: AgentStatus) -> None:
    """Directly set an agent's status by session ID (for manual status changes)."""
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE agents SET status = ? WHERE session_id = ?",
                (status, session_id),
            )


def toggle_agent_pin(session_id: str) -> None:
    """Toggle the pinned flag for an agent (does not affect status or updated_at)."""
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE agents SET pinned = NOT pinned WHERE session_id = ?",
                (session_id,),
            )


def has_agent_by_verp_pid(verp_pid: int) -> bool:
    if not _db_path(DATA_DIR).exists():
        return False
    with _db() as conn:
        row = conn.execute(
            "SELECT 1 FROM agents WHERE verp_pid = ?", (verp_pid,)
        ).fetchone()
    return row is not None


def remove_agents_by_pid(pid: int) -> None:
    with _db() as conn:
        with conn:
            conn.execute("DELETE FROM agents WHERE verp_pid = ?", (pid,))


def set_agent_tool(session_id: str, tool: str) -> None:
    """Set tool on an existing agent."""
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE agents SET tool = ? WHERE session_id = ?",
                (tool, session_id),
            )


def reset_agent_tool(session_id: str) -> None:
    """Clear tool on an existing agent."""
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE agents SET tool = NULL WHERE session_id = ?",
                (session_id,),
            )


def remove_agent(session_id: str) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "DELETE FROM agents WHERE session_id = ?", (session_id,)
            )


def _terminal_from_row(row: sqlite3.Row) -> TerminalInfo | None:
    app = row["terminal_app"]
    if not app:
        return None
    data: dict[str, Any] = {}
    raw = row["terminal_data"]
    if raw:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            pass
    return TerminalInfo(app=str(app), data=data)


_AGENT_COLUMNS = (
    "SELECT session_id, directory, status, tool, updated_at, verp_pid,"
    "       terminal_app, terminal_data, agent_type, pinned, ephemeral,"
    "       run_source, run_peer, context_tokens, context_window"
    " FROM agents"
)


def _agent_info_from_row(row: sqlite3.Row) -> AgentInfo:
    try:
        agent_type = AgentKind(str(row["agent_type"]))
    except ValueError:
        agent_type = AgentKind.PI
    return AgentInfo(
        session_id=str(row["session_id"]),
        directory=str(row["directory"]),
        status=AgentStatus(str(row["status"])),
        tool=str(row["tool"]) if row["tool"] is not None else None,
        updated_at=int(row["updated_at"]),
        verp_pid=int(row["verp_pid"]) if row["verp_pid"] is not None else None,
        terminal=_terminal_from_row(row),
        agent_type=agent_type,
        pinned=bool(row["pinned"]),
        ephemeral=bool(row["ephemeral"]),
        run_source=(
            None
            if row["run_source"] is None
            else RunSource(str(row["run_source"]))
        ),
        run_peer=None if row["run_peer"] is None else str(row["run_peer"]),
        context_tokens=(
            None
            if row["context_tokens"] is None
            else int(row["context_tokens"])
        ),
        context_window=(
            None
            if row["context_window"] is None
            else int(row["context_window"])
        ),
    )


def get_all_agents() -> list[AgentInfo]:
    if not _db_path(DATA_DIR).exists():
        return []
    with _db() as conn:
        rows = conn.execute(
            _AGENT_COLUMNS + " ORDER BY updated_at DESC"
        ).fetchall()
    return [_agent_info_from_row(row) for row in rows]


def find_agents(fragment: str) -> list[AgentInfo]:
    """Agents whose session ID starts with `fragment`."""
    if not _db_path(DATA_DIR).exists():
        return []
    escaped = (
        fragment.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    with _db() as conn:
        rows = conn.execute(
            _AGENT_COLUMNS + " WHERE session_id LIKE ? ESCAPE '\\'",
            (escaped + "%",),
        ).fetchall()
    return [_agent_info_from_row(row) for row in rows]


def all_teams() -> list[TeamInfo]:
    """Every team, archived ones included, so that paths always resolve."""
    if not _db_path(DATA_DIR).exists():
        return []
    with _db() as conn:
        rows = conn.execute(
            "SELECT id, name, parent_team_id, root_dir, created_at, brief, notes,"
            " archived_at FROM teams ORDER BY id"
        ).fetchall()
    return [
        TeamInfo(
            id=int(row["id"]),
            name=str(row["name"]),
            parent_team_id=(
                None
                if row["parent_team_id"] is None
                else int(row["parent_team_id"])
            ),
            root_dir=str(row["root_dir"]),
            created_at=int(row["created_at"]),
            brief=str(row["brief"]),
            notes=str(row["notes"]),
            archived_at=(
                None if row["archived_at"] is None else int(row["archived_at"])
            ),
        )
        for row in rows
    ]


def all_members(include_archived: bool = False) -> list[MemberInfo]:
    if not _db_path(DATA_DIR).exists():
        return []
    where = "" if include_archived else " WHERE archived_at IS NULL"
    with _db() as conn:
        rows = conn.execute(
            "SELECT id, team_id, name, role, session_id, cwd, created_at,"
            f" archived_at FROM members{where} ORDER BY id"
        ).fetchall()
    return [
        MemberInfo(
            id=int(row["id"]),
            team_id=int(row["team_id"]),
            name=str(row["name"]),
            role=MemberRole(str(row["role"])),
            session_id=str(row["session_id"]),
            cwd=str(row["cwd"]),
            created_at=int(row["created_at"]),
            archived_at=(
                None if row["archived_at"] is None else int(row["archived_at"])
            ),
        )
        for row in rows
    ]


def add_team(
    name: str,
    parent_team_id: int | None,
    root_dir: str,
    lead_name: str,
    lead_session_id: str,
    lead_cwd: str,
    created_at: int,
    brief: str = "",
) -> None:
    """Create a team and its lead member together."""
    with _db() as conn:
        with conn:
            cur = conn.execute(
                "INSERT INTO teams"
                " (name, parent_team_id, root_dir, created_at, brief)"
                " VALUES (?, ?, ?, ?, ?)",
                (name, parent_team_id, root_dir, created_at, brief),
            )
            conn.execute(
                "INSERT INTO members"
                " (team_id, name, role, session_id, cwd, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    cur.lastrowid,
                    lead_name,
                    MemberRole.LEAD,
                    lead_session_id,
                    lead_cwd,
                    created_at,
                ),
            )


def move_member_session(previous_session_id: str, session_id: str) -> bool:
    """Point the active member on `previous_session_id` at `session_id`.

    Returns False if no member had the previous session, or if the new
    session already belongs to another member (eg. `/resume` into another
    member's session), in which case nothing changes.
    """
    if not _db_path(DATA_DIR).exists():
        return False
    with _db() as conn:
        try:
            with conn:
                cur = conn.execute(
                    "UPDATE members SET session_id = ?"
                    " WHERE session_id = ? AND archived_at IS NULL",
                    (session_id, previous_session_id),
                )
        except sqlite3.IntegrityError:
            return False
    return cur.rowcount > 0


def set_agent_ephemeral(session_id: str, ephemeral: bool) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE agents SET ephemeral = ? WHERE session_id = ?",
                (int(ephemeral), session_id),
            )


def add_member(
    team_id: int,
    name: str,
    role: MemberRole,
    session_id: str,
    cwd: str,
    created_at: int,
) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "INSERT INTO members"
                " (team_id, name, role, session_id, cwd, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (team_id, name, role, session_id, cwd, created_at),
            )


def archive_member(member_id: int, archived_at: int) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE members SET archived_at = ? WHERE id = ?",
                (archived_at, member_id),
            )


_MESSAGE_COLUMNS = (
    "SELECT id, from_member_id, to_member_id, kind, body, in_reply_to,"
    " outcome, created_at, delivered_at FROM messages"
)


def _message_from_row(row: sqlite3.Row) -> MessageInfo:
    return MessageInfo(
        id=int(row["id"]),
        from_member_id=int(row["from_member_id"]),
        to_member_id=int(row["to_member_id"]),
        kind=MessageKind(str(row["kind"])),
        body=str(row["body"]),
        in_reply_to=(
            None if row["in_reply_to"] is None else int(row["in_reply_to"])
        ),
        outcome=(
            None if row["outcome"] is None else Outcome(str(row["outcome"]))
        ),
        created_at=int(row["created_at"]),
        delivered_at=(
            None if row["delivered_at"] is None else int(row["delivered_at"])
        ),
    )


def add_message(
    from_member_id: int,
    to_member_id: int,
    kind: MessageKind,
    body: str,
    created_at: int,
    in_reply_to: int | None = None,
    outcome: Outcome | None = None,
) -> int:
    """Insert a message. A second reply to the same message raises
    sqlite3.IntegrityError."""
    with _db() as conn:
        with conn:
            cur = conn.execute(
                "INSERT INTO messages (from_member_id, to_member_id, kind,"
                " body, in_reply_to, outcome, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    from_member_id,
                    to_member_id,
                    kind,
                    body,
                    in_reply_to,
                    outcome,
                    created_at,
                ),
            )
    return int(cur.lastrowid or 0)


def get_message(message_id: int) -> MessageInfo | None:
    with _db() as conn:
        row = conn.execute(
            _MESSAGE_COLUMNS + " WHERE id = ?", (message_id,)
        ).fetchone()
    return None if row is None else _message_from_row(row)


def outstanding_messages() -> list[MessageInfo]:
    """Sends and asks that have no reply yet."""
    if not _db_path(DATA_DIR).exists():
        return []
    with _db() as conn:
        rows = conn.execute(
            _MESSAGE_COLUMNS + " WHERE kind IN ('send', 'ask') AND id NOT IN"
            " (SELECT in_reply_to FROM messages WHERE in_reply_to IS NOT NULL)"
            " ORDER BY id"
        ).fetchall()
    return [_message_from_row(row) for row in rows]


def take_undelivered_messages(
    to_member_id: int, delivered_at: int
) -> list[MessageInfo]:
    """Mark every message waiting for `to_member_id` delivered, and return
    them."""
    with _db() as conn:
        with conn:
            rows = conn.execute(
                _MESSAGE_COLUMNS
                + " WHERE to_member_id = ? AND delivered_at IS NULL"
                # A send that was resolved without being delivered, eg. as
                # `stopped`, is never delivered later.
                " AND id NOT IN (SELECT in_reply_to FROM messages"
                " WHERE in_reply_to IS NOT NULL) ORDER BY id",
                (to_member_id,),
            ).fetchall()
            conn.executemany(
                "UPDATE messages SET delivered_at = ? WHERE id = ?",
                [(delivered_at, row["id"]) for row in rows],
            )
    return [_message_from_row(row) for row in rows]


def take_reply(in_reply_to: int, delivered_at: int) -> MessageInfo | None:
    """The reply to message `in_reply_to`, if any, marked delivered."""
    with _db() as conn:
        with conn:
            row = conn.execute(
                _MESSAGE_COLUMNS + " WHERE in_reply_to = ?", (in_reply_to,)
            ).fetchone()
            if row is not None and row["delivered_at"] is None:
                conn.execute(
                    "UPDATE messages SET delivered_at = ? WHERE id = ?",
                    (delivered_at, row["id"]),
                )
    return None if row is None else _message_from_row(row)


def member_messages(member_id: int) -> list[MessageInfo]:
    """Every message to or from `member_id`, oldest first."""
    if not _db_path(DATA_DIR).exists():
        return []
    with _db() as conn:
        rows = conn.execute(
            _MESSAGE_COLUMNS
            + " WHERE from_member_id = ? OR to_member_id = ? ORDER BY id",
            (member_id, member_id),
        ).fetchall()
    return [_message_from_row(row) for row in rows]


_TASK_COLUMNS = (
    "SELECT id, team_id, title, body, assignee_member_id, external_ref,"
    " external_url, created_at, closed_at FROM tasks"
)


def _task_from_row(row: sqlite3.Row) -> TaskInfo:
    def optional_int(key: str) -> int | None:
        return None if row[key] is None else int(row[key])

    def optional_str(key: str) -> str | None:
        return None if row[key] is None else str(row[key])

    return TaskInfo(
        id=int(row["id"]),
        team_id=int(row["team_id"]),
        title=str(row["title"]),
        body=str(row["body"]),
        assignee_member_id=optional_int("assignee_member_id"),
        external_ref=optional_str("external_ref"),
        external_url=optional_str("external_url"),
        created_at=int(row["created_at"]),
        closed_at=optional_int("closed_at"),
    )


def add_task(
    team_id: int,
    title: str,
    body: str,
    external_ref: str | None,
    external_url: str | None,
    created_at: int,
) -> int:
    with _db() as conn:
        with conn:
            cur = conn.execute(
                "INSERT INTO tasks (team_id, title, body, external_ref,"
                " external_url, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (team_id, title, body, external_ref, external_url, created_at),
            )
    return int(cur.lastrowid or 0)


def team_tasks(team_id: int) -> list[TaskInfo]:
    """A team's tasks, open and closed, oldest first."""
    if not _db_path(DATA_DIR).exists():
        return []
    with _db() as conn:
        rows = conn.execute(
            _TASK_COLUMNS + " WHERE team_id = ? ORDER BY id", (team_id,)
        ).fetchall()
    return [_task_from_row(row) for row in rows]


def assigned_tasks(member_id: int) -> list[TaskInfo]:
    """Open tasks assigned to `member_id`, oldest first."""
    if not _db_path(DATA_DIR).exists():
        return []
    with _db() as conn:
        rows = conn.execute(
            _TASK_COLUMNS
            + " WHERE assignee_member_id = ? AND closed_at IS NULL"
            " ORDER BY id",
            (member_id,),
        ).fetchall()
    return [_task_from_row(row) for row in rows]


def close_task(task_id: int, closed_at: int) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE tasks SET closed_at = ? WHERE id = ?",
                (closed_at, task_id),
            )


def link_task(
    task_id: int, external_ref: str, external_url: str | None
) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE tasks SET external_ref = ?, external_url = ? WHERE id = ?",
                (external_ref, external_url, task_id),
            )


def assign_task(task_id: int, member_id: int) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE tasks SET assignee_member_id = ? WHERE id = ?",
                (member_id, task_id),
            )


def set_team_notes(team_id: int, notes: str) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "UPDATE teams SET notes = ? WHERE id = ?", (notes, team_id)
            )


def open_tasks() -> list[TaskInfo]:
    """Every team's open tasks, oldest first."""
    if not _db_path(DATA_DIR).exists():
        return []
    with _db() as conn:
        rows = conn.execute(
            _TASK_COLUMNS + " WHERE closed_at IS NULL ORDER BY id"
        ).fetchall()
    return [_task_from_row(row) for row in rows]


def delete_team_records(team_ids: list[int]) -> None:
    """Delete these teams with their members, tasks and messages."""
    marks = ",".join("?" * len(team_ids))
    with _db() as conn:
        with conn:
            members = [
                int(r[0])
                for r in conn.execute(
                    f"SELECT id FROM members WHERE team_id IN ({marks})",
                    team_ids,
                ).fetchall()
            ]
            member_marks = ",".join("?" * len(members))
            if members:
                conn.execute(
                    f"DELETE FROM messages WHERE from_member_id IN ({member_marks})"
                    f" OR to_member_id IN ({member_marks})",
                    members + members,
                )
                # Tasks of other teams, eg. the parent team's, can be assigned
                # to a deleted subteam's lead.
                conn.execute(
                    "UPDATE tasks SET assignee_member_id = NULL"
                    f" WHERE assignee_member_id IN ({member_marks})",
                    members,
                )
            conn.execute(
                f"DELETE FROM tasks WHERE team_id IN ({marks})", team_ids
            )
            conn.execute(
                f"DELETE FROM members WHERE team_id IN ({marks})", team_ids
            )
            conn.execute(f"DELETE FROM teams WHERE id IN ({marks})", team_ids)


def get_setting_text(key: str) -> str | None:
    if not _db_path(DATA_DIR).exists():
        return None
    with _db() as conn:
        row = conn.execute(
            "SELECT value FROM config WHERE key = ?", (f"setting:{key}",)
        ).fetchone()
    return None if row is None else str(row["value"])


def set_setting_text(key: str, value: str) -> None:
    with _db() as conn:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
                (f"setting:{key}", value),
            )


def archive_teams(team_ids: list[int], archived_at: int) -> None:
    """Archive these teams and their active members."""
    marks = ",".join("?" * len(team_ids))
    with _db() as conn:
        with conn:
            conn.execute(
                f"UPDATE teams SET archived_at = ? WHERE id IN ({marks})",
                [archived_at, *team_ids],
            )
            conn.execute(
                f"UPDATE members SET archived_at = ? WHERE team_id IN ({marks})"
                " AND archived_at IS NULL",
                [archived_at, *team_ids],
            )
