import os
from pathlib import Path

DATA_DIR = (
    Path(os.environ["VERP_DATA_DIR"])
    if "VERP_DATA_DIR" in os.environ
    else Path.home() / ".local" / "share" / "verp"
)
PI_DIR = DATA_DIR / "pi_dir"
