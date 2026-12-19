# Harness design review from the agent's perspective

**Research handoff · 2026-12-19 · Discussion only**

A small task should be cheap to start. A passed check should describe exactly what it covered. An existing project should be able to try the harness without surrendering control of its Git settings, documentation or architecture.

The first change worth testing is a shared roadmap parser. A roadmap passed the document checker yet failed the phase reader on the same input. The next priority is a disposable-repository test for onboarding a project with history. Both can improve reliability without adding another workflow.

## Scope and pickup

The [companion report](agent-scripts-review.md) surveys reusable mechanisms from [steipete/agent-scripts][upstream]. This review applies four questions to the toolkit itself.

- When does the task justify starting a workflow? See [orchestration activation][activation].
- Which existing files and settings belong to the user? See [sync and scoped repair][sync].
- Can an agent tell what happened and what to do next? See [CLI conventions][cli].
- What evidence would disprove a successful result? See [review guidance][review].

The observations below cover local HEAD `e422eaacffbfce179ab13ae4bb7e295b932f01e4` plus uncommitted work. Another session was editing the template. Inspect `git status --short --branch`, both staged and unstaged diffs, and new files before picking up a finding. The [live template takes precedence](README.md). Recommendations, example commands and acceptance targets below are proposals. The user requested a local report only.

The working tree already distinguishes unconfigured product tests in [verify.py](../template/tools/verify.py), shares [document review outcomes](../template/docs/documentation-policy.md) across hosts, and includes a [handoff skill](../template/.agents/skills/handoff/SKILL.md). Preserve those improvements. The parser also changed during review, as recorded below.

## Correctness and adoption

### 1. Make planning checks predict whether a phase can start

**Reproduced in memory.** With no active plan, removing `Current Phase: 2` or replacing it with `Current Phase: upcoming` produced no errors from [check_docs.check_snapshot](../template/tools/check_docs.py). [phase.current_phase](../template/tools/phase.py) rejected both inputs. The unmodified template passed and returned phase 2.

The checker validates the phase marker inside its loop over active plans. An empty plan list skips that check. The checker also accepts a word where the phase reader requires digits. The phase reader searches the whole document, while planning validation reads Current State.

**Suggested change.** Parse one unambiguous numeric marker from the roadmap's Current State in a shared function. Let validation, phase commands and goal construction consume that result. Keep the existing allowance for zero active plans.

**Acceptance.** Exercise valid, missing, duplicate, nonnumeric and Records-only markers with zero and one active plan. Each consumer agrees on the phase number or reports the same actionable error. A valid roadmap without an active plan still permits ordinary phase creation.

### 2. Keep executable checks distinct from explanatory text

**Rechecked after local edits.** The original [goal.py](../template/tools/goal.py) parser collected commands from fenced examples and treated a second inline code span as another command. The current working copy ignores fenced examples and rejects ambiguous lines. A plain acceptance line is now an intentional manual criterion under the [Planning Policy](../template/docs/exec-plans/README.md).

| Input during recheck | Observed parser result |
| --- | --- |
| One backticked command | One command |
| A command plus a separately backticked report filename | Rejected as ambiguous |
| An example inside a fenced code block | Ignored |
| Plain text without backticks | No automated command |
| A single backticked span containing only spaces | A list containing one empty string |

[phase.py](../template/tools/phase.py) passes each parsed command to a shell. The whitespace case can satisfy a nonempty-list check without supplying a meaningful command. The probe inspected the parser result only. No example commands were executed.

**Suggested change.** Reject commands that are empty after trimming. Show manual criteria separately from executable checks and preserve evidence for each required manual decision. Keep a single parser for goal creation and phase completion. Consider structured command arguments and timeouts only if real tasks outgrow the Markdown format.

**Acceptance.** Both consumers reject the whitespace fixture before launch. A manual-only phase can close with the required evidence. An unattended goal without a runnable command remains ineligible. Keep regression tests for fenced examples and multiple spans.

### 3. Test adoption in a repository that already has history

