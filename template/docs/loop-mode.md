# Loop Mode

## Current State

Use a loop for unattended work on one user-approved phase. The next phase needs its own approval.
The `loop-plan` skill walks the planning steps with the user.

### Plan and approval

1. The main branch holds the phase's active plan. From the main worktree run `python tools/phase.py start <slug> --loop`.
2. Settle the phase plan with the user in the phase worktree, then commit it. The plan links the ledger.
3. `python tools/loop.py plan --phase <worktree>`: `loop-planner` drafts, `loop-reviewer` critiques, up to 3 rounds. See [Model Routing](model-routing.md).
4. The planner lists nonstandard tests and fixtures in `weaken_acceptance`; the reviewer checks the list for omissions. Unresolved issues go to the user.
5. `python tools/loop.py adopt --phase <worktree> <plan_id>` commits the reviewed revision; the session model reads it.
6. Only on the user's word: `python tools/loop.py approve --by <name>` binds the exact plan and ledger.

- [Ledger validation](../tools/check_loop_plan.py) defines the ledger, budget, checkpoint and approval formats.
- Any plan or ledger change needs fresh approval and a new run. A new run inherits done tasks whose definition and `accept` still pass.

### Execution

- Run `python tools/loop.py run|resume --phase <worktree>` from the main worktree. Resume refuses a phase head moved by any other commit.
- Require OS isolation for workers and driver commands; refuse run and resume if the sandbox self-test fails.
- The sandbox write-blocks protected paths where it can. Otherwise the driver classifies changes after each worker and command, keeps evidence and rolls back protected edits.
- Reads remain a residual risk. The driver guards credential reads and scans staged additions. A secret match rolls back and pauses at `external_decision`.
- Each fresh worker attempt gets one task and returns its claim, evidence, `hypothesis` and `ruled_out`. Only the driver commits verified work.
- A task is done, releasing dependents, only once the driver passes its `accept` command. A worker may first ask for a registered `wait` command, such as a long job.
- Later slices, even in a new run, carry the task's dead ends and same-file lessons of other tasks. Repeated failure output escalates to `implementer-core`.
- Every `checkpoints.every_done` done tasks, and at the end, the driver reruns checkpoint commands and every done task's `accept`.
- Run records (`state.json`, `log.jsonl`, `evidence/`) live in `<git-common-dir>/harness-loop/<run-id>/`. Workers cannot write there.

### Gates

- Gate evidence pauses the run. Only the user may authorize crossing a hard gate.
- An unsupported block gets one fresh retry with its evidence; the same gate claimed again pauses.
- Guard denials are change evidence: a denied gate target pauses; other denials are scope failures.
- `weaken_acceptance` fires only for gate paths present at the attempt's base commit.
- `consecutive_failures` is the only failure breaker; laziness signals go to the report only.

### Operating a run

- `status` shows progress, steering and the final review. `report` gives outcomes, evidence and laziness signals, without diffs.
- `pause` asks the driver to stop at a safe point. `unpause` clears it and resets a `consecutive_failures` stop; then `resume`.
- On a stopped run, `steer <task> "<note>" --by <name>` adds a hint for that task's next slices. It never widens files, gates or `accept`.
- A blocked, failed or stranded task or a failed checkpoint cannot be fixed inside the run. Settle it with the user, change the plan or ledger, approve again and start a new run.
- A host outage pauses the run; `resume` once the host works again.

### End states and acceptance

- `awaiting acceptance`: all tasks pass and the final checkpoint succeeds. With `checkpoints.final_review`, `loop-reviewer` first reviews the cumulative diff; its verdict never pauses.
- `paused`: a gate, pause request, failed checkpoint, `consecutive_failures` or host outage.
- `incomplete`: failed or stranded tasks, a spent budget or no runnable task.
- The session model reruns phase acceptance and `python tools/verify.py`, then reads `report`, the final review and the cumulative diff.
- It records its decision before the [phase handoff](exec-plans/README.md).

## Records
