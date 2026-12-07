---
name: goal-plan
description: Plan an unattended /goal run together with the user before it starts. Use when the user wants work to run on its own, mentions /goal, or asks for an autonomous run without a loop ledger.
---

# Goal Plan

Read [Autonomous Mode](../../../docs/autonomous-mode.md) and the [Planning Policy](../../../docs/exec-plans/README.md) first; they own the rules.

1. Confirm the request is phase work that suits `/goal`. Many tasks with deterministic accept commands and an OS sandbox suit a loop; use `loop-plan` then.
2. Start the phase with `python tools/phase.py start <slug>` and work in its worktree.
3. Discuss the active plan with the user: scope, tasks, each `Acceptance:` command and threshold, `Attempt Budget:`, risks near hard gates.
4. Draft, show it, and revise until the user confirms. Never decide scope, acceptance or budget alone.
5. Write `Blockers: none` only when nothing waits on the user, then commit the plan in the worktree.
6. Run `python tools/goal.py [--turns N]` in the worktree. If it refuses, fix the plan with the user and rerun.
7. Give the user the printed line to run in a Claude Code session opened in the phase worktree, with auto mode. Only the user can start `/goal`.
