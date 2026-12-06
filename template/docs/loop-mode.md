# Loop Mode

## Current State

Use a loop for unattended work on one user-approved phase. The next phase needs its own approval.

### Plan and approval

- The task ledger is part of the active plan; link it from the plan.
- The planner lists nonstandard tests and fixtures in `weaken_acceptance`; the reviewer checks for omissions.
- Scaffold the phase worktree and ledger: `python tools/phase.py start <slug> --loop`.
- `python tools/loop.py plan` drafts a ledger; see [Model Routing](model-routing.md). The session model owns the plan and adopts the revision `loop-reviewer` reviewed.
- On the user's word, `python tools/loop.py approve` binds the exact plan and ledger. Any change needs fresh approval and a new run.
- [Ledger validation](../tools/check_loop_plan.py) defines the ledger and approval formats.

### Execution and gates

- Run `python tools/loop.py run|resume --phase <worktree>` from the main worktree; `status` shows progress, steering and the final review.
- Require OS isolation for workers and driver commands; refuse run and resume if the Codex sandbox self-test fails.
- Probe protected worktree writes; blocked writes are enforced protection. In contained mode, classify after each worker and command, keep evidence and roll back protected edits.
- Reads remain a residual risk. Block network, guard credential reads, scan staged additions. A secret match rolls back and pauses at `external_decision`.
- Each fresh worker attempt gets one task and returns its claim, evidence, `hypothesis` and `ruled_out`. Only the driver commits verified work.
- Later slices, even in a renewed run, carry the task's dead ends and same-file lessons of other tasks. Repeated failure output escalates to `implementer-core`.
- Steer a stopped run with `python tools/loop.py steer <task> <note> --by <name>`: hints only, never wider files, gates or accept.
- A task is done, releasing dependents, only once the driver passes its acceptance command.
- Only the user may authorize crossing a hard gate; pause on gate evidence. An unsupported block gets one fresh retry with its evidence; the same gate claimed again pauses.
- Guard denials are change evidence: a denied gate target pauses; other denials are scope failures.
- `weaken_acceptance` fires only for gate paths present at the attempt's base commit.

### End states and acceptance

- Report `awaiting acceptance` when all tasks pass and the final checkpoint succeeds. With `checkpoints.final_review`, `loop-reviewer` first reviews the cumulative diff; its verdict never pauses.
- Report `paused` for a gate, pause request, failed checkpoint or failure limit.
- Report `incomplete` for failed or stranded tasks or a spent budget.
- The session model reruns phase acceptance and `python tools/verify.py`, reads the cumulative diff and records its decision before the [phase handoff](exec-plans/README.md).
- `python tools/loop.py report` gives outcomes and evidence: artifacts, acceptance and checkpoint results, blockers, questions, failures, active and wait time.

## Records
