import asyncio
import json
import os
import shlex
import subprocess
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from prompt_toolkit import Application
from prompt_toolkit.application import run_in_terminal
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.layout import (
    ConditionalContainer,
    HSplit,
    Layout,
    VSplit,
    Window,
)
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from prompt_toolkit.styles import Style

from verp.agent import AGENT_KIND_PREFIX, AgentKind, format_age, short_id
from verp.paths import DATA_DIR
from verp.db import (
    AgentInfo,
    AgentStatus,
    MemberInfo,
    MemberRole,
    MessageKind,
    RunSource,
    TaskInfo,
    TeamInfo,
    TerminalInfo,
    all_members,
    all_teams,
    get_all_agents,
    open_tasks,
    outstanding_messages,
    remove_agent,
    set_agent_status_by_session,
    toggle_agent_pin,
)
from verp.focus import focus_by_tty, pid_to_tty
from verp.runner import attach_command, focus_agent, start_in_tmux
from verp.teams import (
    LEAD_PROJECT_SEGMENT,
    history_text,
    join_team,
    team_paths,
)

_LOCK_FILE = DATA_DIR / "monitor.pid"


@dataclass
class MonitorLock:
    pid: int
    tty: str
    terminal: TerminalInfo | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str) -> "MonitorLock":
        d = json.loads(text)
        terminal_d = d.get("terminal")
        terminal = (
            TerminalInfo(
                app=terminal_d["app"], data=terminal_d.get("data") or {}
            )
            if terminal_d
            else None
        )
        return cls(pid=d["pid"], tty=d["tty"], terminal=terminal)


def _write_lock() -> None:
    from verp.db import _terminal_info

    tty = pid_to_tty(os.getpid())
    if tty:
        lock = MonitorLock(pid=os.getpid(), tty=tty, terminal=_terminal_info())
        _LOCK_FILE.write_text(lock.to_json())


def _clear_lock() -> None:
    _LOCK_FILE.unlink(missing_ok=True)


def focus_existing_monitor() -> bool:
    """Focus a running monitor if one exists. Returns True if focused."""
    if not _LOCK_FILE.exists():
        return False
    try:
        lock = MonitorLock.from_json(_LOCK_FILE.read_text())
        os.kill(lock.pid, 0)  # check liveness
        return focus_by_tty(lock.tty, terminal=lock.terminal)
    except Exception:
        return False


_STATUS_STYLE = {
    AgentStatus.WORKING: "fg:ansigreen",
    AgentStatus.COMPACTING: "fg:ansigreen",
    AgentStatus.WAITING_PROMPT: "fg:ansiyellow",
    AgentStatus.WAITING_CONFIRMATION: "fg:ansired",
    AgentStatus.PAUSED: "fg:grey",
}


def _format_directory(directory: str) -> list[tuple[str, str]]:
    from verp.agent import directory_parts

    parts = directory_parts(directory)
    result: list[tuple[str, str]] = []
    if parts.project_name:
        result.append(("fg:mediumpurple", parts.project_name))
    if parts.suffix:
        result.append(("fg:grey", parts.suffix))
    return result


_SOURCE_STYLE: dict[RunSource | None, str] = {
    RunSource.LEAD: "fg:ansiblue",
    RunSource.REPLY: "fg:ansimagenta",
}


def display_address(address: str) -> str:
    """`address` as the monitor shows it. Leads show as `<team>/_`, like
    their project, so they don't read as a member named `lead`."""
    team, _, name = address.rpartition("/")
    return (
        f"{team}/{LEAD_PROJECT_SEGMENT}" if team and name == "lead" else address
    )


def source_label(agent: AgentInfo | None, short: bool = False) -> str:
    """What started the agent's current run: `*` for you, `↓ <lead>` for a
    lead's message, `↑ <member>` for replies.

    `short` is for the Teams view, where the tree shows who's who. A lead's
    message can only come from the member's own lead, so it's just `↓`.
    Replies only come from the lead's members, shown by name, or from its
    subteams' leads, shown as `<subteam>/_`."""
    if agent is None or agent.run_source is None:
        return ""
    if agent.run_source == RunSource.USER:
        return "*"
    arrow = "↓" if agent.run_source == RunSource.LEAD else "↑"
    # A combined reply's peer is `<address> +N`.
    peer, _, more = (agent.run_peer or "").partition(" ")
    if short:
        if agent.run_source == RunSource.LEAD:
            return arrow
        parts = display_address(peer).split("/")
        name = "/".join(parts[-2:] if parts[-1] == "_" else parts[-1:])
        return f"{arrow} {name}".rstrip()
    return " ".join(p for p in (arrow, display_address(peer), more) if p)


