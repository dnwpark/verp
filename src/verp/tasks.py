"""Team tasks: what the work is and who's doing it. A task is open or
closed; trackers like Linear hold everything else."""

from verp.db import (
    MemberInfo,
    TaskInfo,
    add_task,
    all_members,
    assign_task,
    assigned_tasks,
    close_task,
    link_task,
    team_tasks,
)
from verp.teams import _addresses, _session_lead, send_message
from verp.time import now_ms


def _external(task: TaskInfo) -> str:
    return " ".join(p for p in (task.external_ref, task.external_url) if p)


def _task_line(task: TaskInfo, addresses: dict[int, str]) -> str:
    state = "closed" if task.closed_at is not None else "open"
    assignee = (
        "unassigned"
        if task.assignee_member_id is None
        else f"→ {addresses.get(task.assignee_member_id, 'unknown')}"
    )
    parts = [f"#{task.id}", state, task.title, assignee, _external(task)]
    return "  ".join(p for p in parts if p)


def _team_task(lead: MemberInfo, task_id: int) -> TaskInfo:
    """The lead's team's task `task_id`. Raises ValueError if there's none."""
    task = next((t for t in team_tasks(lead.team_id) if t.id == task_id), None)
    if task is None:
        raise ValueError(
            f"your team has no task #{task_id}. Use task_list to see them."
        )
    return task


def task_add(
    session_id: str,
    title: str,
    body: str,
    external_ref: str | None,
    external_url: str | None,
) -> int:
    lead = _session_lead(session_id, "task_add")
    if not title.strip():
        raise ValueError("the title is empty")
    if not body.strip():
        raise ValueError("the body is empty. It's the brief the assignee gets.")
    return add_task(
        team_id=lead.team_id,
        title=title.strip(),
        body=body.strip(),
        external_ref=external_ref or None,
        external_url=external_url or None,
        created_at=now_ms(),
    )


def task_list(session_id: str, include_closed: bool) -> str:
    lead = _session_lead(session_id, "task_list")
    tasks = [
        t
        for t in team_tasks(lead.team_id)
        if include_closed or t.closed_at is None
    ]
    if not tasks:
        return (
            "Your team has no tasks."
            if include_closed
            else "Your team has no open tasks."
        )
    addresses = _addresses()
    return "\n".join(_task_line(t, addresses) for t in tasks)


def task_close(session_id: str, task_id: int) -> str:
    lead = _session_lead(session_id, "task_close")
    task = _team_task(lead, task_id)
    if task.closed_at is not None:
        raise ValueError(f"task #{task_id} is already closed")
    close_task(task.id, now_ms())
    return f"Closed task #{task.id}, {task.title}."


def task_link(
    session_id: str, task_id: int, external_ref: str, external_url: str | None
) -> str:
    """Set or replace the issue the lead's task `task_id` is linked to."""
    lead = _session_lead(session_id, "task_link")
    task = _team_task(lead, task_id)
    if not external_ref.strip():
        raise ValueError("the external ref is empty")
    link_task(
        task.id, external_ref.strip(), (external_url or "").strip() or None
    )
    updated = _team_task(lead, task_id)
    return f"Linked task #{task.id}, {task.title}, to {_external(updated)}."


def task_assign(session_id: str, task_id: int, member: str) -> str:
    """Assign the lead's task `task_id` to `member` and send its body as a
    brief. Nothing changes if the brief can't be sent."""
    lead = _session_lead(session_id, "task_assign")
    task = _team_task(lead, task_id)
    if task.closed_at is not None:
        raise ValueError(f"task #{task_id} is closed")
    header = f"Your task #{task.id}: {task.title}"
    external = _external(task)
    if external:
        header += f" ({external})"
    brief = (
        f"{header}\n\n{task.body}\n\n"
        "You can read this task again at any time with task_get."
    )
    address, _ = send_message(session_id, member, brief)
    member_id = next(i for i, a in _addresses().items() if a == address)
    previous = task.assignee_member_id
    assign_task(task.id, member_id)
    result = f"Assigned task #{task.id} to {address} and sent it the brief."
    if previous is not None and previous != member_id:
        result += (
            f" It was assigned to {_addresses().get(previous, 'someone else')},"
            " who hasn't been told."
        )
    return result


def task_get(session_id: str) -> str:
    """The open tasks assigned to the agent on `session_id`, in full."""
    member = next(
        (m for m in all_members() if m.session_id == session_id), None
    )
    if member is None:
        raise ValueError("task_get is only available to team members")
    tasks = assigned_tasks(member.id)
    if not tasks:
        return "You have no assigned tasks."
    blocks = []
    for task in tasks:
        header = f"#{task.id} {task.title}"
        external = _external(task)
        if external:
            header += f" ({external})"
        blocks.append(f"{header}\n\n{task.body}")
    return "\n\n---\n\n".join(blocks)