**Mocked Git state.** With a scaffold file staged on protected main, no merge or squash in progress and other checks stubbed to succeed, [pre_commit](../template/tools/git_guard.py) returned 0 without HEAD and 1 with HEAD. [Bootstrap](../bootstrap_harness.py) records `harness.baseline` for pre-push history. The first-commit exemption depends on the absence of HEAD.

This creates a likely onboarding dead end. The hook can reject the scaffold commit and direct the operator to start a phase. Phase creation reads the roadmap from the committed base, where a newly generated roadmap may not exist. An end-to-end reproduction in an existing repository is still needed.

**Separate fixture.** Adding an ordinary `docs/quick-start.md` with a title and Usage section to the in-memory template failed the mandatory Current State and Records format. Existing product documentation can therefore become an adoption blocker.

**Suggested change.** Offer a read-only audit before installation. Distinguish a new project from adoption. Preview file conflicts, documentation scope, the existing hooks path, protected branch, runs worktree and all push refspecs. Design a narrowly scoped installation path that preserves normal checks and unrelated staged work. The current [runs setup](../template/tools/runs.py) already checks for an occupied destination before writing Git configuration.

**Acceptance.** In disposable repositories, exercise an empty repository, existing history, custom hooks, existing docs, an occupied runs path and a second installation. Prove a successful adoption reaches its first phase through the published workflow. A refused preflight leaves files, index, refs and Git configuration unchanged. Report recovery steps for failures after mutation starts.

### 4. State architecture coverage explicitly

**Reproduced with function-level probes** against [check_architecture.py](../template/tools/check_architecture.py).

| Fixture | Observed result | Implication |
| --- | --- | --- |
| Core imports Python `pathlib` | Flagged | The denylist catches a known external dependency. |
| Core imports `View` from `src.ui.layout` | No finding | A declared internal layer boundary can go unchecked. |
| CSS overlay uses `position: absolute` and `inset: 0` | Flagged | Syntax alone cannot establish a fixed screen position. |
| Stock source directories contain only `.gitkeep` | No findings | No applicable source file was tested. |

**Suggested change.** Report eligible and scanned file counts, unsupported file types, enabled rules and violations. Distinguish no applicable files from a clean scan. Check the project's declared import direction where the language supports it. Treat ambiguous layout heuristics as review signals unless the project bans the syntax itself.

**Acceptance.** A blank scaffold explains that architecture checks found no applicable source. A supported forbidden layer import fails. An unsupported language produces an explicit coverage gap. A responsive overlay follows the project's chosen layout policy.

## Reducing day-to-day overhead

### 5. Match process cost to the task

[Work Modes](../template/docs/work-modes.md) routes project changes through a phase and routine output through runs. [The entrypoint](../template/AGENTS.md.tmpl) asks the agent to classify every request. Pure research has no explicit direct path. A standalone typo fix can inherit the same roadmap handoff as a feature.

Allow a read-only question to finish without modifying plans or Git state. Evaluate a maintenance path for small independent fixes that preserve product direction and public contracts. Work already inside a phase can stay there. Keep change isolation, appropriate tests and authorization boundaries. Any new landing path needs matching Git guard behavior.

**Trial.** Compare a design discussion, a typo, a regression fix, a new feature and a routine pipeline run. Measure setup steps and user interventions. A maintenance task must neither advance the roadmap nor grant permission to publish.

### 6. Keep project architecture optional

The measured template contained **86 files**, including 35 under `tools/` and 15 under `docs/`. The [architecture](../template/ARCHITECTURE.md) prescribes a core, services, presentation, animation and UI layout. Those defaults fit some applications. A CLI or library may have none of those layers. The entrypoint also fixes the language for user communication.

Pilot a neutral default and one application profile. Keep permissions, evidence, verification and Git safety shared. Let projects choose source roots and applicable boundaries. Leave communication preferences to the user or host. Preserve the existing configuration for installed projects unless they opt into a migration.

**Trial.** Generate a CLI and a UI application. The CLI should need no animation rules. The application should retain its boundary checks. Compare generated files and required reading before adding more profiles.

### 7. Measure reading cost by task

The following counts sum unique document lengths in the working tree during the recheck. They use the template's entrypoint and architecture plus the named policies. There was no active plan.

