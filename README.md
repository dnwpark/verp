# verp

verp manages projects that span several git repositories. A project checks out one branch across all of its repos as git worktrees. verp also tracks the pi agents you run through it, and can organise them into teams.

## Installation

verp needs Python 3.11 or later and [uv](https://github.com/astral-sh/uv).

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

## Projects

A project is a directory with a worktree for each of its repos. They all share a branch named after the project. You can put a prefix in front of branch names.

```bash
git config --global verp.prefix "yourname/"
```

```bash
verp new <name> [repos...]  # Create a project in the current directory
verp list                   # List projects
verp pull                   # Fetch the latest changes
```

Project names can be nested, so `verp new platform/auth` creates `platform/auth/` on the branch `platform/auth`. Names starting with `_` are reserved for verp.

`verp pull` fetches the latest changes without touching your branches. In a worktree it only fetches that worktree's repo. In a project it fetches the project's repos. Anywhere else it fetches every repo. Add `--project` to fetch the whole project from one of its worktrees, or `--all` to fetch every repo. Use `verp ff` or `verp rebase` to bring the changes into your branch.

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

Inside the session, `/verp-add <repo>...` adds repos to the current project.

```bash
verp agent list             # List running agents
verp agent monitor          # Open the agent monitor
verp agent focus <id>       # Focus an agent's terminal window
verp agent clear <id>       # Remove an agent that didn't exit cleanly
```

An `<id>` can be the start of a session ID, like the 8 characters the monitor shows.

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
| `p` | Pause or unpause the selected agent |
| `P` | Pin or unpin the selected agent |
| `Delete` | Clear the selected agent |
| `A` | Show or hide archived team members |
| `q` | Quit |

Focusing windows works in Apple Terminal, iTerm2, kitty and Ghostty 1.4 or later. verp turns on remote control in kitty the first time it runs there.

## Teams

Teams are a work in progress. A team is a group of pi agents with a lead. Each member keeps its own session, so you can stop it and pick it up later.

```bash
verp team new <name> [repos...]                       # Create a team and its lead
verp team list                                        # List teams
verp team tree                                        # Show teams and their members
verp team attach <team> <agent> --name <name>         # Add a running agent to a team
verp member new <team> --session <id> --name <name>   # Add a saved pi session to a team
verp team detach <team>/<name>                        # Take a member out of its team
verp member resume <team>/<name>                      # Resume a member in this terminal
```

Inside a `verp pi` session, `/team join <team>/<name>` adds that session to a team.

A team's projects live in a folder named after the team. The lead works in `<name>/_` and each member gets its own project beside it.

## Development

After any code change:

```bash
uv run black src/ && uv run mypy src/ && uv tool install -e .
```
