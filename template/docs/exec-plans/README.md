# Planning Policy

## Current State

Owner of planning rules. `tools/check_docs.py` enforces the mechanical parts.

### Roadmap

- [Roadmap](roadmap.md) is the only project-wide plan: goal, `Current Phase: <N>`, ordered phases with status, approved direction.
- Only the user approves changes to goal, phases or direction. Updating phase status and `Current Phase:` during an approved handoff is routine.

### Active Plan

- `active/` holds at most one plan (subdirectories included), for the roadmap's `Current Phase: <N>`. The roadmap's Phase <N> line links it.
- It opens with `Status:`, `Next Step:`, `Blockers:`, `Roadmap: Phase <N>`.
- Then tasks, acceptance criteria (commands and thresholds) and the attempt budget, detailed enough for an unattended run.
- Put each acceptance command on its own ``Acceptance: `<command>` `` line; `tools/goal.py` and `phase.py finish` read them.
- Text after the command may state the threshold. An `Acceptance:` line without backticks is a manual criterion.
- Commands run from the worktree root in the platform's default shell; keep them portable, rerunnable and free of leftover files.
- For an unattended run without a ledger, also set `Attempt Budget: <N>`.
- Long specs go in linked design docs; tasks and acceptance stay in the plan.
- For a ledger accompanying the plan at `active/<plan-stem>/tasks.json`, see [Loop Mode](../loop-mode.md).

### Acceptance Criteria

- State what the user can observe in the running product or its output, not how the code is built.
- Probe each user-visible criterion with at least two different inputs, so a fixed or stale result fails.
- Add invalid or missing input where it can occur: the failure is visible and earlier output stays intact.
- Tie evidence to this run: the command, its input and the output it produced. A file that already existed proves nothing.
- Record each criterion as pass, fail, blocked or out of scope; only the user puts one out of scope.
- For a manual criterion, record who decided, what they saw and the outcome; `finish` lists these but cannot check them.
- A required criterion that could not run is blocked, and the phase stays unaccepted.

### Phase Handoff (one squash commit on the main branch)

All steps happen in the phase worktree; see [Work Modes](../work-modes.md).

1. Verify acceptance and record the evidence in the plan.
2. Move the plan to `completed/`, with its `<plan-stem>/` ledger folder if it has one, and keep its `Acceptance:` lines.
3. Update the phase status and `Current Phase:` in the roadmap.
4. Write the next phase in full into `active/`, or `Status: awaiting user` with the open decisions if its direction is not approved.
5. Commit, then run `python tools/phase.py finish "<summary>"`. It refuses while the roadmap still names this phase.
6. `finish` runs the completed plan's `Acceptance:` commands and merges nothing if one fails or the handoff lost one.

### Other Folders

- `completed/`: finished phases with their evidence.
- `paused/`: postponed by the user; never resume without authorization.

## Records

