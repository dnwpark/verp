from typing import Protocol, runtime_checkable


@runtime_checkable
class TerminalFocuser(Protocol):
    def available(self) -> bool:
        """Return True if this focuser's dependencies are present."""
        ...

    def focus(self, tty: str) -> bool:
        """Focus the terminal window hosting tty. Returns True on success."""
        ...


@runtime_checkable
class TerminalSpawner(Protocol):
    def available(self) -> bool:
        """Return True if this spawner can open windows here."""
        ...

    def open(self, command: list[str], cwd: str | None = None) -> bool:
        """Open a terminal window running command, starting in `cwd` if
        given. Returns True on success."""
        ...
