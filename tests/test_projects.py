import os
from pathlib import Path

import pytest

from tests.conftest import Verp


def test_flat_name_still_works(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("new", "my-project", "origin").returncode == 0
    where = verp("where", cwd=work / "my-project" / "origin")
    assert "project:  my-project" in where.stdout
    assert "branch:   my-project" in where.stdout


def test_nested_name(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    result = verp("new", "platform/user-auth/tests", "origin")
    assert result.returncode == 0, result.stderr
    project_dir = work / "platform" / "user-auth" / "tests"
    assert (project_dir / "origin").is_dir()

    where = verp("where", cwd=project_dir / "origin")
    assert "project:  platform/user-auth/tests" in where.stdout
    assert "branch:   platform/user-auth/tests" in where.stdout

    # Plain folders above a project aren't projects.
    assert verp("where", cwd=work / "platform").returncode == 1


def test_nested_siblings(verp: Verp) -> None:
    assert verp("new", "platform/a", "origin").returncode == 0
    assert verp("new", "platform/b", "origin").returncode == 0
    work: Path = verp.work  # type: ignore[attr-defined]
    for leaf in ["a", "b"]:
        where = verp("where", cwd=work / "platform" / leaf)
        assert f"project:  platform/{leaf}" in where.stdout


@pytest.mark.parametrize(
    "name",
    ["_lead", "platform/_", "platform/_x/tests", "a//b", "a/../b", "a..b"],
)
def test_invalid_names(verp: Verp, name: str) -> None:
    result = verp("new", name)
    assert result.returncode == 1
    assert "invalid project name" in result.stderr


def test_no_project_inside_project(verp: Verp) -> None:
    assert verp("new", "outer", "origin").returncode == 0
    result = verp("new", "outer/inner")
    assert result.returncode == 1
    assert "inside project 'outer'" in result.stderr


def test_name_relative_to_existing_root(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("new", "hello/world", "origin").returncode == 0
    result = verp("new", "friend", cwd=work / "hello")
    assert result.returncode == 0, result.stderr
    where = verp("where", cwd=work / "hello" / "friend")
    assert "project:  hello/friend" in where.stdout
    assert "branch:   hello/friend" in where.stdout


def test_no_new_project_across_existing_root(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    (work / "hello").mkdir()
    assert verp("new", "friend", cwd=work / "hello").returncode == 0
    result = verp("new", "hello/world")
    assert result.returncode == 1
    assert "already has projects named relative to it (friend)" in result.stderr
    assert "run `verp new world` from" in result.stderr
    assert not (work / "hello" / "world").exists()


def test_flat_projects_in_nested_dirs(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    (work / "sub").mkdir()
    assert verp("new", "foo").returncode == 0
    assert verp("new", "bar", cwd=work / "sub").returncode == 0
    where = verp("where", cwd=work / "sub" / "bar")
    assert "project:  bar" in where.stdout


def test_name_relative_to_root_from_deeper_folder(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("new", "a/b/c", "origin").returncode == 0
    result = verp("new", "d", cwd=work / "a" / "b")
    assert result.returncode == 0, result.stderr
    where = verp("where", cwd=work / "a" / "b" / "d")
    assert "project:  a/b/d" in where.stdout


def test_flat_project_beside_nested_tree(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("new", "hello/world", "origin").returncode == 0
    (work / "sub").mkdir()
    result = verp("new", "foo", cwd=work / "sub")
    assert result.returncode == 0, result.stderr
    where = verp("where", cwd=work / "sub" / "foo")
    assert "project:  foo" in where.stdout
    assert "branch:   foo" in where.stdout


def test_list_shows_tree(verp: Verp) -> None:
    for name in ["flat", "platform/docs", "platform/auth/a", "platform/auth/b"]:
        assert verp("new", name, "origin").returncode == 0
    lines = [l for l in verp("list").stdout.splitlines() if l.strip()]
    assert lines == [
        "  flat",
        "    origin (not pushed)",
        "  platform/",
        "    auth/",
        "      a",
        "        origin (not pushed)",
        "      b",
        "        origin (not pushed)",
        "    docs",
        "      origin (not pushed)",
    ]


def test_pi_repos(verp: Verp) -> None:
    import json

    assert json.loads(verp("_pi", "repos").stdout) == ["origin"]


def test_pull_in_worktree_fetches_once(verp: Verp) -> None:
    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("new", "hello", "origin").returncode == 0
    result = verp("pull", cwd=work / "hello" / "origin")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "pulling origin..."
    # Worktrees share the central repo's remote refs, so there's no second
    # fetch in the worktree.
    assert "fetching" not in result.stdout


def test_pull_skips_fetch_done_while_waiting(verp: Verp) -> None:
    import fcntl
    import subprocess
    import sys
    import time

    work: Path = verp.work  # type: ignore[attr-defined]
    assert verp("new", "hello", "origin").returncode == 0
    repo = work.parent / "data" / "repos" / "origin"
    # Hold the repo lock while a pull starts, as another verp would, and
    # record a fetch before letting it go.
    with open(repo / ".git" / "verp.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        env = {**os.environ, "VERP_DATA_DIR": str(work.parent / "data")}
        pull = subprocess.Popen(
            [sys.executable, "-c", "from verp.cli import main; main()", "pull"],
            cwd=work / "hello" / "origin",
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        time.sleep(1.5)
        (repo / ".git" / "verp-fetched").touch()
        fcntl.flock(lock, fcntl.LOCK_UN)
    out, errors = pull.communicate(timeout=30)
    assert pull.returncode == 0, errors
    assert "waiting for another verp command" in errors
    assert "fetched by another verp command just now" in out
