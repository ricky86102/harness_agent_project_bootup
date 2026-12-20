# Codex Policy

## Current State

Owner of Codex role mapping and enforcement. Apply [Model Routing](../model-routing.md).

### Roles and Dispatch

| Shared role | Custom agent | Built-in alternative |
| --- | --- | --- |
| `researcher` | `researcher-terra` | `explorer` |
| `implementer-core` | `implementer-astra` | `worker`, `default` |
| `implementer-spec` | `implementer-sol` | `worker`, `default` |
| `loop-planner` | `loop-planner` | — |
| `loop-reviewer` | `loop-reviewer` | — |

- Definitions in `.codex/agents/*.toml` pin model and effort; `.codex/agent-budgets.json` owns allowed agents, built-in models and budgets.
- Match each built-in's model and effort to its shared role's custom definition.
- If the host exposes only generic spawning, pass the mapped model, effort and role instructions explicitly with a fresh context.
- If the role or model is unavailable, report the limitation and let the session model take over; never silently inherit another model.
- Custom model/effort values take precedence over spawn values; see [official precedence](https://learn.chatgpt.com/docs/agent-configuration/subagents#custom-agents).

### Unattended Runs

- Persistent mode is a session reasoning effort, off by default. It stays on across requests until turned off; classify each one as usual.
- `/persistent` toggles it. The slash menu shows whether the command will enable or disable the mode.
- The user turns the mode on in a session opened in the phase worktree.
- The user then sends the `python tools/goal.py --host codex` output unchanged as a normal message.
- Where the mode is available, `/goal <text>` is sent as plain text and sets no goal.
- Where only Goal mode is available, the user puts `/goal ` in front of the same output.
- An `--hours` limit counts from the start of the run, across turns and resumed sessions. Nothing enforces it mechanically.

### Budgets and Enforcement

- Interactive role budgets are behavioral. The loop launcher selects a read-only sandbox for its advisory roles.
- Loop isolation requires a Codex CLI with working sandbox and MCP controls (validated flags on 0.171.0). Workers and advisors run with network, web search, MCP and goals disabled.
- Never pin the `persistent` effort in `.codex/agents/*.toml`.
- The native Windows sandbox does not block raw network connections, so loop admission refuses there; run loops inside WSL2, Linux or macOS.
- Git hooks still enforce commits and pushes. Claude hook payloads cannot be reused as Codex enforcement without an adapter.
- `agents.enabled` is a documented setting; feature-list output alone does not verify dispatch. Confirm tool availability in the target session.

### Skills

- `.agents/skills/doc-review/` exposes the staged-document reviewer through Codex skill discovery.
- `.agents/skills/handoff/` writes or picks up a session handoff on request.
- `.agents/skills/goal-plan/` and `loop-plan/` plan unattended runs with the user before they start.

## Records
