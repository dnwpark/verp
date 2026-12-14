import shlex
import subprocess
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from verp.db import TerminalInfo

# Ghostty (1.4+) can open a window whose terminal runs a given command
# instead of the shell, through a surface configuration.
_SCRIPT = """
on run argv
    tell application "Ghostty"
        set cfg to new surface configuration
        set command of cfg to item 1 of argv
        new window with configuration cfg
        activate
    end tell
end run
"""


class GhosttySpawner:
    def __init__(self, terminal: "TerminalInfo | None" = None) -> None:
        self._active = (
            sys.platform == "darwin"
            and terminal is not None
            and terminal.app.lower() == "ghostty"
        )

    def available(self) -> bool:
        return self._active

    def open(self, command: list[str]) -> bool:
        try:
            result = subprocess.run(
                ["osascript", "-e", _SCRIPT, shlex.join(command)],
                capture_output=True,
                check=False,
            )
            return result.returncode == 0
        except OSError:
            return False
