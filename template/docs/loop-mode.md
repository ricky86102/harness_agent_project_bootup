# Loop Mode

## Current State

Use a loop for unattended work on one user-approved phase. Starting the next phase requires its own approval.

### Plan and approval

- The task ledger is part of the active plan. Link to it from the plan.
- The planner lists nonstandard tests and acceptance fixtures in the `weaken_acceptance` gate. The reviewer checks the list for omissions.
- Scaffold the phase worktree and ledger: `python tools/phase.py start <slug> --loop`.
- `python tools/loop.py plan` drafts a ledger with an independent critique. See [Model Routing](model-routing.md).
- The session model owns the plan and adopts the `loop-planner` draft revision that `loop-reviewer` reviewed.
- On the user's word, record approval with `python tools/loop.py approve`. Approval binds the exact plan and ledger. A change to either requires fresh approval and a new run.
- [Ledger validation](../tools/check_loop_plan.py) defines the ledger and approval formats.

### Execution and gates

- Use `python tools/loop.py run|resume --phase <worktree>` from the main worktree. Inspect progress with `python tools/loop.py status`.
- Require OS isolation for workers and driver commands. On run and resume, refuse if the Codex sandbox self-test fails.
- Probe protected worktree writes. Record blocked writes as enforced protection. In contained mode, classify after each worker and command, preserve evidence and roll back protected edits.
- Reads remain a residual risk. Block network access, guard credential reads and scan staged additions. A secret match rolls back the attempt and pauses at `external_decision`.
- The driver assigns one task per fresh worker attempt. The worker returns its claim, evidence, `hypothesis` and `ruled_out`. Only the driver commits verified work.
- Later slices, even in a renewed run, carry the task's dead ends and same-file lessons of other tasks.
- A task is done, releasing its dependents, only when the driver passes its acceptance command.
- Only the user may authorize crossing a hard gate. Pause on gate evidence. Give an unsupported block one fresh retry with its evidence. Pause if the same gate is claimed again.
- Guard denials count as change evidence: a denied gate target pauses the run; other denials are scope failures. `tools/loop.py` owns the record format.
- `weaken_acceptance` fires only for gate paths that existed at the attempt's base commit.

### End states and acceptance

- Report `awaiting acceptance` when all tasks pass and the final checkpoint succeeds.
- Report `paused` for a gate, pause request, failed checkpoint or consecutive-failure limit.
- Report `incomplete` for failed or stranded tasks or an exhausted budget.
- The session model reruns phase acceptance and `python tools/verify.py`, reads the cumulative diff and records its decision before the [phase handoff](exec-plans/README.md).
- `python tools/loop.py report` gives outcomes and evidence: artifacts, acceptance and checkpoint results, blockers, open questions, failure reasons, active and wait time.

## Records
