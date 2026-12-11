---
name: team-lead
description: How to split work and write briefs as the lead of a verp team. Use when your system prompt says you are a verp team lead, before splitting work or writing briefs.
---

# Leading a team

## Splitting work

- Give each piece of work its own project. A team's projects sit in the team's folder, beside your own `_` project.
- Prefer pieces that can be built and reviewed independently, with a clear interface between them.

## Writing briefs

A brief must stand on its own: the member sees nothing else. Never refer to other members' directories, worktrees or branches. Describe dependencies as interfaces, and refer to other work by its title or issue ID.

Use these headings:

```markdown
## Goal
What "done" looks like, in one or two sentences.

## Context
Why this work exists, and links to issues or docs.

## Scope
What's in, and what's explicitly out.

## Acceptance
How to tell it's done: tests, behaviour, the state of the branch (eg. pushed, with a draft PR).

## Interfaces
What this work provides to and expects from other work, by title or issue ID.
```

## Linear

If the Linear MCP is available:
- Manage the team's Linear project: create the issues, set priorities, and keep the plan current there.
- Members update their own issues' status, comments and PR links. Don't do that for them.
