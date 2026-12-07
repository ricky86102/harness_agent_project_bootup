# Autonomous Mode

## Current State

Applies to unattended work without a loop ledger: `/goal`, batch runs and multi-step goals without continuous human approval.

Read the [Planning Policy](exec-plans/README.md) too. Hard permission gates in [AGENTS](../AGENTS.md) always apply.

### Starting a `/goal`

- Plan first, with the user (skill `goal-plan`): the active plan has `Acceptance:` commands, an optional `Attempt Budget:`, `Blockers: none`.
- Generate the condition with `python tools/goal.py [--turns N]`; paste its line unchanged. It refuses an unready plan.
- The `/goal` evaluator reads only the transcript, so show each acceptance command's output; it is not acceptance.
- Use auto mode for permissions. Afterwards the session model reruns `python tools/verify.py` and reads the diff.

### Rules

1. **Continuous Execution**: Do not halt for routine "what next" questions; keep executing toward the objective.
2. **Exploration Budget**: At most 3 distinct approaches or iterations unless the plan sets another budget. Stop and report if all fail.
3. **Pre-Registration**: Record each approach and its acceptance criteria in the active plan before substantive code changes.
4. **Phase Handoff**: After acceptance, do the Planning Policy handoff and `python tools/phase.py finish`; `start` the next phase if approved.
5. **Turn Heartbeat**: End every turn with `LOOP: attempt <k>/<N> | <current_state> | <verification_metric_or_blocker>`.

With an `active/<plan-stem>/tasks.json` ledger, [Loop Mode](loop-mode.md) applies instead; plan it with skill `loop-plan`.
Its ledger budgets replace rule 2, its approval replaces rule 3, and `status` and `report` replace rule 5; rules 1 and 4 still apply.

## Records

