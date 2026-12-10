import os
from pathlib import Path

DATA_DIR = (
    Path(os.environ["VERP_DATA_DIR"])
    if "VERP_DATA_DIR" in os.environ
    else Path.home() / ".local" / "share" / "verp"
)
PI_DIR = DATA_DIR / "pi_dir"


def agent_socket_path(verp_pid: int) -> Path:
    """Socket the pi extension of a `verp pi` process listens on."""
    return Path(f"/tmp/verp-agent-{verp_pid}.sock")
