import shutil
import sqlite3
from pathlib import Path

import pytest

from verp.db import _MIGRATIONS, SCHEMA_VERSION, _VERSIONS_DIR, init_db


def _columns(
    conn: sqlite3.Connection, table: str
) -> list[tuple[str, str, bool]]:
    return [
        (row["name"], row["type"], bool(row["notnull"]))
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    ]


def _pk(conn: sqlite3.Connection, table: str) -> set[str]:
    return {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        if row["pk"]
    }


@pytest.fixture()
def data_dir(tmp_path: Path):  # type: ignore[no-untyped-def]
    yield tmp_path
    shutil.rmtree(tmp_path, ignore_errors=True)


def test_migrate_from_zero(data_dir: Path) -> None:
    conn = init_db(data_dir)
    try:
        assert (
            conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        )

        # --- projects ---
        assert _columns(conn, "projects") == [
            ("name", "TEXT", False),
            ("path", "TEXT", True),
            ("branch", "TEXT", True),
            ("version", "INTEGER", True),
        ]
        assert _pk(conn, "projects") == {"name"}

        # --- project_repos ---
        assert _columns(conn, "project_repos") == [
            ("project_name", "TEXT", True),
            ("repo", "TEXT", True),
        ]
        assert _pk(conn, "project_repos") == {"project_name", "repo"}

        # --- agents ---
        assert _columns(conn, "agents") == [
            ("session_id", "TEXT", False),
            ("directory", "TEXT", True),
            ("status", "TEXT", True),
            ("tool", "TEXT", False),
            ("updated_at", "INTEGER", True),
            ("verp_pid", "INTEGER", False),
            ("terminal_app", "TEXT", False),
            ("terminal_data", "TEXT", False),
            ("agent_type", "TEXT", True),
            ("pinned", "INTEGER", True),
            ("ephemeral", "INTEGER", True),
            ("run_source", "TEXT", False),
            ("run_peer", "TEXT", False),
            ("context_tokens", "INTEGER", False),
            ("context_window", "INTEGER", False),
        ]
        assert _pk(conn, "agents") == {"session_id"}

        # --- config ---
        assert _columns(conn, "config") == [
            ("key", "TEXT", False),
            ("value", "TEXT", True),
        ]
        assert _pk(conn, "config") == {"key"}

        # --- teams ---
        assert _columns(conn, "teams") == [
            ("id", "INTEGER", False),
            ("name", "TEXT", True),
            ("parent_team_id", "INTEGER", False),
            ("root_dir", "TEXT", True),
            ("created_at", "INTEGER", True),
            ("brief", "TEXT", True),
            ("notes", "TEXT", True),
            ("archived_at", "INTEGER", False),
        ]
        assert _pk(conn, "teams") == {"id"}

        # --- members ---
        assert _columns(conn, "members") == [
            ("id", "INTEGER", False),
            ("team_id", "INTEGER", True),
            ("name", "TEXT", True),
            ("role", "TEXT", True),
            ("session_id", "TEXT", True),
            ("cwd", "TEXT", True),
            ("created_at", "INTEGER", True),
            ("archived_at", "INTEGER", False),
        ]
        assert _pk(conn, "members") == {"id"}

        # --- messages ---
        assert _columns(conn, "messages") == [
            ("id", "INTEGER", False),
            ("from_member_id", "INTEGER", True),
            ("to_member_id", "INTEGER", True),
            ("kind", "TEXT", True),
            ("body", "TEXT", True),
            ("in_reply_to", "INTEGER", False),
            ("outcome", "TEXT", False),
            ("created_at", "INTEGER", True),
            ("delivered_at", "INTEGER", False),
        ]
        assert _pk(conn, "messages") == {"id"}

        # --- tasks ---
        assert _columns(conn, "tasks") == [
            ("id", "INTEGER", False),
            ("team_id", "INTEGER", True),
            ("title", "TEXT", True),
            ("body", "TEXT", True),
            ("assignee_member_id", "INTEGER", False),
            ("external_ref", "TEXT", False),
            ("external_url", "TEXT", False),
            ("created_at", "INTEGER", True),
            ("closed_at", "INTEGER", False),
        ]
        assert _pk(conn, "tasks") == {"id"}

        # --- no sessions table ---
        assert _columns(conn, "sessions") == []

        # --- deployed files match versioned sources ---
        assert (data_dir / "kitty" / "verp.conf").read_text() == (
            _VERSIONS_DIR / "20" / "kitty" / "verp.conf"
        ).read_text()

        # --- no unexpected files ---
        actual = {
            p.relative_to(data_dir) for p in data_dir.rglob("*") if p.is_file()
        }
        expected = {
            Path("verp.db"),
            Path("verp.db-wal"),
            Path("verp.db-shm"),
            Path("kitty/verp.conf"),
        }
        assert actual == expected

    finally:
        conn.close()


def test_migrate_members_to_v27(data_dir: Path) -> None:
    conn = sqlite3.connect(data_dir / "verp.db")
    for version in range(1, 27):
        with conn:
            _MIGRATIONS[version](conn, data_dir)
    conn.execute("PRAGMA user_version = 26")
    with conn:
        conn.execute(
            "INSERT INTO teams (name, root_dir, created_at)"
            " VALUES ('platform', '/w', 1)"
        )
        conn.execute(
            "INSERT INTO members"
            " (team_id, name, role, session_id, cwd, created_at)"
            " VALUES (1, 'lead', 'lead', 's1', '/w/platform/_', 2)"
        )
    conn.close()

    conn = init_db(data_dir)
    try:
        row = conn.execute("SELECT * FROM members").fetchone()
        assert tuple(row) == (
            1,
            1,
            "lead",
            "lead",
            "s1",
            "/w/platform/_",
            2,
            None,
        )
        # Archived members don't hold their name or session.
        with conn:
            conn.execute("UPDATE members SET archived_at = 3")
            conn.execute(
                "INSERT INTO members"
                " (team_id, name, role, session_id, cwd, created_at)"
                " VALUES (1, 'lead', 'lead', 's1', '/w/platform/_', 4)"
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO members"
                " (team_id, name, role, session_id, cwd, created_at)"
                " VALUES (1, 'lead', 'member', 's2', '/w', 5)"
            )
    finally:
        conn.close()


def test_connection_uses_wal(data_dir: Path) -> None:
    conn = init_db(data_dir)
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode == "wal"
    finally:
        conn.close()
