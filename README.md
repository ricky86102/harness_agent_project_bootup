# Agent Harness Project Bootup

> An automated, zero-dependency, vendor-agnostic bootstrap toolkit that instantly scaffolds a production-grade **Agentic Development Harness** into any software repository.

Supports **OpenAI Codex**, **Claude Code**, **Cursor**, **GitHub Copilot**, **Windsurf**, and **Antigravity**.

---

## Quick Start

Prerequisite: Python 3.11+ for bootstrap and full verification.

### 1. Initialize in a New Project

Call `bootstrap_harness.py` by its path in the toolkit checkout; it reads `template/` next to itself:

```bash
mkdir my-new-project
cd my-new-project
git init

# Run the bootstrap script from the toolkit checkout
python /path/to/harness_agent_project_bootup/bootstrap_harness.py "MyCoolApp"
```

The script will:
1. Scaffold all files and directory trees.
2. In a repository with history, record `harness.baseline` so older commits are exempt from the pre-push rules, then run `python tools/runs.py setup`: absolute hooks path, protected main branch (`harness.mainBranch`, the current branch), orphan `runs` branch and `runs/` worktree, and push refspecs once `origin` exists.

It runs no checks or tests. To verify the generated harness, run `python tools/verify.py`; its regression tests take a while.

Commit the scaffold on the main branch (the commit that adds the harness is exempt from the phase-only rule; in a repository with history, title it `phase(1): <summary>`), then start the first phase with `python tools/phase.py start <slug>`. After adding a remote, rerun `python tools/runs.py setup` and push with `git push -u origin <main> runs`. On a fresh clone, run `python tools/runs.py setup` once.

#### Existing repository

Preview first; `--check` writes nothing and exits non-zero when something blocks the installation:

```bash
python /path/to/harness_agent_project_bootup/bootstrap_harness.py "MyCoolApp" --check
```

- Existing files are kept. The preview lists those that differ from the template and every document that still fails the checks.
- Existing Markdown under `docs/` keeps its own format: the first installation lists it in `docs/ungoverned.txt`.
- The installation stops before its first write if it would disable existing Git hooks. Call them from `.githooks/`, or accept the loss with `--replace-hooks`.
- `--profile neutral` ships an architecture for a CLI, library or service, without UI or animation layers. The default is `app`.

### 2. Instruct Your AI Agent

You can now immediately instruct Codex, Cursor, Claude, or Copilot:

> *"I have initialized the repository with AGENTS.md and ARCHITECTURE.md. Please read AGENTS.md, review the roadmap in docs/exec-plans/roadmap.md, initialize the active plan in docs/exec-plans/active/ for the current phase, and begin implementation."*

---

## Daily Verification Commands

