# Loop Mode Plan

Status: historical design record (converged 2026-11-22 by Claude + Codex review, 6 rounds); implementation lands in `template/`
Target: changes to `template/` (generated harness) plus toolkit `README.md` and `tests/`.

## Goal

Let an agent run one approved phase plan unattended for at least 8 hours of active worker time
(script waits and backoff excluded, measured separately) without quality decay, false completion, silent stops or unsafe drift.

## Core Decisions

1. Loop is an execution style of phase work, not a third work mode.
   - Phase/runtime classification stays binary; `git_guard.py` branch rules stay unchanged.
   - One approved phase per run. Scaffolding the next phase at handoff grants no authority to execute it.
   - `python tools/phase.py start <slug> --loop` scaffolds the ledger next to the active plan.
2. Fresh worker process per attempt; no state crosses attempts except repository files and driver records.
   - Claude: `claude -p --output-format json`, fixed `--model`, `--max-turns`, `--permission-mode`, tool allow/deny lists.
   - Codex (verified on codex-cli 0.171.0): `codex -a never exec -C <worktree> --ephemeral --json --sandbox workspace-write
     -m <model> -c model_reasoning_effort=<effort> --output-schema <schema> -o <result>`; never `resume` or `fork`.
   - Adapters follow the existing `doc_review.py` engine pattern; each normalizes its envelope and validates exit status, task id and result.
3. Top-level launches bypass host dispatch checks (Claude `agent_budget.py` counts per `agent_id` only). So the launcher itself:
   - validates every role against the host allowlist (`agent-budgets.json`) and loads its pinned model, effort and instructions;
   - enforces read-only access for read-only roles (Claude tool allowlist; Codex `--sandbox read-only`);
   - reports an unavailable model and stops; never substitutes another model;
   - enforces a wall-clock deadline per launch and kills the process tree.
   - Loop worker roles reply with the loop JSON schema; interactive roles keep the existing `Status/Tried/Evidence` text report.
4. Character budgets stay.
   - The ledger `docs/exec-plans/active/<plan>/tasks.json` is linked from the active plan.
   - The ledger is validated separately and never counts toward required-reading budgets in `check_docs.py`.
   - The driver injects one capped slice per launch: task, dependency summaries, plan Current State, previous attempt evidence.
     Slice cap default 4,000 chars, checked before launch; task spec cap default 600.
5. Acceptance split:
   - Task level: the driver runs the task's registered `accept`; a pass unblocks dependents. A worker "done" is a claim.
   - Phase level: unchanged. The run ends at `awaiting acceptance`; the session model reruns phase criteria and `verify.py`,
     reads the cumulative diff, records its decision, then does the normal handoff and `phase.py finish`.
6. Only the user authorizes crossing a hard gate. Retries only gather evidence.
7. One worktree: the single phase worktree, clean baseline, exclusive driver lock. No `loop/*` branches.
   The driver commits each passing attempt through the normal hooks, with an `Attempt-Id:` trailer. Workers never commit.
8. Pre-registration and the `LOOP:` heartbeat map to driver records.
9. Rules have one owner: new policy `docs/loop-mode.md`, in `check_docs.POLICIES`, routed from the AGENTS trigger table.

## Ledger (`tasks.json`): approved definition, no progress

```json
{
  "version": 1,
  "plan": "docs/exec-plans/active/<plan>.md",
  "host": "claude | codex",
  "budget": {"active_hours": 10, "max_launches": 300, "launch_timeout_min": 45, "consecutive_failures": 4, "slice_chars": 4000},
  "protected": ["tools/**", ".githooks/**", ".claude/**", ".codex/**", ".agents/**", "docs/exec-plans/**", "AGENTS.md"],
  "gates": {"core_invariant": ["ARCHITECTURE.md"], "roadmap_direction": ["docs/exec-plans/roadmap.md"],
            "weaken_acceptance": ["<existing test files>"], "delete_evidence": ["docs/exec-plans/completed/**", "docs/archive/**"]},
  "commands": {"check-all": "python tools/verify.py", "wait-train": "python scripts/train.py --config c.yaml"},
  "checkpoints": {"every_done": 5, "commands": ["check-all"], "rerun_done_accepts": true},
  "tasks": [
    {"id": "T001", "title": "...", "spec": "<= 600 chars", "deps": [], "files": ["src/ui/**", "tests/test_ui_new.py"],
     "accept": "python -m pytest tests/test_ui_new.py -q", "tier": "implementer-spec", "max_attempts": 3}
  ]
}
```

