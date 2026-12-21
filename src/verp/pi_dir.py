import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path

from verp.db import get_config_value, set_config_value
from verp.paths import DATA_DIR, PI_DIR

_PI_PACKAGE_DIR = Path(__file__).parent / "_pi"  # contains verp.ts and skills/

PI_DIR_VERSION = 37


def _migrate_to_v1(conn: sqlite3.Connection) -> None:
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def _migrate_to_v2(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (now includes resources_discover).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)

    # Deploy skills directory.
    src_skills = _PI_PACKAGE_DIR / "skills"
    dest_skills = PI_DIR / "skills"
    PI_DIR.mkdir(parents=True, exist_ok=True)
    if dest_skills.exists():
        shutil.rmtree(dest_skills)
    shutil.copytree(src_skills, dest_skills)


def _migrate_to_v3(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (Ctrl+\ handler: drop --focus flag).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v4(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (Ctrl+\ handler: ensure agent registered).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v5(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (Ctrl+\ handler: use hook_jump, not hook_agent_settled).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v6(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (compaction hooks: hook_compact_start/end).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v7(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (drop hook_session_start; sessions table removed).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v8(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (session IDs from getSessionId()).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v9(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (hook_session_start moves team members to
    # their new session).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v10(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (hook_session_start runs on every session
    # start and registers the agent).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v11(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (hook_session_start reports ephemeral
    # sessions).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v12(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team membership fetched on nudges through
    # the agent socket).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v13(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (/team join).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v14(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (/verp-add and project_add_repo).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v15(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team rules in the system prompt) and the
    # skills directory.
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)
    src_skills = _PI_PACKAGE_DIR / "skills"
    dest_skills = PI_DIR / "skills"
    PI_DIR.mkdir(parents=True, exist_ok=True)
    if dest_skills.exists():
        shutil.rmtree(dest_skills)
    shutil.copytree(src_skills, dest_skills)


def _migrate_to_v16(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team tools activated by role, team_list).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v17(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_send and message delivery).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v18(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team join and leave notices).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v19(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_ask).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v20(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (error replies).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v21(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_history).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v22(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (run source for the monitor).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v23(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_status, and context usage reported
    # with hooks).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v24(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_peek).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v25(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (task tools).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v26(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (task_assign).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v27(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team notes and lead context).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v28(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_resume and team_stop).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v29(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_spawn, and status while a dialog is
    # open).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v30(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_create_subteam).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v31(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_retire).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v32(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_compact, and failed compactions).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v33(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_handoff and /verp-handoff).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v34(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team.confirm_spawn setting).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v35(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (team_retire on subteams).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v36(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (task_link).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


def _migrate_to_v37(conn: sqlite3.Connection) -> None:
    # Redeploy updated verp.ts (scrollable confirmations).
    src = _PI_PACKAGE_DIR / "verp.ts"
    dest = DATA_DIR / "pi-extension.ts"
    shutil.copy2(src, dest)


_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    1: _migrate_to_v1,
    2: _migrate_to_v2,
    3: _migrate_to_v3,
    4: _migrate_to_v4,
    5: _migrate_to_v5,
    6: _migrate_to_v6,
    7: _migrate_to_v7,
    8: _migrate_to_v8,
    9: _migrate_to_v9,
    10: _migrate_to_v10,
    11: _migrate_to_v11,
    12: _migrate_to_v12,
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
    34: _migrate_to_v34,
    35: _migrate_to_v35,
    36: _migrate_to_v36,
    37: _migrate_to_v37,
}


def init_pi_dir(conn: sqlite3.Connection) -> None:
    current = get_config_value(conn, "pi_dir_version")
    if current >= PI_DIR_VERSION:
        return
    for version in range(current + 1, PI_DIR_VERSION + 1):
        with conn:
            _MIGRATIONS[version](conn)
            set_config_value(conn, "pi_dir_version", version)
