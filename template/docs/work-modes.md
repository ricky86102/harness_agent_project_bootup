# Work Modes

## Current State

Owner of the phase / runtime split and the engineering rules for phases and fixes.
`tools/phase.py`, `tools/runs.py`, `tools/git_guard.py` (git hooks) and `tools/agent_guard.py` (Claude Code hook) enforce the mechanical parts.

### Classify First

- **Phase**: the user explicitly advances the project: pipeline, capability, structure, rules or docs.
  - Short-video example: improve the editing workflow, add subtitle generation.
- **Runtime**: the user wants routine output from the pipeline as it is. Short-video example: produce one video.
- **Question**: the user wants an answer, research or a review. Read what you need and reply; start no phase, fix or run.
- **Fix**: a small correction, such as a typo or a contained bug, that leaves direction, rules and public interfaces alone.
- Inside an open phase, make a correction the phase needs in the phase itself.
- Ambiguous: take the likeliest mode, say which and continue; ask only before advancing the roadmap.
- Runtime that needs a pipeline change: ask. Never turn runtime into phase work silently.

### Phase

1. `python tools/phase.py start <slug>` creates `phase/<N>-<slug>` in a sibling worktree; N is the roadmap `Current Phase`. One phase at a time.
2. Work only in that worktree; commit freely.
3. If the main branch moved, run `git merge <main>` in the worktree and re-verify.
4. Do the [Planning Policy](exec-plans/README.md) handoff, then `python tools/phase.py finish "<summary>"`.
5. `finish` runs `tools/verify.py` and the completed plan's `Acceptance:` commands, squash-merges as one commit `phase(<N>): <summary>`, and removes the worktree and branch.
6. `verify.py` skips the harness's own tests while harness files match the main branch; `--all` runs them.

### Fix

1. `python tools/phase.py start <slug> --fix` creates `fix/<slug>` in a sibling worktree. One fix at a time; it may run beside a phase.
2. Follow the Engineering Rules, commit, then run `python tools/phase.py finish "<summary>" --fix`.
3. `finish` verifies and squash-merges as `fix: <summary>`. It refuses changes to rules, plans, policies and harness tools.
4. `FIX_PROTECTED` in `tools/git_guard.py` lists those paths; the hooks apply it to every `fix:` commit on main.

- A fix never advances the roadmap. If it grows into a design decision or a new capability, stop and ask for a phase.
- A fix moves the main branch, so an open phase merges it before its own `finish`.

### Engineering Rules

These rules apply to phases and fixes.

- Keep changes within the task and its required handoff; report material problems outside it instead of fixing them.
- Cover a bug fix with a regression test that fails before the fix and passes after it, when practical.
- Add a shim, alias or fallback only for a consumer, data format or rollout you can name.
- When replacing code, remove the old path once no consumer, persisted data, supported upgrade, rollout or recovery step needs it.
- Keep the project's runtime, package manager and build tools; replacing one needs the user's approval.
- Before adding a dependency, check whether existing code or packages meet the need, then assess its maintenance risk.
- Retry a failed check only to investigate its cause, verify a fix or perform required verification.
- Report an unexplained failure even if a later run passes.
- If a limit or check cannot be met without dropping required content or weakening it, stop. Never work around it.
- Report that limit, the measured value, the remedies tried and the decision needed.
- Use a CI result as proof only if that run tested the delivered content.
- Update affected documentation in the same phase as the behavior change.

### Runtime

- Records live on the orphan `runs` branch, checked out as the `runs/` worktree (ignored by main).
- Sync: `git pull --ff-only` in the main worktree, `git pull --rebase` in `runs/`.
- Run the pipeline from the main worktree into `runs/<id>/`; large media stays untracked.
- `python tools/runs.py record <id> "<summary>"` stamps `run.json` with the pipeline commit and commits only that folder on `runs`.
- Once `origin` exists, `setup` adds push refspecs for main and `runs` to any existing ones; a plain `git push` sends them all.
- Before an approved push, check that the approval covers the remote and every outgoing ref.

### Enforcement

- Main branch: only squash commits `phase(<N>): <summary>` or `fix: <summary>` (subject at most 72 characters, body at most 5 lines); no merge commits.
- No branch except `runs` may stage `runs/`; pre-push refuses shared history between main and `runs`.
- `setup` refuses to disable existing Git hooks. Only the user may approve `--replace-hooks`.
- Hooks are guardrails; for hard enforcement protect the main branch on the server (squash only, linear history).

## Records

