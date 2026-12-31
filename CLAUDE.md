# verp — agent notes

## Development checkout

The installed `verp` is an editable install (`uv tool install -e .`) from the main checkout, and it is live: every running `verp pi` session calls it for its hooks, and every call runs the startup migrations (`init_db`, `init_pi_dir`) against the real `DATA_DIR`. Whatever is in that checkout's working tree, including half-finished edits and unmerged branches, is deployed the moment any hook fires. A broken `verp.ts` gets copied to `DATA_DIR/pi-extension.ts` and the version is recorded, so pi then fails to load the extension until it is redeployed by hand.

So:
- Keep the main checkout on `main`, and only update it by pulling merged work.
- Do all branch work in a separate git worktree (eg. `git worktree add ../verp-dev <branch>`), with its own environment (`uv sync`).
- Never run `uv tool install` from a development worktree or a feature branch.
- For end-to-end runs, put the worktree's `.venv/bin` first on `PATH` so `verp` (and the pi extension's calls to it) use the development code, and always set `VERP_DATA_DIR` to a temporary directory.

## After any code change

```bash
uv run black src/ && uv run mypy src/ && uv run pytest
```

When adding a new source file, update the file list in `CLAUDE.md`.

When adding a new agent status value, update the status table in `CLAUDE.md`.

When adding or removing anything stored in `DATA_DIR`, update the Data section in `CLAUDE.md`.

`README.md` is for users. Keep it to what verp does and how to use it, in plain short sentences. Implementation details, edge cases and internals belong in `CLAUDE.md`.

## Project structure

