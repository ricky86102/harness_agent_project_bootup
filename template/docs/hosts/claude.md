# Claude Code Policy

## Current State

Owner of Claude role mapping and hook enforcement. Follow [Model Routing](../model-routing.md) for tier selection and escalation.

### Roles

| Shared role | Custom agent | Built-in alternative |
| --- | --- | --- |
| `researcher` | `researcher-haiku` | `Explore`, `claude-code-guide` with `haiku` |
| `implementer-core` | `implementer-opus` | `general-purpose` with `opus` |
| `implementer-spec` | `implementer-sonnet` | `general-purpose` with `sonnet` |
| `loop-planner` | `loop-planner` | — |
| `loop-reviewer` | `loop-reviewer` | — |

- `.claude/agent-budgets.json` owns suggested built-in models and all step thresholds. Unlisted types, such as `fork` or plugin agents, run without a budget.
- `.claude/agents/*.md` pins custom models. Opus defaults to `medium`; pass `effort: high` for rule 3 design trade-offs.
- `Plan` may gather read-only planning input; the session model still writes and decides plans under shared rule 1.

### Unattended Runs

- The user pastes the `python tools/goal.py` line unchanged into a session opened in the phase worktree, in auto mode.
- The `/goal` evaluator reads only the transcript and never runs commands, so show each acceptance command's output.

### Enforcement and Skills

- `tools/agent_budget.py` counts tools per `agent_id` through `.claude/settings.json` hooks.
- Hooks warn near the budget and on repeated calls. They block only nested delegation by a listed role and a runaway at `hard_stop` times its budget.
- Hook counting does not measure pure reasoning; `effort` controls reasoning intensity.
- `tools/agent_guard.py` checks shell commands for Git workflow bypasses; Git hooks also enforce commits and pushes.
- Loop workers require Claude Code 2.1.314+ and a working OS sandbox. Each launch loads its protected paths and records hook denials.
- `.claude/skills/doc-review/` supplies the staged-document review skill.
- `.claude/skills/handoff/` writes or picks up a session handoff on request.
- `.claude/skills/goal-plan/` and `loop-plan/` plan unattended runs with the user before `/goal` or a loop starts.

## Records