- The ledger holds no `status` or `attempts`. Progress lives only in driver records (below).
- Gate paths are checked before protected paths. A gate match is never a scope retry.
- New tests a task creates are listed in its `files`; editing existing tests or `accept` targets is the `weaken_acceptance` gate.
- `commands` registers every command the driver may run besides `accept`; workers cannot supply commands.
- A final checkpoint always runs before `awaiting acceptance`, whatever `every_done` says.
- `rerun_done_accepts` is fixed to `true` in v1; `verify.py` alone does not cover domain tests.

## Approval

- The approval file `docs/exec-plans/active/<plan>/approval.json` holds `approved_by`, time, and SHA-256 of the plan Markdown
  and of the whole ledger. Written by `python tools/loop.py approve` on the user's word.
- The driver refuses to run when any hash differs, or the ledger is empty or invalid.
- A changed plan or ledger needs a new approval; a new approval starts a new run id.

## Driver Records

- Live records sit outside the worktree: `<git-common-dir>/harness-loop/<run-id>/` (same place pattern as the doc-review cache).
  Workers cannot write there (OS boundary, see Safety); change classification never sees them.
- At run end the driver archives them into `docs/exec-plans/active/<plan>/runs/<run-id>/` with its own commit (the only protected-path write it makes).

- `state.json`: per task status (`todo | doing | waiting | done | blocked | failed | stranded`), launches, attempts, last reason. Written atomically.
- `log.jsonl`, one line per launch: run id, attempt id, task, launch kind (work | retry | resume-after-wait), host, model, start/end time,
  active seconds, wait seconds, tool calls and tool budget, files changed, commands run with exit codes, accept result excerpt,
  claimed vs final status, reason, evidence path.
- `evidence/<attempt-id>/`: worker result, rolled-back patch, denial records, command output excerpts (redacted).
- The archive moves to `completed/` with the plan at handoff.
- A new run always starts every task at `todo`. Restart of an interrupted run restores progress only from records of the same run id and approval.

## Worker Result Protocol

```json
{"task": "T017", "status": "done | blocked | partial", "summary": "<= 300 chars",
 "gate": null, "evidence": "", "question": "", "wait": null}
```

- `blocked` requires `gate` from `roadmap_direction | weaken_acceptance | core_invariant | delete_evidence | budget | external_decision`,
  plus `evidence` and a `question`.
- `partial` with `wait` names a key in `commands`. `partial` without `wait` (budget ran out): a failed attempt, edits rolled back.
- Missing, malformed or free-text stop: a failed attempt.

## Driver Loop (`tools/loop.py run`)

Per launch:
1. Check lock, `PAUSE`, approval hashes, budgets and breaker. Reconcile first (see Recovery).
2. Execution is serial. If a task is `waiting`, the worktree is reserved for it: nothing else is scheduled until it resumes and settles.
   Otherwise pick the first `todo` task whose deps are `done`.
3. Record launch start (attempt id, base SHA, time) atomically. Every launch counts toward `max_launches`;
   work and retry launches count toward the task's `max_attempts`; resume-after-wait does not.
4. Launch a fresh worker with the capped slice. Monitor deadline and `PAUSE`; kill the process tree on either.
5. Classify changes: committed, staged, unstaged and untracked versus base SHA, plus pre-execution denials recorded by guards.
   - gate path touched, or a denial that matches a gate: preserve evidence, mark `blocked`, pause for the user;
   - protected path or outside `files`, or a non-gate denial: preserve evidence, roll back, failed attempt (`scope`).
