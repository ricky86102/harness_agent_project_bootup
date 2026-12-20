---
name: goal-plan
description: Plan an unattended goal run together with the user before it starts, when no loop ledger is used.
---

# Goal Plan

Run from the generated repository root. [Autonomous Mode](../../../docs/autonomous-mode.md) and the [Planning Policy](../../../docs/exec-plans/README.md) own the rules; read them first.

1. Confirm the request is phase work that suits a goal run. Many tasks with deterministic accept commands and an OS sandbox suit a loop; use `loop-plan` then.
2. Start the phase with `python tools/phase.py start <slug>` and work in its worktree.
3. Discuss the active plan with the user: scope, tasks, each `Acceptance:` command and threshold, `Attempt Budget:`, any time limit, risks near hard gates.
4. Draft, show it, and revise until the user confirms. Never decide scope, acceptance or budget alone.
5. Write `Blockers: none` only when nothing waits on the user, then commit the plan in the worktree.
6. Run `python tools/goal.py --host codex [--hours N]` in the worktree. If it refuses, fix the plan with the user and rerun.
7. Give the user the printed objective unchanged, with the startup steps in the [Codex policy](../../../docs/hosts/codex.md). Only the user starts the run.
