# verp

verp manages projects that span several git repositories. A project checks out one branch across all of its repos as git worktrees. verp also tracks the pi agents you run through it, and can organise them into teams.

## Installation

Requires Python 3.11+ and [uv](https://github.com/astral-sh/uv).

```bash
git clone <this-repo>
cd verp
uv tool install -e .
```

## Repos

verp keeps one clone of each repo, and every project gets a worktree from it.

```bash
verp repo clone <git-url>   # Clone a repo
verp repo list              # List cloned repos
verp repo remove <repo>     # Remove a repo from every project
verp repo unclone <repo>    # Delete a clone that no project uses
```

Run `verp pull` outside of a project or with `--all` to fetch the latest changes for every repo.

## Projects

A project is a directory with a worktree for each of its repos. They all share a branch named after the project. You can put a prefix in front of branch names.

```bash
git config --global verp.prefix "yourname/"
```

```bash
verp new <name> [repos...]  # Create a project in the current directory
verp list                   # List projects
```

Project names can be nested, so `verp new platform/auth` creates `platform/auth/` on the branch `platform/auth`. Names starting with `_` are reserved for verp.

**Inside a project directory:**

```bash
verp where                  # Show the current project, branch and repo
verp status                 # Show git status across the project
verp add <repo>...          # Add repos to the project
verp remove <repo>          # Remove a repo and its branch from the project
verp delete                 # Delete the project
```

**Inside a project directory or worktree:**

```bash
verp pull                   # Fetch the latest changes
verp ff                     # Fast-forward the project's worktrees, or just this one in a worktree
```

**Inside a worktree:**

```bash
verp rebase [-i]            # Rebase onto the primary branch
verp push [-f]              # Push the branch to origin
```

## Agents

Run pi through verp to track it.

```bash
verp pi [args...]
```

```bash
verp agent list             # List running agents
verp agent monitor          # Open the agent monitor
verp agent focus <id>       # Focus an agent's terminal window
verp agent clear <id>       # Remove an agent that didn't exit cleanly
```

An `<id>` can be the start of a session ID, like the 8 characters the monitor shows.

### Slash commands

verp adds these slash commands to `verp pi` sessions.

```
/verp-add <repo>...         # Add repos to the current project
/team join <team>/<name>    # Add this session to a team
```

### Agent monitor

![Agent monitor screenshot](images/agent-monitor.png)

The monitor shows every running agent with its directory, status and last activity. Press `Tab` to see your teams instead. Press `Ctrl+\` in any `verp pi` session to jump to the monitor, and `Enter` in the monitor to jump back.

| Key | Action |
|---|---|
| `Tab` | Switch between agents and teams |
| `↑` / `↓` | Move the selection |
| `Enter` | Focus the selected agent's terminal |
| `Esc` | Clear the selection |
| `a` | Add the selected agent to a team |
| `p` | Pause or unpause the selected agent or team member |
| `P` | Pin or unpin the selected agent or team member |
| `Delete` | Clear the selected agent |
| `r` | Start the selected team member |
| `i` | Read the selected team member's messages |
| `T` | Show or hide each team's tasks |
| `A` | Show or hide retired teams and members |
| `q` | Quit |

Focusing windows works in Apple Terminal, iTerm2, kitty and Ghostty 1.4 or later. verp turns on remote control in kitty the first time it runs there.

## Teams

A team is a group of pi agents with a lead. You give the lead a goal. It plans the work, splits it into tasks, and hands each task to a member. Each member works in its own project and opens draft pull requests for you to review. Members report back to the lead when they finish.

```bash
verp team new <name> [repos...] --brief "<goal>"   # Create a team and its lead
verp team resume <name>                           # Resume the lead in this terminal
```

Leads can add members and subteams themselves. They ask you first, and you can say no with a reason. Turn this off with `verp config team.confirm_spawn false`.

Members started by a lead run in the background in tmux. Press `Enter` on one in the monitor to open it, or attach yourself with `tmux -L verp attach -t verp-<team>`. Members keep their sessions, so you can stop one and pick it up later.

You can also put sessions on a team yourself.

```bash
verp team attach <team> <agent> --name <name>         # Add a running agent
verp member new <team> --session <id> --name <name>   # Add a saved pi session
verp team detach <team>/<name>                        # Take a member out
```

These show what a team is doing.

```bash
verp team list                         # List teams
verp team tree                         # Show teams and their members
verp member status <team>/<name>       # Show a member's state, branches and last message
verp member history <team>/<name>      # Show a member's messages
verp member resume <team>/<name>       # Resume a member in this terminal
verp team delete <team>                # Delete a team and offer to delete its projects
```

A team's projects live in a folder named after the team. The lead works in `<name>/_` and each member gets its own project beside it.

## Development

See [CLAUDE.md](CLAUDE.md) for how verp works and how to work on it.