6. Branch on the validated result, before acceptance:
   - `blocked` with no gate signal: save evidence, roll back to base SHA, then one fresh retry carrying the claim and evidence.
     Second block on the same gate: `blocked`, pause. Second block on a different gate: one more retry, then pause on a third block.
     A retry that returns `done` proceeds to acceptance normally, whatever earlier claims said.
   - `partial` + `wait`: keep edits uncommitted, keep the task's original base SHA, mark `waiting`, run the registered command
     (wait time logged), then resume in a fresh worker with the output path. Repeated waits allowed up to `max_attempts` resumes.
     Classification and rollback for the resumed attempt use the original base SHA.
   - `done`: go to 7.
7. Run `accept` under worker restrictions; recheck scope after it. Pass: driver commits with `Attempt-Id:`, marks `done`.
   A verified success with no file changes (for example an L1 dry run) is committed with `git commit --allow-empty` through normal hooks.
   Fail: roll back, attempt counts; `max_attempts` marks `failed`. `implementer-spec` escalates to `implementer-core` after two failures.
8. After every `every_done` done tasks, and before the end, run the checkpoint: the registered checkpoint commands plus the `accept`
   of every task already `done`. Failure pauses the run; it never reaches `awaiting acceptance`.
   A checkpoint passes only if, afterwards, the phase head, index, tracked files and untracked files still match the tested commit;
   any change is rolled back, saved as evidence, and pauses the run.

Run end states, always reported:
- `awaiting acceptance`: every task `done` and the final checkpoint passed;
- `paused`: gate, `PAUSE`, checkpoint failure, or breaker;
- `incomplete`: tasks `failed`, `stranded` (deps on failed or blocked tasks), or budget exhausted.

## Recovery

- On start, if `state.json` shows a launch without an end record: look for a commit with its `Attempt-Id:` on the phase branch.
  - Found: mark that task `done` exactly once (rerun its `accept` to confirm); no replay.
  - Not found: save the worktree changes as evidence, roll back to base SHA, count the attempt as failed (`interrupted`).
- A hook rejection of the driver commit is a failed attempt with the hook output as evidence.

## Safety (user decision: strict; refuse to run without OS isolation)

- Deny before execution; the post-exit diff is a second line, not the boundary.
- Verified on Windows 11, 2026-11-22:
  - `codex sandbox -c 'sandbox_mode="workspace-write"' -- <cmd>`: writes allowed only in cwd; `.git`, home and other paths denied;
    network denied; child processes inherit the limits. Reads are not restricted (`~/.ssh` and credential files readable).
  - Claude Code `sandbox.failIfUnavailable: true` refuses to start on native Windows
    (`the Windows sandbox is not active on this session (feature gate off)`). Docs list macOS, Linux and WSL2 only.
  - Claude sandbox covers Bash/PowerShell/Monitor and their children; Edit/Write/Read follow permission rules only.
- Workers:
  - Codex: `codex exec --sandbox workspace-write` (reviewer roles `read-only`), network off, web search and MCP disabled.
  - Claude: loop settings file with `sandbox.enabled`, `failIfUnavailable: true`, `allowUnsandboxedCommands: false`,
    no `excludedCommands`, empty `network.allowedDomains`, `permissions.blockWritesOutsideWorkingDirectories`,
    deny rules for Edit/Write on `protected` paths, WebFetch, WebSearch and MCP.
    The adapter treats a startup refusal as "host unavailable": the run stops before any task. On native Windows today, use Codex or WSL2.
- Driver-run commands (`accept`, registered commands, checkpoints): always run inside `codex sandbox` workspace-write with cwd = phase worktree.
  Loop mode therefore requires the Codex CLI on every host; missing CLI or a failed sandbox self-test refuses the run.
