# Autonomous Mode

## Current State

Applies on every host to unattended work without a loop ledger: an approved phase run or a runtime batch.
Read the [Planning Policy](exec-plans/README.md) too. Hard permission gates in [AGENTS](../AGENTS.md) always apply.

### Before a run

1. Plan with the user; the `goal-plan` skill walks these steps. Phase work runs in its phase worktree.
2. The active plan names each `Acceptance:` command, an optional `Attempt Budget:` and `Blockers: none`. Commit it.
3. Agree on any run limit with the user: `--turns N` on Claude Code, `--hours N` on Codex.
4. Run `python tools/goal.py --host <claude|codex>` with that limit in the phase worktree. It refuses an unready plan; fix the plan with the user.
5. The user starts the run with the printed text unchanged, as the [host policy](hosts/README.md) describes.

### Rules during the run

1. **Continuous Execution**: Do not stop for routine "what next" questions. Stop only at the finish line, a hard gate, a blocker that needs the user, or a spent budget or limit.
2. **Exploration Budget**: An attempt is one distinct approach. Use at most the plan's `Attempt Budget:` attempts, default 3. When all fail, stop and report.
   Count attempts across turns, compactions and resumed sessions. A host deadline refresh never resets them.
3. **Pre-Registration**: Before substantive code changes, add the approach and how it will be checked to the active plan's Records.
4. **Heartbeat**: End every attempt and every turn with `LOOP: attempt <k>/<N> | <current_state> | <verification_metric_or_blocker>`.
   `N` is the attempt budget. Report once when both end together.
5. **Stopping Short**: On a gate, blocker, spent budget or limit, write the state into the plan's `Status:`, `Next Step:` and `Blockers:` and commit.
   `goal.py` then refuses a rerun until the user settles it.
6. **Safe Work First**: Before stopping for an answer, finish the work that does not depend on it.
7. **Decision Request**: Ask one decision at a time: why it is needed now, the evidence, the options with their cost, and your recommendation.

### Finish line

- The session model reruns phase acceptance and `python tools/verify.py` and reads the diff; that is acceptance.
- Do this even when the same session did the work. A host's verdict is not acceptance.
- Once acceptance passes, commit the evidence in the phase worktree and end the run. Report further improvements; do not make them.
- Wait for the user's approval before the rest of the Planning Policy handoff and `python tools/phase.py finish`. Never merge unattended.
- Approval to finish a phase never authorizes starting the next phase.

### Other modes

- A runtime batch follows rules 1, 2, 4, 6 and 7 only. It records in `runs/<id>/` per [Work Modes](work-modes.md) and never changes the plan.
- With an `active/<plan-stem>/tasks.json` ledger, [Loop Mode](loop-mode.md) applies instead; plan it with skill `loop-plan`.
- In a loop, ledger budgets replace rule 2, approval replaces rule 3, `status` and `report` replace rules 4 and 5. Rules 1, 6, 7 and the wait for approval before `finish` still apply.

## Records