- `src/verp/_prompts/` — system prompt sections for team agents (`team_member.md`, `team_lead.md`)
- `src/verp/_pi/` — bundled pi extension (`verp.ts`) and managed skills (`skills/`)
- `src/verp/_versions/` — versioned files deployed by historical schema migrations
- `src/verp/agent.py` — shared agent display utilities (`format_age`, `directory_parts`)
- `src/verp/agent_launch.py` — launch helpers for `verp pi` (`agent_env`, `get_project_system_prompt`)
- `src/verp/cli.py` — entry point: `main()`, argparse setup, and dispatch
- `src/verp/pi_dir.py` — managed `pi-extension.ts` versioning and deployment
- `src/verp/pi_hooks.py` — pi lifecycle hook handlers (`cmd_internal_hook_pi_*`)
- `src/verp/commands.py` — business logic command implementations (`cmd_*`)
- `src/verp/db.py` — SQLite layer and schema migrations
- `src/verp/focus/` — terminal window focus module
  - `__init__.py` — public API: `focus_by_tty(tty)`, `open_terminal(command, terminal)`, `pid_to_tty(pid)`
  - `_base.py` — `TerminalFocuser` and `TerminalSpawner` protocols
  - `_proc.py` — shared constants (`TERMINAL_EMULATORS`), `pid_to_tty`, and focuser dispatch
  - `_focusers/_ghostty.py` — Ghostty (1.4+) AppleScript focuser, matching terminals by TTY
  - `_focusers/_iterm2.py` — iTerm2 AppleScript focuser
  - `_focusers/_kitty.py` — kitty remote control focuser
  - `_focusers/_linux_x11.py` — Linux X11 focuser via ewmh/xdotool
  - `_focusers/_macos.py` — macOS focuser via pyobjc/osascript
  - `_focusers/_tmux.py` — tmux pane focuser (selects the pane's window, then the pane)
  - `_focusers/_wezterm.py` — WezTerm CLI focuser
  - `_spawners/_ghostty.py` — opens a Ghostty (1.4+) window running a command, through AppleScript's `new window with configuration` (`initial working directory` sets where it starts)
- `src/verp/git.py` — git subprocess wrappers
- `src/verp/member_status.py` — `team_status` and `verp member status` (a member's live state, git state, PR and last message), and `team_peek`
- `src/verp/monitor.py` — interactive agent monitor TUI (prompt_toolkit)
- `src/verp/paths.py` — all path constants (`DATA_DIR`, `PI_DIR`) and `agent_socket_path`
- `src/verp/project.py` — per-project migration logic
- `src/verp/runner.py` — running members in tmux (`start_in_tmux`), `team_resume`, `team_stop`, `team_spawn`, `team_create_subteam`, `team_retire`, `team_compact`, `team_handoff`, and focusing agents that may be in tmux (`focus_agent`)
- `src/verp/settings.py` — user settings (`SETTINGS`) and `verp config`
- `src/verp/status.py` — rich-formatted git status display
- `src/verp/pi_terminal.py` — subprocess launcher and `cmd_pi`
- `src/verp/teams.py` — `verp team` commands (`cmd_team_*`) and team path helpers
- `src/verp/tasks.py` — team tasks: `task_add`, `task_list`, `task_close`, `task_assign`, `task_get`
- `src/verp/team_context.py` — team notes, and the context a lead gets when its session starts
- `src/verp/time.py` — time utilities (`now_ms()`)

## Data

All persistent state lives in `DATA_DIR` (`~/.local/share/verp/`):
- `verp.db` — SQLite database (schema version defined by `SCHEMA_VERSION` in `db.py`), in WAL mode; `verp.db-wal` and `verp.db-shm` are its write-ahead log and shared-memory index
- `repos/` — central repo store (`REPO_DIR` in `git.py`); not bare — bare clones do not set up `refs/remotes/origin/HEAD`, which `primary_branch()` relies on. Treated as mirrors: `verp pull` fetches then force-checks-out `origin/<primary>` and runs `git clean -fd`, discarding any local state. Each repo's `.git/verp.lock` serializes verp's own changes to it across processes (`repo_lock` in `git.py`). `.git/verp-fetched` is touched after each successful fetch (`mark_fetched`); a `verp pull` that waited for the lock skips its own fetch if another verp fetched after it started waiting (`fetched_since`). Worktrees share remote-tracking refs with the central repo, so `verp pull` never fetches in worktrees
- `pi-extension.ts` — pi extension deployed from `src/verp/_pi/verp.ts`; loaded by `verp pi` via `--extension`
- `kitty/verp.conf` — kitty remote control config, included from `kitty.conf` when running in kitty
- `monitor.pid` — singleton lock file for the agent monitor (JSON `MonitorLock`)
- `pi_dir/` — isolated directory passed to `verp pi` via `resources_discover`; contains `skills/` with managed skills (`PI_DIR` in `paths.py`)

DB schema migrations run automatically on startup via `init_db()`. Each migration version has a corresponding entry in `_MIGRATIONS` in `db.py`. When adding a new migration, increment `SCHEMA_VERSION` and add an entry to `_MIGRATIONS`.

`pi-extension.ts` and `pi_dir/` are versioned together via `PI_DIR_VERSION` in `pi_dir.py` and tracked in the `config` table. When updating `src/verp/_pi/verp.ts` or any content in `src/verp/_pi/skills/`, increment `PI_DIR_VERSION` and add an entry to `_MIGRATIONS` in `pi_dir.py`.

## Command details

- `verp add` checks out the remote branch if one exists for the project's branch.
- `verp push -f` uses `--force-with-lease`.
- `verp ff` lists each worktree's outcome.
- Only one monitor runs at a time (`monitor.pid`). Launching a second `verp agent monitor` focuses the existing one.
- Focusing a kitty window needs `allow_remote_control yes`. verp writes `kitty/verp.conf` and includes it from `kitty.conf` the first time it runs inside kitty.

## Project names

Names can be nested with `/` (eg. `platform/auth`); the branch is `<prefix><name>`. Logic lives in `commands.py` (`project_name_error`, `project_root`, `project_folders`, `resolve_new_project`).

- **Root:** the directory `verp new` was run from. Derived, not stored: the project path minus its name segments (`project_root`).
- **Folders:** the directories between the root and the project (`project_folders`). `hello/world` rooted at `my_dir` has the folder `my_dir/hello`. Flat projects have none.
- **Inference:** if the cwd is a folder of an existing project, or inside one, the new name is relative to that project's root (`verp new friend` in `my_dir/hello` gives `hello/friend`). Otherwise it's relative to the cwd, so flat projects anywhere else behave as before.
- **No roots inside folders:** a new project's folders must not be another project's root (flat or nested), eg. `verp new hello/world` from `my_dir` fails if a project was created from `my_dir/hello`.
- **Other checks:** no empty, `.` / `..` or `_`-prefixed segments (`_` is reserved for verp); the branch must pass `git check-ref-format`; no project inside another project.
- Projects are looked up by path (`project_name_at`), never by directory basename.

## Teams

Teams of pi agents (design: `teams.md` in the verp-design notes). A team has one lead and any number of members; teams can have subteams.

- `teams` — name, parent team, and `root_dir` (the directory the team's project names are relative to). Top-level names are unique across roots.
- `members` — a persistent seat on a team: name, `role` (`lead` / `member`, one lead per team), `session_id` (its current pi session) and `cwd`. A member is running when an agent row has its `session_id`; "stopped" is never stored.
- `verp team new <name>` creates the team, its lead project `<name>/_` (reserved `_` segment, via `new_project`) and the lead member `lead` with a fresh session ID.
- Members are addressed as `<team path>/<member>`, eg. `platform/lead`.
- `verp member resume <team>/<name>` runs `verp pi --session-id <id>` in the member's cwd. `--session-id` opens that session or creates it if it was never started. It refuses a member whose agent's `verp_pid` is alive; rows left by a dead `verp pi` are removed.
- `verp team attach` adds a running agent as a member, and `verp member new --session` adds a saved session by finding `<sessions dir>/*/*_<id>.jsonl` and reading `cwd` from its header line. Both refuse sessions that are already members. Attach refuses ephemeral agents (`agents.ephemeral`, from `--no-session`). `verp team detach` archives the member (`members.archived_at`); leads can't be detached. Names and sessions are unique among active members only (partial indexes), so a detached session or name can join again. A member can't share a name with a subteam of its team, or the other way round (`_new_member_error`, `create_team`), since both would have the same address. `all_members()` returns active members unless `include_archived=True`, and `move_member_session` only moves active members. `A` in the monitor's Teams view shows archived members.
- `/team join <team>/<name>` in pi runs `verp _pi team_join <session_id> <address>` (`join_team`, shared with `a` in the monitor), with team paths for completion from `verp _pi team_paths`.
- The extension keeps the session's membership (`teamState`), fetched with `verp _pi team_state <session_id>` (JSON or `null`) at session start, every 30s, and whenever something connects to its socket `/tmp/verp-agent-<verp_pid>.sock` (`agent_socket_path`). verp writes `check` to that socket after attach, detach and `member new` (`nudge`). A line starting with `{` is a JSON request instead, answered with a JSON line on the same connection (`ask_agent` in `teams.py`, `handleRequest` in `verp.ts`).
- The extension adds membership-dependent rules to the system prompt on every run (`before_agent_start`). Team agents get the `prompt` field of `team_state` (`team_prompt`): members get everything they need to work there, including their own git rules, and leads get their role and are told to investigate and not build. Other sessions, or any session whose membership can't be fetched, get the default "no state-modifying git commands without permission" rule (`defaultPrompt` in `verp.ts`). `verp pi`'s launch-time `--append-system-prompt` only has the project line. The texts are `_prompts/team_member.md` and `_prompts/team_lead.md`, `string.Template`s filled with `team_path`, `name` and `cwd`.
- Team tools are registered in `verp.ts` with `defaultActive: false`. `team_state`'s `tools` field (`team_tools`) lists the ones for the session's role, and every refresh activates those and deactivates the other team tools (`applyTeamTools`, via `pi.setActiveTools` only when the set changes). So attach and detach take effect mid-session. Each tool runs a `verp _pi <tool> <session_id>` command that checks the role again.
- `team_list` (leads) runs `verp _pi team_list`: the lead's team members and its subteams' leads, active only, one line each with address, state, age and cwd. State comes from `running_agent`, so dead agents read as stopped.
- Joining or leaving a team is announced with a `verp-team-notice` custom message that doesn't start a run (`announceMembership` in `verp.ts`). The notice's `details.membership` records what was announced (`<role>:<team>/<name>` or `null`), and the extension compares it with `teamState` after every refresh. So a resumed session isn't told again, a session added while stopped is told when it next starts, and a member moved to a new session by `/new` is told in the new one.
- **Messages** (`messages` table): `team_send` (leads) runs `verp _pi team_send <session_id> <to> <body>` (`send_message`). It reaches the lead's own members and its direct subteams' leads (`_reachable`), refuses stopped receivers, and allows one outstanding send per lead and receiver. A send is outstanding until a `reply` row points at it with `in_reply_to` (unique). verp nudges the receiver after inserting.
- **Delivery:** verp holds messages until the receiver is idle. The extension calls `verp _pi inbox <session_id>` (`take_inbox`, which marks them delivered) when it's idle and not compacting: on nudges, `agent_settled`, `session_compact`, session start and the 30s poll. Everything waiting goes into one `verp-message` custom message (`followUp`, `triggerTurn`), rendered by `registerMessageRenderer`. Holding instead of queueing a pi follow-up keeps each send in its own run, since follow-ups queued while busy settle together with the current run.
- **Replies:** when a delivery includes a send, the extension remembers its ID and the last assistant text (`message_end`). On `agent_settled` it records the reply with `verp _pi reply <session_id> <message_id> <outcome> <body>` (`record_reply`): `completed`; `interrupted` if the run was aborted (Esc, and also Ctrl+C or SIGTERM mid-run, which abort before shutdown); or `error` if the last assistant message stopped with `stopReason: "error"` (its `errorMessage` is appended to the body). `session_shutdown` with a send still open records `stopped`. `resolve_stopped` gives a `stopped` reply to any outstanding send whose receiver has no live agent; it runs on `team_send`, `team_list`, `inbox`, `take_reply`, and in `cmd_pi`'s `finally` after the wrapper removes its agent rows, so a crashed pi resolves at once. Sends resolved that way are never delivered later. Replies carry `re`, the first line of the send they answer.
- **`team_ask`** (leads) sends with `verp _pi team_send --ask` (kind `ask`, which counts as outstanding like `send`) and then waits. It calls `verp _pi take_reply <session_id> <message_id>` (`take_ask_reply`, which runs `resolve_stopped` and marks the reply delivered) on every nudge to the agent socket, and every 10s as a fallback. The lead is busy while it waits, so `deliver` doesn't hand the reply over as a message as well. On Esc the tool stops waiting and the reply is delivered as a message once the lead is idle. `timeout_seconds` does the same after a while.
- **History:** `team_history` (leads) runs `verp _pi team_history <session_id> <member> <limit>` (`team_history`): the last messages between the lead and that member, including archived members (`_find_reachable` prefers active ones), with bodies cut at 4000 characters. `verp member history <team>/<name>` and `i` in the monitor's Teams view show every message to or from a member (`history_text`, formatted by `format_history`); the monitor pipes it to `$PAGER` (default `less`) through `run_in_terminal`.
- **Run source** (`agents.run_source`, `run_peer`): what started the current run. A delivery sets it for the run it starts, `lead` with the sender for a send or ask, or `reply` with the first sender (and ` +N` when combined); any other run is `user`. The extension fixes it at the first `agent_start` of a busy period and sends it with every `hook_agent_start` (`--source`, `--peer`). `hook_agent_settled` clears it. The monitor shows `*`, `↓` (always the agent's own lead) or `↑ <member>` (the member's name, or `<subteam>/_` for a subteam's lead, without ` +N`) (`source_label`) for team agents only. A lead whose tool is `team_ask` shows `waiting on <members>` instead of the tool (`status_text`), derived from its outstanding asks.
- **`team_status`** (leads) runs `verp _pi team_status <session_id> <member>`; `verp member status <team>/<name>` shows the same without the lead's outstanding messages (`member_status.py`). It shows the live state and run source; the lead's outstanding message to that member; the project that contains the member's cwd, with `short_repo_status` per repo (markup stripped), the committed diffstat against `origin/<primary>...HEAD`, and the branch's PR from `gh pr list --head <branch> --state all` when `gh` is installed; the context usage pi reports (`ctx.getContextUsage()`, as in pi's footer), which the extension passes with `hook_tool_call`, `hook_agent_settled` and `hook_compact_end` (`--context-tokens`, `--context-window`) into `agents.context_tokens` / `context_window`, falling back to the last assistant message's `usage.totalTokens` in the session file when pi hasn't reported it; and the last assistant text in the session file (`<sessions dir>/*/*_<id>.jsonl`), cut at 2000 characters.
- **`team_peek`** (leads) runs `verp _pi team_peek <session_id> <member> <question>` (`team_peek` in `member_status.py`). verp runs `pi --print --fork <member's session file> --session-dir <TemporaryDirectory> --tools read,grep,find,ls --no-extensions --no-skills --no-prompt-templates` in the member's cwd, with a preamble (read-only copy, can't act, the member never sees it) plus `status_text`, and returns stdout. It forks by file path because `--session-dir` also redirects session lookup. The fork keeps the member's model. On SIGTERM (the lead's Esc kills the verp process) it kills the fork. Plain `pi` with no extensions never gets an agent row.
- **Tasks** (`tasks` table, `tasks.py`): what the work is and who's doing it. A task is open until `closed_at` is set; trackers like Linear hold everything else. Leads have `task_add` (title, body that serves as the brief, optional `external_ref` / `external_url`), `task_list` (open, or all with `--all`), `task_close`, `task_link` (sets or replaces a task's `external_ref` / `external_url`) and `task_assign`, all for their own team. `task_assign` sends the body as a brief through `send_message` (so the one-outstanding-message rule and the stopped check apply) and only sets the assignee once the send succeeds; reassigning says the previous assignee wasn't told. Every team agent has `task_get`, its open assigned tasks in full. The tools run `verp _pi task_<name> [flags] -- <session_id> ...`.
- **Notes and lead context:** `teams.brief` (from `verp team new --brief`) and `teams.notes` (leads' `team_notes_get` / `team_notes_set`, which replaces the whole text and refuses more than `NOTES_LIMIT`, 6000 characters, since the notes are added in full to the lead context). When a lead's session starts (any reason but `reload`), the extension adds a `verp-lead-context` custom message from `verp _pi lead_context <session_id>` (`lead_context`): brief (left out when empty), notes, open tasks and `team_list`, without starting a run. Its `details.digest` covers everything but the members' live state, and the extension skips adding it when the last one in the session has the same digest. Unread replies need nothing here, since delivery at session start hands them over.
- **Tasks in the monitor:** member rows in the Teams view end with the member's open tasks (external ref, or `#<id>`). `T` toggles each team's open tasks as grey rows under its members (`TaskRow`, from `open_tasks()`); they aren't selectable. The columns after the status are padded so tasks line up even for stopped members.
- **tmux runner** (`runner.py`): members started by verp run on verp's own tmux server (`tmux -L verp`, `TMUX_SERVER`), apart from the user's sessions, in one tmux session per top-level team, `verp-<team>`, one window per member named by its address within the team. Each window runs `verp member resume <address>` with the absolute path of the running `verp` (or `python -c` when there's no script, as in tests) and passes `PATH` and `VERP_DATA_DIR` with `-e`, since windows get the tmux server's environment. Leads have `team_resume(member, message?)`, which waits up to 20s for the agent to register before sending the message (sending earlier would be resolved as `stopped`), and `team_stop(member)`, which sends SIGTERM to the member's pi process (the wrapper's child), so any run is interrupted and pi shuts down cleanly. `r` in the monitor's Teams view starts the selected member in tmux and shows the attach command (`attach_command`, `tmux -L verp attach -t <window>`). `verp team resume <team>` resumes the lead in the current terminal.
- **Focusing** (`focus_agent`, used by `Enter` in the monitor and `verp agent focus`): an agent in verp's tmux has a pane TTY that no terminal focuser knows. If the agent's TTY matches a pane in `tmux -L verp list-panes -a`, verp focuses a terminal attached to verp's tmux server with `focus_by_tty` and switches it to that window (`switch-client -c <tty> -t <window>`): one already on the agent's team session if one can be focused, otherwise the most recently active one on any team (`list-clients`, by `client_activity`), so focusing across teams doesn't open more windows. Only a client that could be focused is switched. A client can outlive its terminal window, so when none can be focused it opens a new window as if none were attached. Clients get a terminal hint from tmux's `client_termname` (`xterm-ghostty`, `xterm-kitty`), so focusers that need one, like Ghostty's, work. If none is attached, it opens a window of the caller's terminal app (`opener`: the monitor's or the CLI's `_terminal_info()`) running `env -u TMUX <tmux> -L verp attach -t <window>` through `open_terminal`, starting in the agent's directory, and only returns the attach command for the monitor or CLI to show when there's no spawner for that terminal. Either way, verp tells that terminal the agent's directory with OSC 7 written to the client's TTY (`_report_directory`), as shells do after `cd`, so new tabs and splits start there. For a new window this happens once its client attaches, from a background thread that waits up to 10s (`_report_directory_once_attached`). Terminals without OSC 7 support ignore it. Other agents go straight to `focus_by_tty`.
- **`team_spawn(name, repos, task | brief)`** (leads): the extension first asks the user with `ctx.ui.confirm` (name, project, repos, brief); on decline it asks for an optional reason and returns it to the lead. Then `verp _pi team_spawn` (`team_spawn` in `runner.py`) checks the name, the task and that the repos are cloned before creating anything, creates the project `<team path>/<name>` from the team's root (`resolve_new_project`, `new_project` with its output captured), adds the member with a fresh session ID, starts it in tmux, waits for it to register, and then runs `task_assign` or sends the brief.
- **`team_create_subteam(name, repos, brief)`** (leads): the same confirmation as `team_spawn` (`askUser` in `verp.ts`). `create_team` in `teams.py`, shared with `verp team new`, creates the team under the lead's team with the parent's root, its lead project `<team path>/<name>/_` and its lead `lead`, and stores the brief as the subteam's brief. The lead starts in the top-level team's tmux session and, once registered, gets the brief as a message from the parent lead, so its reply comes back up.
- **`team_retire(member)`** (leads) stops the member if it's running (waiting up to 10s for it to go), archives it, and lists its open tasks for the lead to reassign or close. Its project stays. Given a subteam's lead, it retires the whole subteam (`_retire_subteam`): every running member of it and of the teams below it is stopped, then `archive_teams` archives those teams and their members. `teams.archived_at` keeps the team's name taken, since its unique constraints are part of the table; `create_team` says so, and `verp team delete` (which finds archived teams too) frees it. `all_teams()` includes archived teams so paths always resolve; `find_team`, `verp team list` / `tree`, `team_paths` completion and the monitor (unless `A`) skip them.
- **`verp team delete <team>`** (`cmd_team_delete`) refuses while any member of the team or its subteams runs, asks once, then deletes the team, its subteams, their members, tasks and messages (`delete_team_records`, which also unassigns other teams' tasks from deleted members). It then offers each project named under the team's path with `delete_project_interactively` (the body of `verp delete`) and removes team folders left empty.
- **`team_compact(member, focus?)`** (leads) sends `{"compact": <focus>}` to the member's socket and waits up to 9 minutes for the answer. The member's extension answers `busy` unless it's idle and not compacting, otherwise calls `ctx.compact` with the focus as custom instructions and answers with `tokensBefore` / `tokensAfter`, or the error. `session_compact_failed` ends the `compacting` status, so a failed or cancelled compaction doesn't leave it stuck.
- **`team_handoff(member, brief?, message?)`** (leads): verp sends the member an ask with a fixed handoff prompt and polls `take_reply` for up to 10 minutes; anything but a `completed` summary stops the handoff. It then sends `{"handoff": <text>}` (summary, plus the brief or the member's open tasks) to the member's socket. The extension can only start a session from a command, so it keeps the text and runs `/verp-handoff` with `pi.sendUserMessage(..., {expandPromptTemplates: true})`; the command calls `ctx.newSession` with the old session as parent and adds the text as a `verp-handoff` message without starting a run. The new session's `session_start` moves the member (`move_member_session`); verp waits up to 30s for that, then sends `message` if given. The handoff message carries `details.membership`, so the join notice treats it as the announcement.
- **Settings** (`settings.py`): known settings are listed in `SETTINGS` with a default and description, and stored as text in the `config` table under `setting:<key>` (`get_setting_text` / `set_setting_text`). `verp config` lists them, `verp config <key>` prints one and `verp config <key> <value>` sets it, then nudges running team agents. `team.confirm_spawn` (default true) reaches the extension as `team_state`'s `confirm_spawn`; when false, `askUser` skips the confirmation for `team_spawn` and `team_create_subteam`.
- **Dialog status:** pi's `ui_prompt_start` / `ui_prompt_end` call `hook_ui_prompt` (`start`, or `end` / `end-idle` depending on `ctx.isIdle()`), so the agent shows `waiting_confirmation` while any extension dialog waits for the user.
- Extension calls pass message bodies as arguments after `--`, so bodies starting with `-` aren't parsed as options.
- `hook_session_start` runs on every session start and registers the agent as `waiting_prompt` if it has no row yet, so an idle member shows as running.
- When a process replaces its session (`/new`, `/resume`, fork), `hook_session_start` moves the member on the previous session ID to the new one (`move_member_session`). The extension reads the previous ID from `previousSessionFile` (`<timestamp>_<id>.jsonl`).

## Hook integration

`verp pi` launches pi with `--extension DATA_DIR/pi-extension.ts` and sets `VERP_PID` to the wrapper's PID. The extension calls `verp _pi hook_<event>` on pi lifecycle events (`session_start`, `session_shutdown`, `agent_start`, `agent_settled`, `tool_call`, `tool_result`, `session_before_compact`, `session_compact`), which updates the `agents` table. It also registers `/verp-add` and the `project_add_repo` tool, which run `verp add` in the session's cwd (repo completion from `verp _pi repos`), and `Ctrl+\` to jump to the agent monitor (`hook_jump`) and exposes `pi_dir/skills/` via `resources_discover`.

## Agent status values

- `working` — actively using a tool
- `waiting_prompt` — waiting for user input
- `compacting` — the agent is compacting its conversation
- `waiting_confirmation` — an extension dialog is waiting for the user, eg. `team_spawn`'s confirmation (pi's `ui_prompt_start` / `ui_prompt_end`)
- `paused` — manually set via the monitor (`p`) to de-emphasize idle agents

Agents can be **pinned** via the monitor (`P`, in either view) to sort them to the top, or in the Teams view to the top of their team, under the lead. Pinned agents are visually distinguished by bold text on their session ID, directory, and status. Pinning does not affect agent status or `updated_at`.

## Agent kind values

The `agent_type` column on the `agents` table identifies which AI agent is running:

- `pi` — pi coding agent

Agents are shown by the first 8 characters of their session ID (`short_id`). pi's own IDs are UUIDv7, whose first characters are a timestamp shared by sessions started around the same time, so `verp pi` passes `--session-id` with a random ID whose short form isn't taken by a live agent or member (`new_session_id`), unless the arguments already choose a session or don't start one. Sessions pi creates in-process (`/new`, `/fork`) keep pi's IDs. Commands that take an ID (`verp agent clear/focus`, `verp team attach`, `verp member new --session`) match its start and refuse a prefix that matches several.

Agents can be cleared via `verp agent clear <id>` or `Delete` in the monitor. Cleared agents re-appear if they send another status update; clearing is mainly useful for agents that did not properly terminate.
