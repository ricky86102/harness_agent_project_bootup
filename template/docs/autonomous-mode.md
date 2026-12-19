# Autonomous Mode

## Current State

Applies to unattended work without a loop ledger: a `/goal` run or another multi-step goal without continuous human approval.
Read the [Planning Policy](exec-plans/README.md) too. Hard permission gates in [AGENTS](../AGENTS.md) always apply.

### Before a `/goal` run

1. Plan with the user; the `goal-plan` skill walks these steps. Phase work runs in its phase worktree.
2. The active plan names each `Acceptance:` command, an optional `Attempt Budget:` and `Blockers: none`. Commit it.
3. Run `python tools/goal.py [--turns N]` in the phase worktree. It refuses an unready plan; fix the plan with the user.
4. The user pastes the printed line unchanged into a Claude Code session opened in that worktree, in auto mode.

The `/goal` evaluator reads only the transcript and never runs commands, so show each acceptance command's output. Its verdict is not acceptance.

### Rules during the run

1. **Continuous Execution**: Do not stop for routine "what next" questions. Stop only for a hard gate, a blocker that needs the user, or a spent budget.
2. **Exploration Budget**: An attempt is one distinct approach. Use at most the plan's `Attempt Budget:` attempts, default 3. When all fail, stop and report.
3. **Pre-Registration**: Before substantive code changes, add the approach and how it will be checked to the active plan's Records.
4. **Turn Heartbeat**: End every turn with `LOOP: attempt <k>/<N> | <current_state> | <verification_metric_or_blocker>`; `N` is the attempt budget.
5. **Stopping Short**: On a gate, blocker or spent budget, write the state into the plan's `Status:`, `Next Step:` and `Blockers:` and commit. `goal.py` then refuses a rerun until the user settles it.
6. **Safe Work First**: Before stopping for an answer, finish the work that does not depend on it.
7. **Decision Request**: Ask one decision at a time: why it is needed now, the evidence, the options with their cost, and your recommendation.

### After the run

- The session model reruns phase acceptance and `python tools/verify.py` and reads the diff; that is acceptance.
- Then do the Planning Policy handoff and `python tools/phase.py finish`. Start the next phase only on the user's approval.

### Other modes

- A runtime batch follows rules 1, 2, 4, 6 and 7 only. It records in `runs/<id>/` per [Work Modes](work-modes.md) and never changes the plan.
- With an `active/<plan-stem>/tasks.json` ledger, [Loop Mode](loop-mode.md) applies instead; plan it with skill `loop-plan`.
- In a loop, ledger budgets replace rule 2, approval replaces rule 3, `status` and `report` replace rules 4 and 5. Rules 1, 6, 7 and the handoff still apply.

## Records