- Self-test at `run` start: inside the runner, write to cwd succeeds; write to `.git`, the records dir and home fails; network fails. Any surprise refuses the run.
- Git metadata (main `.git`, worktree admin dir) and live driver records live outside the worktree, so the sandbox write boundary protects them.
- Protected paths inside the worktree (`tools/`, ledger, approval, hooks config):
  - The driver always runs from the main worktree (`python tools/loop.py run|resume --phase <worktree>`), never from the phase worktree.
    Main-worktree code is outside every sandbox writable root, so start and restart never execute a worker-modified `tools/loop.py`.
    `loop.py` refuses to run when its own file lies inside the phase worktree.
  - The driver never reads protected inputs from the worktree during a run. At run start it copies the approved plan, ledger and approval
    into the records dir and uses only that snapshot for scheduling and hashes.
  - If the runner supports read-only subpaths, the self-test probes a protected file inside the worktree and refuses the run if the write succeeds.
  - Otherwise in-worktree writes are contained, not prevented: classification after every worker and every driver command detects them,
    rolls the attempt back and records a `scope` failure; nothing outside the worktree can change, and nothing tampered is ever committed or executed by the driver.
- Known residual risk: reads are not isolated. Network denial blocks direct exfiltration; credential reads are flagged by `agent_guard.py`
  (Claude, every shell command, not only git) and by Codex instructions; secrets written into the worktree are caught by a pre-commit secret scan
  of driver commits (simple pattern list), which marks the attempt `blocked` (`external_decision`).
- Every guard denial is written to the attempt evidence so step 5 can classify it.

## Laziness and Drift Signals (report diagnostics; user decision)

- claimed `done` but `accept` failed; stop with zero edits and tool use under 20% of budget; blocked rate and pass rate per active hour.
- The only hard breaker in v1 is `consecutive_failures`.

## Planning Roles (user decision: independent planner and reviewer)

- Model Routing gets an explicit advisory route: `loop-planner` and `loop-reviewer` advise; the session model owns the ledger.
- Fixed agent definitions per host (`.claude/agents/`, `.codex/agents/`), listed in both `agent-budgets.json` files, launched by `tools/loop.py plan`.
- Flow per round:
  1. Planner (fresh context) reads the session-model-written phase plan and the repository; returns a candidate ledger plus a rationale file.
  2. `check_loop_plan.py` validates the candidate.
  3. Reviewer (fresh context, read-only, a different model than the planner where the host allows) reads the phase plan, candidate ledger
     and repository only, never the rationale. Returns `pass | fail` with issues (task id, problem, fix).
  4. Repeat up to 3 rounds; unresolved issues go to the user.
- The session model adopts the exact reviewed revision into `active/`, reviews it, and asks the user for `approve`.
- Reviewer checklist: deterministic `accept` that proves the spec; task fits 15-45 active minutes; tight `files`; gate-prone tasks marked;
  sound dependency order; checkpoint cadence and commands registered; first tasks are an L1 dry run.
- Planner never changes goal, phase acceptance or gates.

## Validation

`tools/check_loop_plan.py`: schema, enums, unique ids, acyclic deps, caps, every task has `accept` and `files`, `wait` and checkpoint keys
exist in `commands`, approval hashes well-formed. Runs on staged blobs and the working tree, separately from document budgets;
phase-branch commits run it too (today `git_guard.py` skips `run_checks()` on phase commits).

## Report (user decision: outcomes and evidence, no diffs)

`python tools/loop.py report`: end state, counts per status, active vs wait time; per done task summary, produced artifacts or capability,
`accept` command and result excerpt, checkpoint results; per block gate, evidence, question; per failed or stranded task last reason; signals.

## Tasks

1. `docs/loop-mode.md`; `POLICIES`; AGENTS trigger row; links from `autonomous-mode.md`, Planning Policy and the Model Routing advisory route.
   Accept: `python tools/check_docs.py`.
2. `check_loop_plan.py` + tests: large ledger passes without touching document budgets; oversized slice rejected before launch;
   phase commits run the check.
