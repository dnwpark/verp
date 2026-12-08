import threading
import time
from pathlib import Path

import pytest

from verp.git import repo_lock


def test_repo_lock_serializes(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    events: list[str] = []
    held = threading.Event()

    def other() -> None:
        held.wait()
        with repo_lock(tmp_path):
            events.append("other")

    t = threading.Thread(target=other)
    t.start()
    with repo_lock(tmp_path):
        held.set()
        time.sleep(0.2)
        events.append("first")
    t.join(timeout=5)

    assert events == ["first", "other"]


def test_repo_lock_reports_waiting(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".git").mkdir()
    held = threading.Event()
    release = threading.Event()

    def holder() -> None:
        with repo_lock(tmp_path):
            held.set()
            release.wait()

    t = threading.Thread(target=holder)
    t.start()
    held.wait()
    threading.Timer(0.2, release.set).start()
    with repo_lock(tmp_path):
        pass
    t.join(timeout=5)

    assert "waiting for another verp command" in capsys.readouterr().err


def test_repo_lock_missing_repo(tmp_path: Path) -> None:
    with repo_lock(tmp_path / "missing"):
        pass
