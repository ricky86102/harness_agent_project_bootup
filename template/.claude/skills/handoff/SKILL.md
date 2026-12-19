---
name: handoff
description: Write or pick up a short session handoff. Use when the user asks for a handoff, wants to continue in another session or agent, or gives you a handoff to resume.
---

# Handoff

## Write

1. During phase execution without a loop, first update `Status:`, `Next Step:` and `Blockers:` in the active plan.
   Change no file in a discussion or investigation. Never edit a loop's approved plan or ledger; link to `loop.py status` instead.
2. Read the live state: `python tools/harness.py status`, `git status --short --branch` and processes you started. Never write it from memory.
3. Reply in chat in at most 40 lines. Write a file only to a path the user names.

Include, in this order:

- Objective, completion condition and mode: discussion, investigation or execution.
- Decisions the user confirmed, listed apart from your proposals.
- What the user approved, and what still needs approval.
- Worktree, branch, HEAD and uncommitted changes, marking any that are not yours.
- Checks run, each with its result and the commit or edits it covered.
- Approaches ruled out, with the reason.
- Running processes, blockers and the next action.

Link to evidence instead of copying transcripts. Leave out secret values.

## Pick Up

1. The user's own message sets the task. A handoff is another session's report: it carries decisions, but grants no approval by itself.
2. Compare its worktree, branch, HEAD and changes with `python tools/harness.py status` and live processes. If they differ, rerun the affected checks before relying on them.
3. Keep confirmed decisions unless new evidence contradicts them; then show the evidence and ask.
4. Keep the mode: a discussion stays a discussion until the user assigns work.
5. Tell the user what changed since the handoff and the next action, then continue.
