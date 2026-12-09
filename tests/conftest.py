import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

Verp = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture()
def verp(tmp_path: Path) -> Verp:
    """Run the verp CLI against an isolated DATA_DIR with one cloned repo."""
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(
        "[user]\n\tname = test\n\temail = test@example.com\n"
        "[init]\n\tdefaultBranch = main\n"
    )
    env = {
        **os.environ,
        "VERP_DATA_DIR": str(tmp_path / "data"),
        "GIT_CONFIG_GLOBAL": str(gitconfig),
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    env.pop("VERP_PID", None)
    work = tmp_path / "work"
    work.mkdir()

    def git(*args: str, cwd: Path = tmp_path) -> None:
        subprocess.run(["git", *args], cwd=cwd, env=env, check=True)

    git("init", "-q", "src")
    git("commit", "-q", "--allow-empty", "-m", "init", cwd=tmp_path / "src")
    git("clone", "-q", "--bare", "src", "origin.git")

    def run(
        *args: str,
        cwd: Path = work,
        input: str | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-c", "from verp.cli import main; main()", *args],
            cwd=cwd,
            env={**env, **(extra_env or {})},
            input=input,
            capture_output=True,
            text=True,
        )

    assert run("repo", "clone", str(tmp_path / "origin.git")).returncode == 0
    run.work = work  # type: ignore[attr-defined]
    return run
