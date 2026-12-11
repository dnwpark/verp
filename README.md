# verp

A CLI tool for managing multi-repository projects using Git worktrees, with built-in tracking of pi agent activity.

## Purpose

`verp` solves the problem of working across multiple related repositories at once. It groups repos into **projects**, where each project checks out a shared branch across all repos as Git worktrees. When using pi through `verp pi`, a bundled pi extension reports lifecycle events back to `verp` to track what agents are doing in real time.

**Core concepts:**
- **Repo** — a Git repository cloned into `DATA_DIR/repos/`
- **Project** — a named directory containing worktrees for one or more repos, all on a shared branch
- **Agent** — a running pi session, tracked via the verp pi extension

---

## Installation

Requires Python 3.11+ and [uv](https://github.com/astral-sh/uv).

```bash
git clone <this-repo>
cd verp
uv tool install -e .
```

This installs the `verp` binary globally via uv.

---

## Usage

### Repos

Repos are stored centrally at `~/.local/share/verp/repos/`. All projects share from this pool.

```bash
verp repo clone <git-url>   # Clone a repo into the central store
verp repo list              # List all available repos
verp repo unclone <repo>    # Delete a local repo clone (fails if used by any project)
```

### Projects

Projects are directories, typically created in your working directory. Each project checks out a worktree for each of its repos, all on a branch named after the project. Branch names are optionally prefixed with a configured value (e.g. `yourname/`), set via:

```bash
git config --global verp.prefix "yourname/"
```

```bash
verp new <name> [repos...]  # Create a new project (optionally add repos immediately)
verp list                   # List all projects
```

Project names can be nested with `/`. Running `verp new platform/auth` creates `platform/auth/` on the branch `platform/auth`. Projects can't be created inside other projects. Name parts starting with `_` are reserved for verp.

Nested names stay consistent with each other. If `my_dir` has the project `hello/world`, running `verp new friend` in `my_dir/hello` creates `hello/friend`. If you created a project from `my_dir/hello`, running `verp new hello/world` from `my_dir` fails.

**Inside a project directory:**

```bash
verp where                  # Show current project, branch, repo, and relative path
verp status                 # Git status across all worktrees in the project
verp add <repo>...          # Add repos to the project; if a remote branch exists, check it out
verp remove <repo>          # Remove a repo from the project, deleting its worktree and branch
verp delete                 # Delete the project and all its worktrees
```

**Inside a project directory or worktree:**

```bash
verp pull                   # Pull all repos and fetch latest worktrees
verp ff                     # Fast-forward worktrees onto the primary branch; lists each worktree's outcome
```

**Inside a worktree (subdirectory of a project):**

```bash
verp rebase [-i]            # Rebase this worktree's branch onto the primary branch
verp push [-f]              # Push the branch to origin, creating the remote branch if needed (uses --force-with-lease with -f)
```

### Agents

Agent tracking works by running pi through `verp pi`, which loads a verp extension into pi that reports session events back to verp's internal database.

```bash
verp pi [args...]           # Launch pi with the verp extension enabled
```

Inside a `verp pi` session, `/verp-add <repo>...` adds repos to the current project, like `verp add`. Agents can do the same with the `project_add_repo` tool.

Once agents are running, you can monitor them:

```bash
verp agent list             # Snapshot list of all active agents
verp agent monitor          # Interactive agent monitor
verp agent clear <id>       # Remove a stale agent entry
verp agent focus <id>       # Focus the terminal window running an agent
```

An `<id>` can be the start of the session ID, such as the 8 characters the monitor shows.

`verp agent clear` is mainly useful for agents that did not properly terminate. Cleared agents re-appear if they send another status update.

#### Agent Monitor

![Agent monitor screenshot](images/agent-monitor.png)

An interactive full-screen TUI with two views. `Tab` switches between them.

In the Agents view, each row shows:
- **Session ID** — agent kind prefix plus the first 8 characters of the pi session ID
- **Directory** — the project or worktree the agent is working in; project names are highlighted in purple
- **Status** — color-coded current state, with active tool name when applicable
- **Age** — time since last status update

Agents that are team members also show their team and name, eg. `platform/lead`.

The Teams view shows each team with its members and subteams. Leads are marked with ★ and stopped members are greyed out. Detached members are archived and hidden by default.

**Keybindings:**
| Key | Action |
|---|---|
| `Tab` | Switch between the Agents and Teams views |
| `↑` / `↓` | Navigate rows |
| `Enter` | Focus the selected agent's terminal window |
| `Esc` | Deselect |
| `a` | Attach the selected agent to a team, typed as `<team>/<name>` (Agents view) |
| `p` | Toggle pause/unpause on selected agent (Agents view) |
| `P` | Toggle pin/unpin on selected agent (Agents view) |
| `Delete` | Clear selected agent entry, see `verp agent clear` (Agents view) |
| `A` | Show or hide archived members (Teams view) |
| `q` / `Ctrl+C` | Quit |

Pinned agents sort to the top of the list. Their session ID, directory, and status are displayed in **bold** to distinguish them from unpinned agents.

**Status colors:**
| Status | Color | Meaning |
|---|---|---|
| `working` | green | Agent is actively using a tool |
| `waiting_prompt` | yellow | Agent is waiting for user input |
| `compacting` | green | Agent is compacting its conversation |
| `paused` | grey | Manually set as paused |

Note: Only one instance runs at a time — launching a second `verp agent monitor` focuses the existing one instead of opening a new window.

**Jump to monitor from a pi session:**
Press `Ctrl+\` in any `verp pi` session to focus a running monitor window. From the monitor, press `Enter` on a selected agent to jump back.

**Terminal support for window focusing:**
| Terminal | Support |
|---|---|
| Apple Terminal | ✓ |
| iTerm2 | ✓ |
| kitty | ✓\* |
| Ghostty | ✓ (1.4+) |

\* kitty requires `allow_remote_control yes` in kitty.conf for per-window focus. verp adds this automatically the first time it runs inside kitty.

### Teams

Teams group pi agents under a lead. This is a work in progress.

```bash
verp team new <name> [repos...]   # Create a team with a lead project <name>/_
verp team list                    # List teams
verp team tree                    # Show teams and their members
verp team attach <team> <agent> --name <name>         # Add a running agent to a team
verp member new <team> --session <id> --name <name>   # Add a saved pi session to a team
verp team detach <team>/<name>                        # Take a member out of its team
verp member resume <team>/<name>  # Start a member's pi session in this terminal
```

Inside a `verp pi` session, `/team join <team>/<name>` attaches the session itself. Team members get their role's rules in the system prompt. Leads also get a `team_list` tool that shows their members and what each is doing. Sessions started with `--no-session` can't join a team because they can't be resumed.

A team's projects live in a folder named after the team. The lead works in `<name>/_` and other members get their own projects beside it.

---

## Architecture Notes

> This section is for developers and agents continuing work on this project.

### Data storage

All persistent state lives in `DATA_DIR` (`~/.local/share/verp/`):
- `verp.db` — SQLite database with `projects`, `agents`, `teams`, `members`, and `config` tables, in WAL mode (with `verp.db-wal` and `verp.db-shm` alongside it)
- `repos/` — Git clones used as worktree sources; not bare — bare clones do not set up `refs/remotes/origin/HEAD`, which is needed to identify the primary branch. Treated as mirrors: `verp pull` resets them to `origin/<primary>`, discarding any local changes
- `pi-extension.ts` — pi extension deployed from `src/verp/_pi/verp.ts`; loaded by `verp pi` via `--extension`
- `kitty/verp.conf` — kitty remote control config, included from `kitty.conf` when running in kitty
- `monitor.pid` — singleton lock file for the agent monitor (JSON)
- `pi_dir/` — managed pi resources (`PI_DIR` in `paths.py`); contains `skills/` with bundled verp skills

### Hook integration

`verp pi` launches pi with `--extension DATA_DIR/pi-extension.ts` and sets `VERP_PID` to its own PID. The extension calls `verp _pi hook_<event>` on pi lifecycle events (`session_start`, `session_shutdown`, `agent_start`, `agent_settled`, `tool_call`, `tool_result`, `session_before_compact`, `session_compact`). These internal commands update the `agents` table in SQLite. The extension also registers `Ctrl+\` to jump to the agent monitor and exposes managed skills from `pi_dir/skills/` via `resources_discover`.

### Key source files

| File | Purpose |
|---|---|
| `src/verp/cli.py` | All CLI commands and argument parsing |
| `src/verp/db.py` | SQLite layer and schema migrations |
| `src/verp/git.py` | Thin wrappers around git subprocess calls |
| `src/verp/paths.py` | All path constants (`DATA_DIR`, `PI_DIR`) |
| `src/verp/pi_dir.py` | Managed `pi-extension.ts` versioning and deployment |
| `src/verp/pi_hooks.py` | pi lifecycle hook handlers (`cmd_internal_hook_pi_*`) |
| `src/verp/pi_terminal.py` | Subprocess launcher and `cmd_pi` |
| `src/verp/teams.py` | `verp team` commands and team path helpers |
| `src/verp/agent_launch.py` | Launch helpers for `verp pi` (`agent_env`, `get_project_system_prompt`) |
| `src/verp/status.py` | Rich-formatted git status display |
| `src/verp/project.py` | Project migration logic for config updates |
| `src/verp/_versions/` | Versioned files deployed by historical schema migrations |
| `src/verp/focus/` | Terminal window focus module (extensible, platform/terminal dispatch) |
| `src/verp/_prompts/` | System prompt sections for team agents |
| `src/verp/_pi/` | Bundled pi extension (`verp.ts`) and managed skills (`skills/`) |

### Schema migrations

`db.py` runs migrations automatically on startup via `init_db()`. When adding a migration, increment `SCHEMA_VERSION` and add an entry to `_MIGRATIONS`. Files a migration deploys to `DATA_DIR` live under `_versions/<version>/`.

`pi_dir.py` manages `pi-extension.ts` and `pi_dir/` together via `PI_DIR_VERSION`. When `src/verp/_pi/verp.ts` or any content in `src/verp/_pi/skills/` changes, increment `PI_DIR_VERSION` and add a migration to `pi_dir.py`.

### Development workflow

After any code change:

```bash
uv run black src/ && uv run mypy src/ && uv tool install -e .
```