def status_text(agent: AgentInfo, waiting_on: list[str]) -> str:
    """The agent's status and tool. A lead blocked in `team_ask` shows who
    it's waiting on instead of the tool."""
    if agent.tool == "team_ask" and waiting_on:
        names = ", ".join(display_address(a) for a in waiting_on)
        return f"{agent.status} · waiting on {names}"
    return f"{agent.status} ({agent.tool})" if agent.tool else agent.status


@dataclass
class TeamRow:
    team: TeamInfo
    depth: int


@dataclass
class MemberRow:
    member: MemberInfo
    agent: AgentInfo | None
    depth: int
    # The member's open tasks, as their external issue IDs or `#<id>`.
    tasks: str = ""


@dataclass
class TaskRow:
    task: TaskInfo
    assignee: str | None
    depth: int


def _task_label(task: TaskInfo) -> str:
    return task.external_ref or f"#{task.id}"


def team_tree_rows(
    teams: list[TeamInfo],
    members: list[MemberInfo],
    agents: list[AgentInfo],
    tasks: list[TaskInfo] | None = None,
    show_tasks: bool = False,
) -> list[TeamRow | MemberRow | TaskRow]:
    """Teams view rows: each team, then its members (lead first, archived
    last), then its open tasks if `show_tasks`, then its subteams."""
    by_session = {a.session_id: a for a in agents}
    tasks = tasks or []
    names = {m.id: m.name for m in members}
    rows: list[TeamRow | MemberRow | TaskRow] = []

    def add(team: TeamInfo, depth: int) -> None:
        rows.append(TeamRow(team, depth))
        for member in sorted(
            (m for m in members if m.team_id == team.id),
            key=lambda m: (
                m.archived_at is not None,
                m.role != MemberRole.LEAD,
                m.name,
            ),
        ):
            labels = ", ".join(
                _task_label(t)
                for t in tasks
                if t.assignee_member_id == member.id
                and member.archived_at is None
            )
            rows.append(
                MemberRow(
                    member, by_session.get(member.session_id), depth + 1, labels
                )
            )
        if show_tasks:
            for task in tasks:
                if task.team_id == team.id:
                    assignee = (
                        None
                        if task.assignee_member_id is None
                        else names.get(task.assignee_member_id, "someone")
                    )
                    rows.append(TaskRow(task, assignee, depth + 1))
        for child in sorted(
            (t for t in teams if t.parent_team_id == team.id),
            key=lambda t: t.name,
        ):
            add(child, depth + 1)

    for team in sorted(
        (t for t in teams if t.parent_team_id is None), key=lambda t: t.name
    ):
        add(team, 0)
    return rows


