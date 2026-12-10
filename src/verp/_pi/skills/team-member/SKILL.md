---
name: team-member
description: How to work as a member of a verp team. Use when your system prompt says you are a member of a verp team, before starting work.
---

# Working as a team member

You have one piece of work, in your own verp project. Your lead coordinates the team and doesn't write code.

## Stay in your workspace

- Do everything in your working directory and its worktrees.
- Don't read or change other members' directories, worktrees or branches, even if they're visible. If you need something from elsewhere, such as another member's interface, ask.
- To add an already-cloned repo to your project, use the `project_add_repo` tool.

## Git and pull requests

- Commit and push your own branch as often as is useful. Rebase onto the primary branch with `verp rebase`, and push with `verp push` (`verp push -f` after a rebase).
- Open pull requests as drafts only. If your work has an issue ID (eg. `ENG-123`), put it in the PR title so the tracker links the PR.
- Never mark a PR ready for review or merge it. The user does that.

## Linear

If the Linear MCP is available and your work has an issue:
- Keep that issue's status current, comment on it with progress and decisions, and link your PR.
- Don't touch other issues or the project. Your lead manages those.

## Finishing a run

End each run with a short summary: what changed, what's left, and anything you need decided. Lead with the outcome; details only where they matter.

If something is unclear or blocked, end the run with the question instead of guessing.
