"""Team notes, and the context a lead gets when its session starts."""

import hashlib

from verp.db import all_teams, set_team_notes, team_tasks
from verp.tasks import _task_line
from verp.teams import _addresses, _session_lead, team_list, team_paths

# Notes are added in full whenever a lead's session starts, so they're
# capped to keep that context small.
NOTES_LIMIT = 6000


def notes_get(session_id: str) -> str:
    lead = _session_lead(session_id, "team_notes_get")
    team = next(t for t in all_teams() if t.id == lead.team_id)
    return team.notes or "Your team has no notes yet."


def notes_set(session_id: str, notes: str) -> str:
    lead = _session_lead(session_id, "team_notes_set")
    notes = notes.strip()
    if len(notes) > NOTES_LIMIT:
        raise ValueError(
            f"the notes are {len(notes)} characters, over the limit of"
            f" {NOTES_LIMIT}. Condense them to the current plan and key"
            " decisions, and leave history to messages and the issue tracker."
        )
    set_team_notes(lead.team_id, notes)
    return "Saved the team notes."


def lead_context(session_id: str) -> dict[str, str] | None:
    """The team's brief, notes, open tasks and members for the lead on
    `session_id`, with a digest so an unchanged context isn't added twice.
    None if the session isn't a lead."""
    try:
        lead = _session_lead(session_id, "lead_context")
    except ValueError:
        return None
    teams = all_teams()
    team = next(t for t in teams if t.id == lead.team_id)
    path = team_paths(teams)[team.id]
    addresses = _addresses()
    tasks = [t for t in team_tasks(team.id) if t.closed_at is None]

    sections = [
        f"Context for your team `{path}`, from verp's records. They're"
        " current, so trust them over older parts of this conversation.",
    ]
    if team.brief:
        sections.append("## Brief\n\n" + team.brief)
    sections += [
        "## Notes\n\n"
        + (
            team.notes
            or "No notes yet. Keep the plan and decisions here with team_notes_set."
        ),
        "## Open tasks\n\n"
        + ("\n".join(_task_line(t, addresses) for t in tasks) or "None."),
        "## Members\n\n" + team_list(session_id),
    ]
    text = "\n\n".join(sections)
    # Members' live state changes all the time, so it isn't part of the
    # digest.
    stable = "\n\n".join(sections[:-1])
    return {
        "text": text,
        "digest": hashlib.sha256(stable.encode()).hexdigest()[:16],
    }