class AgentMonitor:
    def __init__(self) -> None:
        self._agents: list[AgentInfo] = []
        self._member_addresses: dict[str, str] = {}
        # Who each lead's outstanding asks went to, by the lead's session.
        self._waiting_on: dict[str, list[str]] = {}
        self._team_rows: list[TeamRow | MemberRow | TaskRow] = []
        self._view = "agents"
        self._show_archived = False
        self._show_tasks = False
        self._selected: int | None = None
        # The agent being attached via `a`, while its prompt is open.
        self._attaching: AgentInfo | None = None
        # Result of the last action, shown in the status bar for a few
        # seconds.
        self._message: str | None = None
        self._message_until = 0.0
        self._input = Buffer(
            multiline=False, accept_handler=self._accept_attach
        )
        self._app: Application[None] = self._build_app()

    def _selectable(self) -> list[AgentInfo] | list[MemberRow]:
        """Rows the selection moves over in the current view."""
        if self._view == "teams":
            return [r for r in self._team_rows if isinstance(r, MemberRow)]
        return self._agents

    def _sorted_agents(self, agents: list[AgentInfo]) -> list[AgentInfo]:
        return sorted(agents, key=lambda a: (not a.pinned, a.directory))

    def _render_table(self) -> StyleAndTextTuples:
        result: StyleAndTextTuples = []
        if not self._agents:
            result.append(("fg:grey", "  no agents\n"))
            return result

        # Pre-compute row data to measure column widths
        rows = []
        for agent in self._agents:
            status_str = status_text(
                agent, self._waiting_on.get(agent.session_id, [])
            )
            # Team agents are shown by their address instead of their
            # directory, which the address usually repeats.
            address = self._member_addresses.get(agent.session_id)
            dir_parts = (
                [("fg:ansicyan", address)]
                if address
                else _format_directory(agent.directory)
            )
            dir_text = "".join(t for _, t in dir_parts)
            rows.append((agent, dir_parts, dir_text, status_str))

        dir_w = max(len(r[2]) for r in rows)
        status_w = max(len(r[3]) for r in rows)

        def source(agent: AgentInfo) -> str:
            # Only team agents have a run source worth showing.
            if agent.session_id not in self._member_addresses:
                return ""
            return source_label(agent)

        source_w = max(len(source(a)) for a in self._agents)

        for i, (agent, dir_parts, dir_text, status_str) in enumerate(rows):
            sel = self._selected is not None and i == self._selected
            row = "reverse " if sel else ""
            handler = self._row_mouse_handler(i)

            prefix = AGENT_KIND_PREFIX.get(
                agent.agent_type, str(agent.agent_type)
            )
            sid_label = f"{prefix}-{short_id(agent.session_id)}"
            id_style = row + "bold" if agent.pinned else row
            result.append((id_style, f"  {sid_label}  ", handler))

            dir_bold = "bold " if agent.pinned else ""
            for style, text in dir_parts:
                result.append((row + dir_bold + style, text, handler))
            result.append((row, " " * (dir_w - len(dir_text) + 2), handler))

            result.append(
                (
                    row + dir_bold + _STATUS_STYLE.get(agent.status, ""),
                    status_str,
                    handler,
                )
            )
            result.append(
                (row, " " * (status_w - len(status_str) + 2), handler)
            )

            if source_w:
                label = source(agent)
                style = _SOURCE_STYLE.get(agent.run_source, "") if label else ""
                result.append((row + style, label, handler))
                result.append((row, " " * (source_w - len(label) + 2), handler))

            result.append(
                (row + "fg:grey", format_age(agent.updated_at), handler)
            )
            result.append(("", "\n"))

        return result

    def _render_teams(self) -> StyleAndTextTuples:
        result: StyleAndTextTuples = []
        if not self._team_rows:
            result.append(("fg:grey", "  no teams\n"))
            return result

        def directory(r: MemberRow) -> str:
            return r.agent.directory if r.agent else r.member.cwd

        def status(r: MemberRow) -> str:
            if r.member.archived_at is not None:
                return "archived"
            if r.agent is None:
                return "stopped"
            return status_text(
                r.agent, self._waiting_on.get(r.agent.session_id, [])
            )

        member_rows = [r for r in self._team_rows if isinstance(r, MemberRow)]
        name_w = max(
            (2 * r.depth + 2 + len(r.member.name) for r in member_rows),
            default=0,
        )
        dir_w = max(
            (
                sum(len(t) for _, t in _format_directory(directory(r)))
                for r in member_rows
            ),
            default=0,
        )
        status_w = max((len(status(r)) for r in member_rows), default=0)

        def source(r: MemberRow) -> str:
            return (
                ""
                if r.member.archived_at is not None
                else source_label(r.agent, short=True)
            )

        source_w = max((len(source(r)) for r in member_rows), default=0)

        def age_from(r: MemberRow) -> int | None:
            if r.member.archived_at is not None:
                return r.member.archived_at
            return None if r.agent is None else r.agent.updated_at

        def age(r: MemberRow) -> str:
            started = age_from(r)
            return "" if started is None else format_age(started)

        age_w = max((len(age(r)) for r in member_rows), default=0)

        index = 0
        for r in self._team_rows:
            if isinstance(r, TeamRow):
                indent = "  " * r.depth
                result.append(("bold", f"  {indent}{r.team.name}/"))
                if r.depth == 0:
                    result.append(("fg:grey", f"  {r.team.root_dir}"))
                result.append(("", "\n"))
                continue
            if isinstance(r, TaskRow):
                indent = "  " * r.depth
                assignee = (
                    f"→ {r.assignee}"
                    if r.assignee is not None
                    else "unassigned"
                )
                parts = [f"#{r.task.id} {r.task.title}", assignee]
                if r.task.external_ref:
                    parts.append(r.task.external_ref)
                result.append(("fg:grey", f"  {indent}  " + "  ".join(parts)))
                result.append(("", "\n"))
                continue

            sel = self._selected is not None and index == self._selected
            row = "reverse " if sel else ""
            handler = self._row_mouse_handler(index)
            index += 1
            archived = r.member.archived_at is not None
            stopped = r.agent is None or archived
            dim = "fg:grey " if stopped else ""

            mark = "★ " if r.member.role == MemberRole.LEAD else "  "
            name = f"{'  ' * r.depth}{mark}{r.member.name}"
            result.append((row + dim, f"  {name}", handler))
            result.append((row, " " * (name_w - len(name) + 2), handler))

            dir_parts = _format_directory(directory(r))
            for style, text in dir_parts:
                result.append(
                    (row + ("fg:grey" if stopped else style), text, handler)
                )
            dir_len = sum(len(t) for _, t in dir_parts)
            result.append((row, " " * (dir_w - dir_len + 2), handler))

            status_str = status(r)
            status_style = (
                "fg:grey"
                if stopped or r.agent is None
                else _STATUS_STYLE.get(r.agent.status, "")
            )
            # The rest of the row is columns padded to line up, with empty
            # trailing ones left off.
            label = source(r)
            source_style = (
                _SOURCE_STYLE.get(r.agent.run_source, "")
                if label and r.agent is not None
                else ""
            )
            cells = [(status_str, status_w, status_style)]
            if source_w:
                cells.append((label, source_w, source_style))
            cells.append((age(r), age_w, "fg:grey"))
            cells.append((r.tasks, 0, "fg:ansicyan"))
            while cells and not cells[-1][0]:
                cells.pop()
            for i, (text, width, style) in enumerate(cells):
                result.append((row + style, text, handler))
                if i < len(cells) - 1:
                    result.append((row, " " * (width - len(text) + 2), handler))
            result.append(("", "\n"))
        return result

    def _render(self) -> StyleAndTextTuples:
        if self._view == "teams":
            return self._render_teams()
        return self._render_table()

    def _row_mouse_handler(
        self, index: int
    ) -> "Callable[[MouseEvent], object]":
        def handler(event: MouseEvent) -> object:
            if event.event_type != MouseEventType.MOUSE_DOWN:
                return NotImplemented
            if 0 <= index < len(self._selectable()):
                self._selected = index
                return None
            return NotImplemented

        return handler

    def _render_status_bar(self) -> StyleAndTextTuples:
        if self._attaching is not None:
            return [("class:status-bar", "  Enter attach   Esc cancel")]
        if self._message is not None:
            return [("class:status-bar", f"  {self._message}")]
        if self._view == "teams":
            archived = "hide" if self._show_archived else "show"
            tasks = "hide" if self._show_tasks else "show"
            keys = f"  Tab agents   ↑↓ navigate   Enter focus   r resume   i history   T {tasks} tasks   A {archived} archived   q quit"
        else:
            keys = "  Tab teams   ↑↓ navigate   Enter focus   a attach   p pause/unpause   P pin/unpin   Del clear   q quit"
        return [("class:status-bar", keys)]

    def _build_app(self) -> "Application[None]":
        kb = KeyBindings()
        typing = Condition(lambda: self._attaching is not None)
        browsing = ~typing

        @kb.add("up", filter=browsing)
        def _up(event: KeyPressEvent) -> None:
            count = len(self._selectable())
            if not count:
                return
            if self._selected is None:
                self._selected = count - 1
            else:
                self._selected = max(0, self._selected - 1)

        @kb.add("down", filter=browsing)
        def _down(event: KeyPressEvent) -> None:
            count = len(self._selectable())
            if not count:
                return
            if self._selected is None:
                self._selected = 0
            else:
                self._selected = min(count - 1, self._selected + 1)

        @kb.add("tab", filter=browsing)
        def _switch_view(event: KeyPressEvent) -> None:
            self._view = "teams" if self._view == "agents" else "agents"
            self._selected = None

        @kb.add("escape", filter=browsing)
        def _deselect(event: KeyPressEvent) -> None:
            self._selected = None

        @kb.add("escape", filter=typing)
        def _cancel_attach(event: KeyPressEvent) -> None:
            self._close_attach()

        @kb.add("a", filter=browsing)
        def _attach(event: KeyPressEvent) -> None:
            self._open_attach()

        @kb.add("T", filter=browsing)
        def _tasks(event: KeyPressEvent) -> None:
            if self._view == "teams":
                self._show_tasks = not self._show_tasks

        @kb.add("A", filter=browsing)
        def _archived(event: KeyPressEvent) -> None:
            if self._view == "teams":
                self._show_archived = not self._show_archived
                self._selected = None

        @kb.add("r", filter=browsing)
        def _resume(event: KeyPressEvent) -> None:
            self._resume_selected()

        @kb.add("i", filter=browsing)
        def _history(event: KeyPressEvent) -> None:
            self._show_history()

        @kb.add("enter", filter=browsing)
        def _enter(event: KeyPressEvent) -> None:
            self._focus_selected()

        @kb.add("p", filter=browsing)
        def _pause(event: KeyPressEvent) -> None:
            self._toggle_paused()

        @kb.add("P", filter=browsing)
        def _pin(event: KeyPressEvent) -> None:
            if self._view == "agents":
                self._toggle_pin()

        @kb.add("delete", filter=browsing)
        def _delete(event: KeyPressEvent) -> None:
            if self._view == "agents":
                self._clear_selected()

        @kb.add("q", filter=browsing)
        @kb.add("c-c")
        def _quit(event: KeyPressEvent) -> None:
            event.app.exit()

        self._table_window = Window(
            content=FormattedTextControl(self._render, focusable=True)
        )
        self._input_window = Window(BufferControl(self._input), height=1)
        layout = Layout(
            HSplit(
                [
                    self._table_window,
                    ConditionalContainer(
                        VSplit(
                            [
                                Window(
                                    FormattedTextControl(
                                        "  attach as <team>/<name>: "
                                    ),
                                    dont_extend_width=True,
                                ),
                                self._input_window,
                            ],
                            height=1,
                        ),
                        filter=typing,
                    ),
                    Window(
                        content=FormattedTextControl(self._render_status_bar),
                        height=1,
                    ),
                ]
            ),
            focused_element=self._table_window,
        )

        return Application(
            layout=layout,
            key_bindings=kb,
            style=Style.from_dict({"status-bar": "reverse"}),
            full_screen=True,
            mouse_support=True,
        )

    def _open_attach(self) -> None:
        if self._view != "agents":
            return
        if self._selected is None or self._selected >= len(self._agents):
            return
        self._attaching = self._agents[self._selected]
        self._input.reset()
        self._app.layout.focus(self._input_window)

    def _close_attach(self) -> None:
        self._attaching = None
        self._input.reset()
        self._app.layout.focus(self._table_window)

    def _accept_attach(self, buffer: Buffer) -> bool:
        agent = self._attaching
        address = buffer.text.strip().strip("/")
        self._close_attach()
        if agent is None:
            return False
        problem = join_team(agent.session_id, address)
        self._show(problem or f"attached as {address}")
        return False

    def _show(self, message: str) -> None:
        self._message = message
        self._message_until = time.monotonic() + 5

    def _clear_selected(self) -> None:
        if self._selected is None or self._selected >= len(self._agents):
            return
        agent = self._agents[self._selected]
        remove_agent(agent.session_id)

    def _selected_agent(self) -> AgentInfo | None:
        """The selected agent, or the selected member's running agent."""
        if self._view == "agents":
            if self._selected is None or self._selected >= len(self._agents):
                return None
            return self._agents[self._selected]
        selectable = self._selectable()
        if self._selected is None or self._selected >= len(selectable):
            return None
        selected = selectable[self._selected]
        if not isinstance(selected, MemberRow):
            return None
        if selected.agent is None:
            self._show(f"{selected.member.name} isn't running")
        return selected.agent

    def _toggle_paused(self) -> None:
        agent = self._selected_agent()
        if agent is None:
            return
        new_status = (
            AgentStatus.WAITING_PROMPT
            if agent.status == AgentStatus.PAUSED
            else AgentStatus.PAUSED
        )
        set_agent_status_by_session(agent.session_id, new_status)

    def _toggle_pin(self) -> None:
        if self._selected is None or self._selected >= len(self._agents):
            return
        agent = self._agents[self._selected]
        toggle_agent_pin(agent.session_id)

    def _resume_selected(self) -> None:
        """Start the selected member in its team's tmux session."""
        if self._view != "teams":
            return
        selectable = self._selectable()
        if self._selected is None or self._selected >= len(selectable):
            return
        selected = selectable[self._selected]
        if not isinstance(selected, MemberRow):
            return
        if selected.member.archived_at is not None:
            self._show("archived members can't be resumed")
            return
        try:
            window = start_in_tmux(selected.member)
        except ValueError as e:
            self._show(str(e))
            return
        self._show(f"started {selected.member.name}: {attach_command(window)}")

    def _show_history(self) -> None:
        """Show the selected member's messages in $PAGER."""
        if self._view != "teams":
            return
        selectable = self._selectable()
        if self._selected is None or self._selected >= len(selectable):
            return
        selected = selectable[self._selected]
        if not isinstance(selected, MemberRow):
            return
        text = history_text(selected.member)
        pager = shlex.split(os.environ.get("PAGER") or "less")

        def page() -> None:
            try:
                subprocess.run(pager, input=text, text=True)
            except OSError as e:
                self._show(f"can't run {pager[0]}: {e}")

        run_in_terminal(page)

    def _focus_selected(self) -> None:
        selectable = self._selectable()
        if self._selected is None or self._selected >= len(selectable):
            return
        selected = selectable[self._selected]
        agent = selected.agent if isinstance(selected, MemberRow) else selected
        if agent is None:
            return
        from verp.db import _terminal_info

        problem = focus_agent(agent, opener=_terminal_info())
        if problem is not None:
            self._show(problem)

    async def _refresh_loop(self) -> None:
        while True:
            agents = self._sorted_agents(get_all_agents())
            teams = all_teams()
            members = all_members(include_archived=self._show_archived)
            paths = team_paths(teams)
            self._agents = agents
            self._member_addresses = {
                m.session_id: display_address(f"{paths[m.team_id]}/{m.name}")
                for m in members
                if m.archived_at is None
            }
            everyone = {m.id: m for m in all_members(include_archived=True)}
            waiting_on: dict[str, list[str]] = {}
            for message in outstanding_messages():
                sender = everyone.get(message.from_member_id)
                receiver = everyone.get(message.to_member_id)
                if (
                    message.kind != MessageKind.ASK
                    or not sender
                    or not receiver
                ):
                    continue
                waiting_on.setdefault(sender.session_id, []).append(
                    f"{paths[receiver.team_id]}/{receiver.name}"
                )
            self._waiting_on = waiting_on
            shown = [
                t for t in teams if self._show_archived or t.archived_at is None
            ]
            self._team_rows = team_tree_rows(
                shown, members, agents, open_tasks(), self._show_tasks
            )
            if (
                self._message is not None
                and time.monotonic() > self._message_until
            ):
                self._message = None
            if self._selected is not None:
                count = len(self._selectable())
                self._selected = min(self._selected, max(0, count - 1))
            self._app.invalidate()
            await asyncio.sleep(0.5)

    def run(self) -> None:
        if focus_existing_monitor():
            return
        _write_lock()
        try:

            async def main() -> None:
                task = asyncio.create_task(self._refresh_loop())
                try:
                    await self._app.run_async()
                finally:
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass

            asyncio.run(main())
        finally:
            _clear_lock()
