"""`team_status` and `verp member status`: a member's live state, git state
and last message, without asking the member."""

import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from rich.text import Text

from verp.agent import format_age
from verp.db import (
    AgentInfo,
    MemberInfo,
    ProjectInfo,
    all_members,
    all_project_infos,
    outstanding_messages,
)
from verp.git import REPO_DIR, primary_branch, run
from verp.status import short_repo_status
from verp.teams import (
    _addresses,
    _find_reachable,
    _session_lead,
    find_member,
    pi_sessions_dir,
    resolve_stopped,
    running_agent,
)

_LAST_MESSAGE_LIMIT = 2000


def _project_for(cwd: Path) -> ProjectInfo | None:
    """The project that contains `cwd`."""
    containing = [
        p
        for p in all_project_infos()
        if cwd == Path(p.path) or cwd.is_relative_to(p.path)
    ]
    return max(containing, key=lambda p: len(p.path), default=None)


def _session_file(session_id: str) -> Path | None:
    matches = sorted(pi_sessions_dir().glob(f"*/*_{session_id}.jsonl"))
    return matches[0] if matches else None


def _last_assistant(path: Path) -> tuple[str | None, int | None]:
    """The text of the session's last assistant message that has any, and
    the context size in tokens as of its last assistant message."""
    text: str | None = None
    tokens: int | None = None
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return None, None
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message = (
            entry.get("message") if entry.get("type") == "message" else None
        )
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        if tokens is None:
            usage = message.get("usage") or {}
            if isinstance(usage.get("totalTokens"), int):
                tokens = usage["totalTokens"]
        parts = [
            block.get("text", "")
            for block in message.get("content") or []
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        joined = "\n".join(p for p in parts if p).strip()
        if joined:
            text = joined
            break
    return text, tokens


def _pull_request(worktree: Path, branch: str) -> str | None:
    """The branch's PR, if `gh` is available and finds one."""
    if shutil.which("gh") is None:
        return None
    try:
        result = subprocess.run(
            [
                "gh",
                "pr",
                "list",
                "--head",
                branch,
                "--state",
                "all",
                "--limit",
                "1",
                "--json",
                "number,title,state,isDraft,url",
            ],
            cwd=worktree,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        prs = json.loads(result.stdout)
    except ValueError:
        return None
    if not prs:
        return None
    pr = prs[0]
    state = str(pr["state"]).lower()
    if pr.get("isDraft") and state == "open":
        state = "draft"
    return f"PR #{pr['number']} ({state}) {pr['title']} {pr['url']}"


def _repo_lines(project: ProjectInfo) -> list[str]:
    lines = []
    for repo in project.repos:
        worktree = Path(project.path) / repo
        status = Text.from_markup(
            short_repo_status(repo, Path(project.path), project.branch)
        ).plain
        lines.append(f"  {repo} {status}")
        primary = primary_branch(REPO_DIR / repo)
        if worktree.is_dir() and primary:
            # Committed changes since the branch left the primary branch.
            stat = run(
                ["git", "diff", "--shortstat", f"origin/{primary}...HEAD"],
                cwd=worktree,
                check=False,
            ).stdout.strip()
            if stat:
                lines.append(f"    vs {primary}: {stat}")
        if worktree.is_dir():
            pr = _pull_request(worktree, project.branch)
            if pr:
                lines.append(f"    {pr}")
    return lines


def _tokens(count: int) -> str:
    """A token count as pi's footer writes it, eg. `85k` or `1M`."""
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}".removesuffix(".0") + "M"
    return f"{count // 1000}k"


def _context_text(
    agent: AgentInfo | None, file_tokens: int | None
) -> str | None:
    """Context usage as the running pi reports it, or else the token count
    from the session file."""
    if agent is not None and agent.context_window:
        window = _tokens(agent.context_window)
        if agent.context_tokens is None:
            return f"unknown until the next response (window {window} tokens)"
        percent = 100 * agent.context_tokens / agent.context_window
        shown = f"{percent:.1f}" if percent < 10 else f"{percent:.0f}"
        return f"{shown}% of {window} tokens ({_tokens(agent.context_tokens)} used)"
    if file_tokens is not None:
        return f"about {_tokens(file_tokens)} tokens, from the session file"
    return None


def status_text(member: MemberInfo, lead_id: int | None = None) -> str:
    """A member's status. With `lead_id`, also whether the member is
    working on that lead's message."""
    resolve_stopped()
    addresses = _addresses()
    lines = [addresses[member.id]]

    agent = running_agent(member)
    if member.archived_at is not None:
        state = "archived (detached from the team)"
    elif agent is None:
        state = "stopped"
    else:
        state = f"{agent.status} ({agent.tool})" if agent.tool else agent.status
        if agent.run_source == "lead":
            state += f", on a message from {agent.run_peer}"
        elif agent.run_source == "reply":
            state += f", on replies from {agent.run_peer}"
        state += f", last active {format_age(agent.updated_at)}"
    lines.append(f"state: {state}")

    if lead_id is not None:
        for message in outstanding_messages():
            if (
                message.from_member_id == lead_id
                and message.to_member_id == member.id
            ):
                first = message.body.strip().split("\n")[0][:80]
                sent = datetime.fromtimestamp(message.created_at / 1000)
                lines.append(
                    f'your {message.kind} #{message.id} "{first}" is waiting for a'
                    f" reply (sent {sent:%Y-%m-%d %H:%M})"
                )

    project = _project_for(Path(member.cwd))
    if project is None:
        lines.append(f"directory: {member.cwd} (not a verp project)")
    else:
        lines.append(f"project: {project.name} on branch {project.branch}")
        lines += _repo_lines(project) or ["  no repos"]

    session = _session_file(member.session_id)
    text, tokens = (None, None) if session is None else _last_assistant(session)
    context = _context_text(agent, tokens)
    if context:
        lines.append(f"context: {context}")
    if text is None:
        lines.append("last message: none")
    else:
        if len(text) > _LAST_MESSAGE_LIMIT:
            text = text[:_LAST_MESSAGE_LIMIT] + "\n[cut]"
        lines.append("last message:")
        lines += [f"    {line}" for line in text.splitlines()]
    return "\n".join(lines)


def team_status(session_id: str, member: str) -> str:
    """The `team_status` tool's output for the lead on `session_id`.
    Raises ValueError if the lead can't see `member`."""
    lead = _session_lead(session_id, "team_status")
    target = _find_reachable(lead, member, all_members(include_archived=True))
    return status_text(target, lead_id=lead.id)


def member_status(address: str) -> str:
    """`verp member status`. Raises ValueError if there's no such member."""
    found = find_member(address)
    if found is None:
        raise ValueError(f"no member '{address}'")
    return status_text(found[1])


def cmd_member_status(address: str) -> int:
    from verp.commands import err

    try:
        print(member_status(address))
    except ValueError as e:
        err(str(e))
        return 1
    return 0


_PEEK_TOOLS = "read,grep,find,ls"
_PEEK_TIMEOUT = 15 * 60

_PEEK_PREAMBLE = """\
You are a read-only copy of {member}'s conversation, made so that its lead \
{lead} can ask it a question. The real {member} keeps working and never sees \
this exchange. You can read files in its workspace, but you can't change \
anything, run commands or message anyone, so don't offer to. Answer from what \
you know and what you can read. If the answer means {member} should change \
course, say so plainly, and {lead} will tell it.

{member}'s current status, as verp sees it:

{status}

{lead}'s question:

{question}"""


def team_peek(session_id: str, member: str, question: str) -> str:
    """Answer `question` from a read-only fork of `member`'s session, for
    the `team_peek` tool. Raises ValueError if it can't."""
    import signal
    import tempfile

    lead = _session_lead(session_id, "team_peek")
    target = _find_reachable(lead, member, all_members(include_archived=True))
    addresses = _addresses()
    address = addresses[target.id]
    if not question.strip():
        raise ValueError("the question is empty")
    session = _session_file(target.session_id)
    if session is None:
        raise ValueError(f"{address} has no saved conversation yet")
    if not Path(target.cwd).is_dir():
        raise ValueError(
            f"{address} works in {target.cwd}, which no longer exists"
        )

    prompt = _PEEK_PREAMBLE.format(
        member=address,
        lead=addresses[lead.id],
        status=status_text(target, lead_id=lead.id),
        question=question.strip(),
    )
    with tempfile.TemporaryDirectory(prefix="verp-peek-") as session_dir:
        fork = subprocess.Popen(
            [
                "pi",
                "--print",
                "--fork",
                str(session),
                "--session-dir",
                session_dir,
                "--tools",
                _PEEK_TOOLS,
                "--no-extensions",
                "--no-skills",
                "--no-prompt-templates",
                prompt,
            ],
            cwd=target.cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )

        # The lead's Esc kills this process; take the fork down with it.
        def stop(signum: int, frame: object) -> None:
            fork.kill()
            raise SystemExit(1)

        previous = signal.signal(signal.SIGTERM, stop)
        try:
            out, errors = fork.communicate(timeout=_PEEK_TIMEOUT)
        except subprocess.TimeoutExpired:
            fork.kill()
            fork.communicate()
            raise ValueError(f"the peek at {address} took too long")
        finally:
            signal.signal(signal.SIGTERM, previous)
    if fork.returncode != 0:
        detail = errors.strip().splitlines()[-1:] or ["no output"]
        raise ValueError(f"the peek at {address} failed: {detail[0]}")
    return out.strip() or f"{address}'s copy gave no answer."
