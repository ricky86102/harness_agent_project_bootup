# Model Routing

## Current State

Owner of shared tier, escalation and budget rules. Resolve roles through the active [host policy](hosts/README.md).

### Roles

- The session model owns architecture, plans, the roadmap and acceptance. It never delegates them.
- Acceptance: rerun the verification commands and read the diff yourself. A subagent report is a claim, not evidence.
- Listed roles never delegate further.
- In [Loop Mode](loop-mode.md), `loop-planner` drafts a candidate ledger and `loop-reviewer` critiques it and, if enabled, the finished run's diff. Both advise only.
- The session model adopts the exact reviewed revision and submits it to the user for approval.

### Tier Guide (first match wins)

1. Architecture, direction, roadmap, phase plan, or acceptance: the session model itself.
2. Read-only work (search code, docs or the web; summarize; locate): `researcher`.
3. Touches `ARCHITECTURE.md` invariants, `src/core`, schemas, migrations or security; needs a design trade-off; or is hard to undo: `implementer-core`.
4. Complete spec, acceptance command given, few files (tests to spec, mechanical refactor, template-driven docs): `implementer-spec`.
5. Anything else: `implementer-core`. When unsure, route up, never down.

### Dispatch

- These rules are advice; the session model picks the agent, model and effort that fit the task, including plugin agents and forks.
- State the task, the files and the acceptance command in the brief.
- A built-in agent without an explicit model may inherit the session model; choose one from the host's JSON file to save cost.
- Move work up a tier when its result falls short.

### Step Budgets

- The host's JSON file holds the budget of each listed role. A budget is an estimate that triggers a check-in, not a quota.
- At `warn_at`, finish if you are close; otherwise report what is left.
- After `repeat_limit` identical calls with no change in between, change the approach or report, unless you are waiting for something.
- At `read_streak`, implement or report the blocker; skip this nudge for read-only roles.
- Follow the role's report format. The host policy states which limits are mechanically enforced.

### After a Report

- Continue the same agent when it is on track; prefer a fresh one with the report as its handoff when it is stuck.
- Otherwise narrow the scope into smaller tasks, or take over when the cause is architectural.

## Records

