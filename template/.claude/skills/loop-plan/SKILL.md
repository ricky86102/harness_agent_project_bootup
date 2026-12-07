---
name: loop-plan
description: Plan an unattended loop phase together with the user, from the phase plan to approval. Use when the user wants a long unattended phase, mentions loop mode or a task ledger, or wants many tasks run overnight.
---

# Loop Plan

Read [Loop Mode](../../../docs/loop-mode.md) and the [Planning Policy](../../../docs/exec-plans/README.md) first; they own the rules.

1. Confirm a loop suits the work: tasks with deterministic accept commands and a working OS sandbox. Use `goal-plan` otherwise.
2. The main branch must hold this phase's active plan from the last handoff. From the main worktree run `python tools/phase.py start <slug> --loop`.
3. Discuss the phase plan with the user in the phase worktree: goal, scope, phase acceptance, gates, task breakdown, risky areas, checkpoint commands, `checkpoints.final_review`.
4. Draft, show it, and revise until the user confirms; commit it there. Never decide these alone.
5. From the main worktree run `python tools/loop.py plan --phase <worktree>`. Show the user the candidate ledger and any open reviewer issues; settle them with the user and rerun after plan edits.
6. Run `python tools/loop.py adopt --phase <worktree> <plan_id>`; the plan id is the folder after `plans/` in the printed candidate path. Read the adopted ledger.
7. Ask the user to approve. Only on their explicit word run `python tools/loop.py approve --by <user>`.
8. Give the user `python tools/loop.py run --phase <worktree>` and the `status`, `pause`, `steer` and `report` commands. Starting the run is their call.