- **Run all checks** (add your own tests to `PRODUCT_CHECKS` in `tools/verify.py`; until then it reports product tests as not configured; `--all` adds the harness's own tests when harness files are unchanged):
  ```bash
  python tools/verify.py
  ```
- **Check architectural boundaries**:
  ```bash
  python tools/check_architecture.py
  ```
- **Check documentation budget & planning invariants**:
  ```bash
  python tools/check_docs.py
  ```
- **Auto-rotate documentation history when logs exceed 5 entries**:
  ```bash
  python tools/check_docs.py --fix
  ```
- **Runtime records**:
  ```bash
  python tools/runs.py setup
  python tools/runs.py record 0047_the-raven "accept episode"
  python tools/runs.py status
  ```
- **Current state** (read-only; `--json` for scripts):
  ```bash
  python tools/harness.py status
  ```
- **Small correction outside the roadmap**:
  ```bash
  python tools/phase.py start fix-typo --fix
  python tools/phase.py finish "correct the export label" --fix
  ```
- **Phase workflow**:
  ```bash
  python tools/phase.py start subtitle-pipeline
  python tools/phase.py status
  python tools/phase.py finish "add subtitle pipeline"
  ```
- **Unattended run** (paste the line into Claude Code, or send it to Codex in Persistent mode):
  ```bash
  python tools/goal.py --turns 30
  python tools/goal.py --host codex --hours 8
  ```
- **Loop phase** (from the main worktree):
  ```bash
  python tools/phase.py start subtitle-pipeline --loop
  python tools/loop.py plan --phase ../my-project.worktrees/phase-2-subtitle-pipeline
  python tools/loop.py adopt --phase ../my-project.worktrees/phase-2-subtitle-pipeline <plan_id>
  python tools/loop.py approve --by alice
  python tools/loop.py run --phase ../my-project.worktrees/phase-2-subtitle-pipeline
  python tools/loop.py status
  python tools/loop.py pause
  python tools/loop.py steer <task> "<hint>" --by alice
  python tools/loop.py unpause
  python tools/loop.py resume --phase ../my-project.worktrees/phase-2-subtitle-pipeline
  python tools/loop.py report
  ```

---

## Background & Philosophy

This project is inspired by OpenAI's seminal engineering post:  
📖 **[Harness engineering: leveraging Codex in an agent-first world](https://openai.com/index/harness-engineering/)**

In an agent-first software engineering paradigm, the primary bottleneck is rarely model capability; it is the **harness**—the environment, constraints, and feedback loops surrounding the agent. As OpenAI's team discovered while building large-scale software without human-written code:
- Engineering shifts from writing line-by-line syntax to **designing legible environments, enforcing boundaries, and building automated verifiers**.
- Knowledge that is not committed to the repository and mechanically verifiable is effectively invisible to the agent.
- High agent throughput causes catastrophic documentation rot, context pollution, and architectural drift unless strictly governed.

### What We Added: Battle-Tested Practical Innovations

While OpenAI outlined the macro principles of harness engineering, this toolkit operationalizes those concepts into concrete, executable code by blending extensive real-world pair-programming experience:

1. **Mathematical Context Budget & Anti-Rot Engine (`check_docs.py`)**:
   - Instead of letting documentation grow indefinitely, we impose strict mathematical character budgets (e.g., `AGENTS.md` $\le$ 7,000 chars, `ARCHITECTURE.md` $\le$ 6,000 chars, total must-read budget $\le$ 17,000 chars, roughly 4,800 tokens). The must-read budget counts only the active plan's title and `## Current State`; its `## Records` (work logs, attempts, evidence) are read on demand, so a long phase cannot crowd out the entrypoint. Policies such as Autonomous Mode and Loop Mode are not must-read: AGENTS routes to them only when their trigger fires, and the planning skills link them. A toolkit test (`tests/test_template_headroom.py`) keeps the shipped template at most 70% full for AGENTS, ARCHITECTURE and required reading, so a new project has room for its own rules. Policies have no headroom target: in-place edits, record rotation, style warnings and the document review keep them terse.
   - Every document adheres to a normalized two-section format: `# Title` $\rightarrow$ `## Current State` (rewritten in place; max 8,000 chars for owning policies, a runaway guard since they load only when triggered, 3,000 for the active plan, 2,000 for other docs) $\rightarrow$ `## Records` (max 5 entries).
   - **Terse Writing Rules**: `AGENTS.md` carries an always-on rule; `docs/documentation-policy.md` owns the details. `check_docs.py` warns about, but never blocks:
     - lines over 200 characters (one fact per line; fenced code exempt);
     - filler phrases from its `FILLER` list, such as "please note" or "in order to" (inline code exempt);
     - any normalized line of 80+ characters repeated in a second document (state a rule once, link elsewhere).
   - Structure, links, planning rules and total budgets still fail the check. Rules a checker cannot judge (imperative voice, edit in place, no appended notes) stay in the policy as text.
   - **Automated Historical Rotation**: When a document accumulates more than 5 logs, `python tools/check_docs.py --fix` automatically rotates older entries into `docs/archive/` while rewriting relative markdown links. The agent's working context stays permanently bounded and immune to token bloat.
   - **AGENTS.md as a Map, Not an Encyclopedia**: Following OpenAI's progressive-disclosure guidance, `AGENTS.md` holds only always-on rules (precedence, hard permission gates, paused-plan authorization, evidence honesty, approval for pushes and external data, secrets, protection of unrelated work, commit gate), commands, and a **reading-trigger table**. Each detailed rule set has exactly one owning policy, read only when its trigger fires:
     - planning and roadmap work: `docs/exec-plans/README.md` (Planning Policy);
     - editing `docs/`: `docs/documentation-policy.md`;
     - autonomous work: `docs/autonomous-mode.md` plus the Planning Policy;
     - any request that changes files (phase or runtime): `docs/work-modes.md`, which also owns the engineering rules for phase work (scope, regression tests, compatibility paths, dependencies, reruns, CI evidence, limits that cannot be met).
   - New rules go into their owning policy, so the entrypoint stays small. `check_docs.py` fails if a policy file is missing or `AGENTS.md` does not route to it.

2. **Strategic Roadmap & Active Plan Duality (`docs/exec-plans/`)**:
   - Solves task sprawl, context pollution, and architectural drift by strictly separating long-term product vision from immediate tactical execution:
     - **Single Strategic Truth (`docs/exec-plans/roadmap.md`)**: The only project-wide plan defining goals, ordered phases with status, and approved direction. Its Current State declares the machine-readable marker `Current Phase: <N>`. Only the user approves changes to goal, phases or direction; updating phase status and `Current Phase` during an approved handoff is routine.
     - **Single Active Plan Invariant (`docs/exec-plans/active/`)**: Holds **at most one** active plan (nested subdirectories included) corresponding to the roadmap's `Current Phase`. The plan opens with `Status:`, `Next Step:`, `Blockers:`, and `Roadmap: Phase <N>`, detailing tasks, acceptance criteria (commands and thresholds), and attempt budget.
     - **Single Squash-Commit Phase Handoff**: Once a phase passes acceptance, verification evidence is recorded, the plan moves to `completed/`, the roadmap phase status and `Current Phase` marker are updated, and the next phase is scaffolded in `active/`. `tools/phase.py finish` then lands the whole phase on the main branch as one commit (see item 8).
     - **Automated Planning Enforcement**: `tools/check_docs.py` mechanically checks for the roadmap and enforces the single active plan limit. It reads only the `## Current State` sections, so stale `## Records` history cannot satisfy a check, and it fails closed when a document is malformed. It verifies that:
       - the plan's opening lines declare `Roadmap: Phase <N>`;
       - `<N>` equals the roadmap's `Current Phase: <N>`, so a completed phase cannot hold the active plan;
       - the roadmap's Phase `<N>` line links to the active plan.
     - **Initialization Exit Status**: `bootstrap_harness.py` exits non-zero when the installation is blocked or Git setup fails, so scripted setups detect an incomplete scaffold.
     - **Clear Precedence Hierarchy**: Explicit User Instruction > Roadmap > Active Plan.

3. **Git Index-Level Mechanical Enforcement (`--staged` Pre-Commit Guard)**:
   - Rules in text are frequently ignored by LLMs; automated gates are not.
   - The `.githooks/pre-commit` hook does not merely inspect the dirty working tree; it inspects Git index blobs directly (`git cat-file --batch`), preventing agents from bypassing checks with unstaged fixes.

4. **Universal Multi-Agent Alignment (Vendor-Agnostic Single Source of Truth)**:
   - `AGENTS.md` is the universal core configuration.
   - Thin pointers ensure compatibility across all leading agent platforms:
     - **OpenAI Codex**: Native `AGENTS.md`, `.codex/agents/*.toml` role definitions, and `.agents/skills/` discovery.
     - **Generic Agent**: Shared guidance in `AGENTS.md`.
     - **Cursor IDE**: `.cursorrules` pointing to `AGENTS.md`.
     - **GitHub Copilot**: `.github/copilot-instructions.md` pointing to `AGENTS.md`.
     - **Claude Code**: `CLAUDE.md` (`@AGENTS.md`) + `.claude/settings.json` PreToolUse hook.
     - **Antigravity / Gemini**: Direct ingestion of `AGENTS.md`.

5. **Autonomous Mode, `/goal` & Persistent Mode Guardrails**:
   - Solves the common failure modes of long-running, unattended agent loops (premature halting, infinite loops, moving goalposts, or destructive mutations).
   - Rules in `docs/autonomous-mode.md` include: continuous execution (stop only for a gate, a blocker or a spent budget), an attempt budget (default 3 approaches), a log of each change of approach in the active plan's Records, a visible note when an approach fails, and writing `Status`/`Blockers` back into the plan when stopping short. The run ends when the session model's acceptance passes and the evidence is committed. The handoff and `phase.py finish` wait for the user's approval, so nothing merges unattended; the next phase needs its own approval.
   - Hard permission gates stay in `AGENTS.md` so they are always visible: no changes to the roadmap goal, phases or direction, no weakened acceptance criteria, no changes to core invariants, no deleted evidence, no exceeded iteration budget.
   - Scope: unattended work **without** a loop ledger (`/goal`, Codex Persistent mode, batch runs). With a ledger, Loop Mode (item 12) replaces the exploration budget, approach log and failure notes with ledger budgets, approval and `status`/`report`.
   - **Plan, then trigger**: the `goal-plan` skill (Claude and Codex) walks the user through the phase plan, `Acceptance:` commands and budget before anything runs; the agent never decides scope, acceptance or budget alone. Claude Code's `/goal` evaluator is a small model that reads only the transcript; it never runs commands or reads this policy. So `python tools/goal.py` builds the condition from the active plan's ``Acceptance: `<command>` `` lines and `Attempt Budget: <N>`, adds `python tools/verify.py`, names the policy and approach log, and sets failure stops (approach budget, hard gate, `--turns` limit). `--host codex` prints the same facts as a plain objective with an optional `--hours` limit. These limits are instructions to the model; nothing enforces them. It refuses a plan with blockers, `awaiting user` status, no acceptance command, or a loop ledger.

6. **Executable Architectural Boundary Checking (`check_architecture.py`)**:
   - Scans `src/core/` for I/O, OS, process, network, persistence or UI dependencies, and for imports of other layers (only `src/data`, `src/schema` and `src/models` are shared), and `src/ui/` for hardcoded screen positions. An absolute position without a fixed offset, such as a full overlay, is a `[REVIEW]` signal, not a failure.
   - Names what it scanned. An empty source tree or an unsupported language is reported as a gap, never as a clean scan.
   - Python is checked through its AST (imports and calls such as `open()`); JS/TS, Vue, Svelte, Go, Rust, GDScript and CSS through a comment- and string-aware scanner. Prose in comments or strings that mentions `http.` or `window.` does not fail the build, while `obj.window` property access is not mistaken for the global.
   - Reports `path:line: message`, fails closed on unparsable Python, and is covered by `tools/test_check_architecture.py`. Documentation checks run separately, so the pre-commit hook no longer checks docs twice.

7. **Zero External Dependencies**:
   - Bootstrap and full verification use Python 3.11+ standard library, including `tomllib` for Codex configuration tests. No `pip install` required.

8. **Phase vs Runtime Work Modes (`docs/work-modes.md`)**:
   - Every request is classified first. **Question**: an answer, research or a review; it changes nothing and starts no workflow. **Fix**: a small correction in its own worktree, squash-merged as `fix: <summary>` without a roadmap handoff; it cannot change rules, plans, policies or harness tools, and may run beside a phase. **Phase**: the user explicitly advances the project (for a short-video project: improve the editing workflow, add subtitle generation). **Runtime**: the user wants routine output from the current pipeline (produce one video). For an ambiguous request the agent takes the likeliest mode and says which; it asks before advancing the roadmap.
   - **Phase work runs in its own git worktree.** `python tools/phase.py start <slug>` creates `phase/<N>-<slug>` in a sibling directory (`<repo>.worktrees/`), where N is the roadmap `Current Phase`; one phase at a time. Commits there are free-form.
   - `python tools/phase.py finish "<summary>"` refuses unless the phase worktree is clean, the main branch has not moved (otherwise merge it into the phase first), and the roadmap handoff is done. It then runs `tools/verify.py` (without the harness's own tests while harness files match the main branch) and the completed plan's `Acceptance:` commands in the worktree; a failure, a command lost in the handoff, or a branch or worktree that changed meanwhile merges nothing. Otherwise it squash-merges, commits `phase(<N>): <summary>`, and removes the worktree and branch. The main branch history stays one commit per phase or fix. Acceptance criteria without a command are listed as manual: `finish` cannot check them.
   - **Runtime records live on an orphan `runs` branch**, checked out as the `runs/` worktree inside the main worktree (the main branch ignores `runs/`). The two branches share no history, so main-branch updates never require a rebase of `runs`, and daily records never touch the main history.
     - `python tools/runs.py setup` (run by bootstrap, and on every fresh clone) is idempotent and refuses to disable existing Git hooks unless `--replace-hooks` is given: it points `core.hooksPath` at the main worktree's absolute `.githooks/` so the hooks also run in phase and runs worktrees, records `harness.mainBranch`, creates the orphan `runs` branch (seeded with a media-ignoring `.gitignore`) or tracks `origin/runs`, adds the `runs/` worktree, and adds `remote.origin.push` refspecs so one `git push` sends both branches.
     - `python tools/runs.py record <id> "<summary>"` stamps `runs/<id>/run.json` with the pipeline commit (`pipeline`, `pipeline_dirty`, `recorded_at`) while keeping fields the pipeline wrote, then commits `run(<id>): <summary>` on `runs`. `status` shows uncommitted and unpushed records.
     - Daily flow: `git pull --ff-only` in the main worktree and `git pull --rebase` in `runs/`; run the pipeline into `runs/<id>/`; `record`; `git push` once the user approves it.
   - **Enforcement** (`tools/git_guard.py`, wired as git hooks):
     - `pre-commit`: the main branch accepts only a phase or fix squash merge in progress (or the commit that adds the harness), then runs docs and architecture checks; no branch except `runs` may stage `runs/`; phase and runs branches commit freely.
     - `commit-msg`: main-branch subject `phase(<N>): <summary>` or `fix: <summary>` at most 72 characters, body at most 5 lines (trailers allowed), so git's verbose default squash message is rejected. A `fix:` commit may not touch the paths in `FIX_PROTECTED` (rules, plans, policies, hooks and harness tools); `pre-push` checks this again.
     - `pre-merge-commit`: no merge commits on the main branch.
     - `pre-push`: catches what local hooks cannot see, such as a fast-forward merge of a phase branch: merge commits and commits that are neither a phase nor a fix are refused on the main branch, and so is any shared history between the main and `runs` branches. History before bootstrap (`harness.baseline`) is exempt. If the remote main branch has commits that are missing locally, it asks for `git fetch` first.
     - `tools/agent_guard.py` (Claude Code PreToolUse hook) blocks `--no-verify`, `git commit -n`, `core.hooksPath` changes, `update-ref`, force pushes, `--allow-unrelated-histories`, double-force `git clean`, switching branches inside the `runs/` worktree, and non-squash `git merge` on the main branch. It splits commands into words first, so commit messages, searches and read-only queries that mention these are allowed.
   - **Limits**: local hooks are guardrails, not security; anyone with shell access can still bypass them. For hard enforcement, protect the main branch on the server (squash merge only, linear history, required checks).

---

9. **LLM Document Review (`tools/doc_review.py`, run by pre-commit)**:
   - A small model judges only the cleanliness of staged changes to `AGENTS.md`, `ARCHITECTURE.md` and `docs/` (archive, roadmap and plans excluded). Its findings are advice. Commits without document changes cost nothing.
   - **Engines**: Claude Haiku (`claude -p`) or Codex `gpt-6-luna` (`codex exec`). `git config harness.reviewer claude|codex` forces one; otherwise the committing agent is detected (`CLAUDECODE` / `CODEX_*`), then the first CLI found. Models: `harness.reviewerClaudeModel`, `harness.reviewerCodexModel`.
   - **Scope is enforced, not requested**: the hook builds the diff from `check_docs.is_document()` paths only and pipes it on stdin. The CLI runs in an empty temporary directory with no tools (Claude) or a read-only sandbox (Codex), without user or project settings. Replies naming any other file are rejected.
   - **Nothing goes stale**: the prompt file holds only the frame. The rubric is the Current State of `docs/documentation-policy.md` at HEAD, so editing the policy edits the reviewer, and a commit cannot loosen the rules it is judged by. Owners come from the `AGENTS.md` trigger table and `check_docs.POLICIES`. A regression test fails if policy rules are copied into the frame.
   - **Output**: one JSON object (`verdict`, `issues[file,line,problem,fix]`); findings, an unusable reply or a diff over 30,000 characters (not reviewed) are reported and the commit goes through.
   - **Cost control**: approved document contents are cached by blob in the shared git directory, so a phase squash merge does not re-review content already approved in its worktree. The first scaffold commit is not reviewed.
   - **Outages** (CLI missing, logged out, timeout) also warn and allow the commit. `git config harness.reviewStrict true` makes findings and outages block. `tools/agent_guard.py` blocks agents from changing `harness.review*` settings.
   - The deterministic `check_docs.py` rules stay the primary gate; the model only judges what they cannot (vague, misplaced, stale or appended text). Prompt injection inside a diff is mitigated (data fences, no tools, JSON-only reply), not eliminated.

10. **Model Routing and Step Budgets (`docs/model-routing.md`)**:
    - The session model owns architecture, plans and acceptance, and never delegates them. Acceptance means rerunning verification and reading the diff; a subagent report is a claim.
    - **Tier guide, first match wins** (advice, not enforced): read-only search goes to `researcher`; core, invariants, schemas, migrations, security, design trade-offs or hard-to-undo work goes to `implementer-core`; fully specified work with an acceptance command goes to `implementer-spec`; anything else goes to `implementer-core`. Escalation is defined once in the shared policy.
    - **Host mapping**: `docs/hosts/README.md` routes to only the active host's policy. Claude and Codex each map shared roles to their actual agents. New hosts extend that index and the required-policy registry without adding an AGENTS trigger.
    - **The model is fixed by the agent definition** (`.claude/agents/*.md`: `model`, `effort`, `maxTurns`, and for Haiku a read-only `tools` list).
    - **Built-in agents** (`Explore`, `Plan`, `claude-code-guide`, `general-purpose`) pin no model and may inherit the expensive session model, so `.claude/agent-budgets.json` suggests models for them. They get the same budgets and warnings. Unlisted types, such as `fork` or plugin agents, run without a budget.
    - **Step budgets against thinking loops**: every subagent tool call is counted per `agent_id` against `.claude/agent-budgets.json`. Near the budget, on an identical call repeated with no change in between, or on a long read-only streak in an implementer, the agent gets a warning. Only a runaway is blocked, at `hard_stop` times the budget; it then reports `Status / Tried / Evidence / Hypothesis / Next`. `maxTurns` is the backstop; `effort` caps pure reasoning, which hooks cannot see.
    - **After a report**, the session model continues an agent that is on track, starts a fresh one with the report as handoff, narrows the scope, or takes over. Listed roles cannot delegate further.
    - Thresholds live in each host's JSON file; regression tests reject threshold literals in the shared and host policies. Host policies distinguish mechanical enforcement from behavioral instructions.

11. **Codex Roles and Tool Defaults (`docs/hosts/codex.md`)**:
    - `.codex/agents/*.toml` maps shared tiers to Terra investigation, Sol specified implementation and Astra complex implementation, with explicit model and effort settings.
    - `.codex/agent-budgets.json` lists custom and built-in agents, suggested built-in models and step budgets. `tools/test_codex_config.py` checks these mappings against the definitions.
    - Codex budgets and read-only restrictions are behavioral instructions; no Codex tool hook is installed. Shared Git hooks enforce commits and pushes.
    - `.agents/skills/` exposes document review, session `handoff` and the `goal-plan` / `loop-plan` planning skills. Skills and MCP tools retain task authorization and host permission requirements; no blanket approval or MCP server is added.
    - Bootstrap preserves existing configuration. Merge defaults explicitly when adopting them in an existing project, and use a trusted project with a client that supports custom agents.
    - Configuration references: [custom agents](https://learn.chatgpt.com/docs/agent-configuration/subagents), [config reference](https://learn.chatgpt.com/docs/config-file/config-reference), and [skill discovery](https://learn.chatgpt.com/docs/build-skills).

12. **Loop Mode: Unattended Multi-Hour Phases (`docs/loop-mode.md`, `tools/loop.py`)**:
    - One user-approved phase runs unattended from a task ledger (`active/<plan-stem>/tasks.json`). The next phase needs its own approval.
    - **Planning**: the `loop-plan` skill (Claude and Codex) drives these steps and discusses the phase plan with the user before the planner runs; only the user's explicit word approves. `python tools/phase.py start <slug> --loop` scaffolds the worktree and ledger. `python tools/loop.py plan` has a fresh `loop-planner` draft a candidate and a read-only `loop-reviewer` critique it, for up to 3 rounds. The session model adopts the reviewed revision (`adopt`), and `approve --by <name>` binds the exact plan and ledger hashes. Any later change needs fresh approval and a new run. `tools/check_loop_plan.py` validates ledgers and approvals in pre-commit and `verify.py`.
    - **Driver**: `python tools/loop.py run|resume --phase <worktree>` runs from the main worktree, never from the phase worktree. Each attempt launches one fresh worker for one task with a capped slice prompt. The worker returns JSON (`loop_result.schema.json`: claim, evidence, `hypothesis`, `ruled_out`). Only the driver commits, with an `Attempt-Id:` trailer, and only after the task's `accept` command passes. A failed attempt is rolled back to its base commit and its evidence is kept.
    - **Records** live outside the worktree in `<git-common-dir>/harness-loop/<run-id>/` (`state.json`, `log.jsonl`, `evidence/`), so workers cannot edit them. A crash or restart resumes from these records; a renewed run inherits done tasks whose `accept` still passes.
    - **Isolation is mandatory**: workers and driver commands run in an OS sandbox (`.claude/loop-settings.json`, `codex sandbox`, `tools/loop_sandbox.py`) without network access. A failed self-test refuses the run. Protected paths are probed or classified after every worker and command. A staged secret scan (`tools/loop_secrets.py`) rolls back and pauses.
    - **Long-chain memory**: later slices carry the task's dead ends (`ruled_out`, kept across attempts and runs) and same-file lessons from other tasks. When a failure produces the same output as the previous attempt (noise masked), the next attempt escalates to `implementer-core`.
    - **Human steering**: `pause`, `status`, then `steer <task> "<note>" --by <name>` on a stopped run adds a hint to that task's next slices. A note never widens files, gates or `accept`. `unpause` and `resume` continue.
    - **Gates and breakers**: crossing a hard gate pauses for the user. An unsupported block gets one fresh retry; the same gate claimed again pauses. `consecutive_failures` is the only hard breaker. Budgets cap active hours, launches and per-launch time. Checkpoints rerun registered commands and every done task's `accept` after every N done tasks.
    - **End states**: `awaiting acceptance`, `paused` or `incomplete`. With `checkpoints.final_review`, `loop-reviewer` reviews the cumulative diff before acceptance; its verdict is reported and never pauses the run. `python tools/loop.py report` gives outcomes and evidence without diffs: per-task summaries, artifacts and `accept` excerpts, checkpoint results, blocks with gate and question, failures, active and wait time, and laziness signals (false `done`, idle stops, blocked and done rates per active hour). The session model reruns acceptance and `verify.py` before the phase handoff.

---

## Repository Files

- **[`bootstrap_harness.py`](bootstrap_harness.py)**: The generator. It previews (`--check`) or copies `template/`, with a profile from `profiles/`, into the current directory and sets up git. It runs no checks.
- **[`tests/`](tests/)**: Toolkit-only entrypoint regression tests. Run `python -m unittest discover -s tests -p "test_*.py"` from this checkout.
- **[`template/`](template/)**: Every generated file, maintained as ordinary files at its generated path. Edit, lint and test them directly.
  - A trailing `.tmpl` is stripped on generation (`AGENTS.md.tmpl`, `CLAUDE.md.tmpl`, `.gitignore.tmpl`), so these files do not act on this toolkit repository itself.
  - Test the templates in place: `python -m unittest discover -s template/tools -p "test_*.py"`.
- **[`README.md`](README.md)**: Architectural documentation, operational philosophy, and usage instructions.

---

## Generated Directory Blueprint

Running `bootstrap_harness.py` creates the following battle-tested repository structure:

```text
my-project/
├── AGENTS.md                  # Unified AI entrypoint: a map (always-on rules, reading triggers, commands)
├── ARCHITECTURE.md            # Dependency direction, ownership model, invariants
├── CLAUDE.md                  # Points to @AGENTS.md
├── .cursorrules               # Points to AGENTS.md for Cursor / Codex
├── .github/
│   └── copilot-instructions.md# Points to AGENTS.md for Copilot / Codex
├── .gitignore                 # Ignores /runs/ (the runs branch worktree)
├── .claude/
│   ├── settings.json          # Claude Code hooks: agent_guard (shell), agent_budget (every tool)
│   ├── agent-budgets.json     # Tool-call budgets and stuck-signal thresholds per tier agent
│   ├── loop-settings.json     # Pinned sandbox settings for loop workers (no network)
│   ├── agents/                # implementer-opus, implementer-sonnet, researcher-haiku, loop-planner, loop-reviewer
│   └── skills/                # doc-review, handoff, goal-plan, loop-plan (plan unattended runs with the user)
├── .codex/
│   ├── config.toml            # Concurrent subagent limit; preserves host model and permissions
│   ├── agent-budgets.json     # Codex roles and behavioral step budgets
│   └── agents/               # researcher-terra, implementer-sol, implementer-astra, loop-planner, loop-reviewer (TOML)
├── .agents/skills/            # Codex skills: doc-review, handoff, goal-plan, loop-plan
├── .githooks/
│   ├── pre-commit             # Main branch: phase or fix squash only; docs & architecture checks; LLM document review
│   ├── commit-msg             # Main branch: concise "phase(<N>): ..." or "fix: ..." messages
│   ├── pre-merge-commit       # Main branch: no merge commits
│   └── pre-push               # Main branch: refuse merge / non-conforming commits
├── tools/
│   ├── check_docs.py          # Enforces doc budget, planning rules & auto-rotates old logs
│   ├── check_architecture.py  # AST / comment-aware checker for core purity, core imports & UI offsets; states coverage
│   ├── git_guard.py           # Git hook logic for the phase / runtime workflow
│   ├── harness.py             # Read-only status: Git, phase, plan, loop, last verification (--json)
│   ├── phase.py               # start [--loop | --fix] / status / finish a phase worktree (verify, acceptance, squash merge)
│   ├── goal.py                # Builds the unattended start line from the active plan
│   ├── check_loop_plan.py     # Loop ledger and approval validation
│   ├── loop.py                # Loop driver: plan / adopt / approve / run / resume / status / report / pause / unpause / steer
│   ├── loop_hosts.py          # Role resolution and fresh Claude / Codex worker launches
│   ├── loop_planning.py       # loop-planner / loop-reviewer planning rounds
│   ├── loop_process.py        # Process-tree supervision, timeouts, PAUSE
│   ├── loop_records.py        # Run records, approval hashes, change classification, rollback
│   ├── loop_sandbox.py        # Codex sandbox runner and self-test
│   ├── loop_secrets.py        # Secret scan of staged additions
│   ├── loop_result.schema.json# Worker reply schema
│   ├── runs.py                # setup / record / status for the orphan runs branch worktree
│   ├── agent_guard.py         # Claude Code guard against hook bypass and non-squash merges
│   ├── doc_review.py          # LLM cleanliness review of staged document diffs (pre-commit)
│   ├── agent_budget.py        # Subagent step budgets and repeat warnings (Claude Code hooks)
│   ├── doc_review_prompt.md   # Reviewer frame only: role, data boundaries, JSON reply shape
│   ├── test_check_docs.py     # Regression tests for documentation guard & planning rules
│   ├── test_check_architecture.py # Regression tests for the architecture checker
│   ├── test_git_guard.py      # Regression tests for the workflow guards
│   ├── test_doc_review.py     # Regression tests for the document reviewer (fake CLI)
│   ├── test_agent_budget.py   # Regression tests for model routing and step budgets
│   ├── test_codex_config.py   # Codex definition, budget file and built-in model consistency
│   ├── test_goal.py           # Start line per host and plan readiness checks
│   ├── test_phase.py          # phase.py finish: acceptance commands gate the merge; fixes
│   ├── test_harness.py        # status changes nothing and never calls an old verification current
│   ├── test_verify.py         # verify.py reports product tests that are not configured
│   ├── test_skills.py         # Skills: both hosts, policy links, no copied rules
│   ├── test_loop*.py, test_check_loop_plan.py # Loop driver, hosts, planning, safety and ledger tests (no model calls)
│   └── verify.py              # Runs all checks; register the project's own tests in PRODUCT_CHECKS
├── docs/
│   ├── README.md              # Navigation-only document index (consult on-demand)
│   ├── documentation-policy.md# Owner: two-section structure, budgets, rotation
│   ├── autonomous-mode.md     # Owner: unattended execution rules
│   ├── work-modes.md          # Owner: phase vs runtime, worktree and squash-merge rules
│   ├── model-routing.md       # Owner: model tiers, delegation, step budgets, reports
│   ├── loop-mode.md           # Owner: unattended loop phases, approval, gates, end states
│   ├── hosts/
│   │   ├── README.md         # Host selection and shared skill/MCP authorization defaults
│   │   ├── claude.md         # Claude role mapping and hook enforcement
│   │   └── codex.md          # Codex role mapping, enforcement limits and skill discovery
│   ├── exec-plans/
│   │   ├── README.md          # Owner: Planning Policy (roadmap, active plan, phase handoff)
│   │   ├── roadmap.md         # Single project-wide strategic plan (Current Phase marker, phases, approved direction)
│   │   ├── active/            # At most one active plan (Status / Next Step / Blockers / Roadmap: Phase <N>)
│   │   ├── completed/         # Delivered phases with verification evidence
│   │   └── paused/            # Postponed tasks (do not resume without approval)
│   └── archive/               # Historical records rotated out by check_docs --fix
├── runs/                      # Worktree of the orphan runs branch (runtime records; ignored by main)
├── src/
│   ├── core/                  # Pure deterministic logic (no IO/UI/network/OS)
│   └── ui/                    # Container-managed responsive layout
└── tests/
    └── README.md              # Clear partitioning of test responsibilities
```

---

## License

MIT License. Feel free to adopt, modify, and integrate into any personal or enterprise software project.
