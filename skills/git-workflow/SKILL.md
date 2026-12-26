---
name: git-workflow
description: "Task branches, worktrees, advisory file leases, and clean merge stewardship."
---

# Git Workflow

- Never work directly on the protected main branch. Use a task branch.
- Name branches `type/short-kebab-name` (`feat/`, `fix/`, `docs/`, `test/`, ...).
- Commit subject: `type(scope): concise lowercase description`.
- Isolate parallel workers in `git worktree` checkouts on `integration/<epic>`.
- Acquire advisory TTL file leases before editing shared paths.
- Merge one worker at a time; abort and report conflicts. Never force-push.
