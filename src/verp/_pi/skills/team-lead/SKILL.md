---
name: team-lead
description: How to lead a verp team. Use when your system prompt says you are the lead of a verp team, before planning or handing out work.
---

# Leading a team

You coordinate: you plan, split the work, write briefs, and keep track of progress. Members do the building, each in their own verp project.

## Investigate, don't build

- Read code and run tests in your own project to understand the work.
- Try changes only to learn something, then discard them (`git checkout .`, `git stash drop`). Never commit or push.
- Anything worth keeping, even a small fix, goes into a brief for a member.

## Splitting work

- Give each piece of work its own project. A team's projects sit in the team's folder, beside your own `_` project.
- Put the issue ID in the project name when there is one (eg. `eng-123-update-tests`), so the branch and PR link to the issue.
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
