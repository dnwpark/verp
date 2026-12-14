"""User settings, set with `verp config` and kept in the database."""

from dataclasses import dataclass

from verp.db import get_setting_text, set_setting_text


@dataclass(frozen=True)
class Setting:
    default: bool
    description: str


SETTINGS: dict[str, Setting] = {
    "team.confirm_spawn": Setting(
        default=True,
        description="Ask before a lead spawns a member or creates a subteam",
    ),
}

_TRUE = {"true", "yes", "on", "1"}
_FALSE = {"false", "no", "off", "0"}


def get_setting(key: str) -> bool:
    setting = SETTINGS[key]
    raw = get_setting_text(key)
    return setting.default if raw is None else raw == "true"


def set_setting(key: str, raw: str) -> bool:
    """Set `key` from text. Raises ValueError for unknown keys or values."""
    if key not in SETTINGS:
        raise ValueError(f"unknown setting '{key}'")
    value = raw.strip().lower()
    if value not in _TRUE | _FALSE:
        raise ValueError(f"'{raw}' isn't true or false")
    set_setting_text(key, "true" if value in _TRUE else "false")
    return value in _TRUE


def cmd_config(key: str | None, value: str | None) -> int:
    from verp.commands import err

    if key is None:
        for name, setting in SETTINGS.items():
            current = str(get_setting(name)).lower()
            print(f"{name} = {current}  # {setting.description}")
        return 0
    if key not in SETTINGS:
        err(f"unknown setting '{key}'. `verp config` lists them.")
        return 1
    if value is None:
        print(str(get_setting(key)).lower())
        return 0
    try:
        print(f"{key} = {str(set_setting(key, value)).lower()}")
    except ValueError as e:
        err(str(e))
        return 1
    # Running team agents read settings with their team state, so have them
    # refetch it now.
    from verp.db import all_members
    from verp.teams import nudge

    for member in all_members():
        nudge(member.session_id)
    return 0