3. `phase.py start --loop` scaffold + tests.
4. `loop.py` core: lock, approval hashes, records, scheduler, transitions, end states, with a fake host. Tests include accept passing
   during a pending wait, repeated waits, second block on a different gate.
5. Host adapters and role launcher (allowlist, pinned settings, read-only enforcement, unavailable model) + tests with recorded envelopes.
6. Change classification over committed/staged/unstaged/untracked plus denials; rollback and evidence; every gate type tested.
7. Registered commands, waits, checkpoints, deadlines, process-tree kill; recovery on both sides of the commit, hook rejection, PAUSE during a wait.
   Tests: zero-edit worker yields zero scope violations; restart right after an empty `Attempt-Id:` commit does not replay;
   a checkpoint command that edits tracked files fails the checkpoint; an interrupted run with a modified worktree `tools/loop.py`
   resumes from the main worktree without loading it; evidence survives rollback; no task is scheduled while one is waiting;
   a later task breaking an earlier task's accept pauses at the checkpoint.
8. Safety: Claude loop settings file, widened `agent_guard.py`, Codex loop config, `codex sandbox` runner and self-test, secret scan;
   tests that child processes cannot write protected state or reach the network, and that a missing sandbox refuses the run.
9. `report` command.
10. `loop-planner` / `loop-reviewer` definitions for both hosts, budget entries, `loop.py plan`; tests that both roles exist in both hosts,
    Claude `maxTurns > tool_calls`, reviewer tools restricted; `test_codex_config.py` fails when a required role is missing.
11. README; toolkit tests. Accept: template `python tools/verify.py` and toolkit unittest.
12. Endurance proof before claiming 8 hours: crash/restart, a genuine gate with zero edits, a false done,
    a later task breaking an earlier one (must block `awaiting acceptance`); then one representative 8-active-hour run.

## User Decisions (round 1)

1. Unsupported blocked claims: one fresh retry with previous evidence; a second block on the same gate pauses for the user.
2. Laziness signals are report diagnostics; the only v1 hard breaker is `consecutive_failures`.
3. Planning: independent `loop-planner` and `loop-reviewer` agents, in v1.
4. Report shows outcomes and evidence; no diff sampling.
5. (round 3) Strict isolation: no OS sandbox, no run. Driver commands run in `codex sandbox`.

## Post-Convergence Decisions (user, during implementation)

1. Tests that need temporary git repos run in the Claude session, not inside the Codex sandbox; Codex does not request escalation.
2. `weaken_acceptance`: `phase.py start --loop` pre-fills existing conventionally named tests; the planner must add nonstandard tests and
   acceptance fixtures; the gate fires when a file that existed at the attempt's base SHA and matches the globs is modified or deleted;
   files the task creates do not trigger it; the reviewer checks the globs for omissions.
3. `approved_at` requires a timezone offset. `start --loop` refuses when a ledger already exists.
4. The live `PAUSE` flag lives in the driver records directory (outside the worktree), set by `python tools/loop.py pause`.
5. A new run (after re-approval) inherits `done` from the previous run's driver records only for tasks whose definition
   (`spec`, `files`, `accept`, `deps`, `tier`) is unchanged, whose `Attempt-Id:` commit is on the phase branch, and whose deps also inherit;
   the driver reruns their `accept` before the first launch, and any failure resets that task and its dependents to `todo`.
6. A blocked claim that exhausts `max_attempts` ends as `blocked` (the user decides), not `failed`.
7. Correction to the Safety measurements: on native Windows `codex sandbox` (codex-cli 0.171.0) blocks network only by setting
   `HTTP(S)_PROXY=http://127.0.0.1:9`; raw TCP to `1.1.1.1:443` connects, in both unelevated and elevated modes. Elevated mode also denies
   reads of `~/.ssh` and `~/.codex/auth.json`. User decision: stay strict; loop admission refuses on native Windows; run inside WSL2, Linux or macOS
   (to be verified there before claiming support).