| Scenario | Characters |
| --- | ---: |
| Entrypoint and architecture | 6,023 |
| Base plus Work Modes and Documentation Policy | 12,550 |
| Base plus Work Modes, Autonomous Mode, Planning Policy and Loop Mode | 19,347 |
| Previous row plus Documentation Policy, Model Routing, Host Policies and Codex Policy | 27,868 |

The 17,000-character [required-reading limit](../template/tools/check_docs.py) covers a narrower set. These totals estimate reading paths. They exclude skill bodies, conversation history, tool definitions and code. Actual model token use was not measured.

Split the combined autonomous trigger so a goal without a ledger can skip loop-specific detail. Retain shared rules through one owner. Measure typical paths before setting additional limits. A useful improvement reduces reading while preserving every applicable gate.

### 8. Give agents one read-only status query

A proposed `python tools/harness.py status` could summarize the worktree, branch, HEAD, phase, active plan, pending changes, loop state, blockers and last applicable verification. Offer `--json` for automation. Derive each field from Git, existing plans and run records. Include the evidence source and distinguish current, stale, unknown and unconfigured results.

**Trial.** Check a fresh clone, a dirty phase worktree, a paused loop and a checkout whose HEAD changed after verification. The command makes no writes, initiates no review and never treats an old pass as current. A suggested next action carries no permission to execute it.

### 9. Calibrate blocking rules and improve recovery

Keep mandatory checks for acceptance integrity, protected work, authorization and explicitly chosen architecture contracts. Evaluate the cost of blocking on filler words, line length, ambiguous layout patterns and subjective review findings. Record false positives and time spent resolving them before changing severity.

For frequent failures, show the failed condition, observed state, preserved work, safe next action and how to verify recovery. The same diagnostic should be usable from a terminal and by an agent. Test a missing roadmap, an occupied runs path and an unavailable reviewer. No recovery hint should require disabling hooks or discarding unrelated changes.

### 10. Benchmark the harness itself

Compare equivalent runs with no toolkit, a minimal configuration and the complete harness. Keep the same external safety constraints, model, task, initial revision, fixtures and independent acceptance criteria. Repeat each task and retain unsuccessful attempts. The minimal configuration is an experimental proposal.

| Task group | Primary signals |
| --- | --- |
| Typo, small bug, feature, multi-module refactor | Accepted outcomes, time, tool calls, unrelated edits, governance work |
| Session handoff, temporary CLI outage, interrupted long run | Recovery success, repeated work, user interventions |
| Contradictory requirements, stale runtime output | False completion, correctly reported blockers |
| Existing-project adoption | Successful first phase, preserved files and Git settings |

Use [loop reports](../template/tools/loop.py) where available. Record measured token usage only when the host exposes it. Compare costs among successful runs while reporting failures separately. A faster workflow that silently accepts stale output fails the trial. No comparative benchmark has been run yet.

## Suggested order for a future session

1. **Correctness.** Share the roadmap parser, close the empty-command case, reproduce onboarding in a real fixture and report architecture coverage.
2. **Usability.** Prototype read-only status, direct research handling and narrower reading triggers. Measure the cost of one small fix before changing the phase contract.
3. **Portability.** Pilot neutral and application profiles, an adoption preview and ownership-aware repair. Use the [companion report](agent-scripts-review.md) for upgrade design.
4. **Evaluation.** Establish baseline tasks before changes and rerun them after each pilot. Retain rules that demonstrably prevent failures or reduce intervention.

## Verification boundary

The recheck used in-memory document snapshots, direct parser and architecture calls, mocked Git state and `python -B -m unittest discover -s template/tools -p test_goal.py` (six tests passed). No full integration suite, real adoption, hosted review or benchmark was run. Recheck against the latest working tree before scheduling work.

[upstream]: https://github.com/steipete/agent-scripts/tree/ee5f52261134b24267290a093c390674bc7c03ff
[activation]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/skills/maintainer-orchestrator/SKILL.md
[sync]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/scripts/sync-skills
[cli]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/skills/create-cli/SKILL.md
[review]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/skills/github-deep-review/SKILL.md
