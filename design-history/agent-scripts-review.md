# What to adopt from steipete/agent-scripts

**Research handoff · 2026-12-19 · Proposals for discussion**

Start with the accuracy of verification reports. A generated project can print a healthy-project message before anyone has connected a product test suite. A reviewer outage can also return a successful process exit. In both cases the next agent needs to know exactly what ran before deciding whether the work is complete.

The most useful larger investments are black-box acceptance, cross-session handoff, and safe upgrades for existing projects. Each can be evaluated independently. This record grants no implementation, commit, push, or release authority.

## Scope and evidence

- Reviewed [steipete/agent-scripts at ee5f522][upstream], including [AGENTS.MD][agents], the skill catalog, scripts, hooks, CI and selected regression fixtures. The tree contains 233 file and link entries, including 54 local `SKILL.md` files and 15 skill symlinks.
- The linked [Behavior Validator][behavior] and [Handoff][handoff] live in `openclaw/agent-skills`. Their links follow that repository's `main`. The agent-scripts snapshot pins the link paths only.
- Compared the toolkit at `e422eaacffbfce179ab13ae4bb7e295b932f01e4` and the local working tree. This was a static review. No upstream scripts were executed. The acceptance examples below describe future tests.
- For pickup, inspect `git status --short --branch`, `git diff` and `git diff --cached`. Check the current template before acting on any gap described here. The [design-history convention](README.md) gives the live template precedence.

## First review findings already visible in local edits

The working tree contained eight modified files when this report was prepared. Their changes are separate from this report. Verify their final state before proposing another policy patch.

| Area | Observed in the working tree | What still merits verification |
| --- | --- | --- |
| Authority and data handling | [Entrypoint](../template/AGENTS.md.tmpl) covers action and target approval, external content and destination, secret handling and unrelated edits. | Check whether an approved operation actually covers every destination and outgoing ref. |
| Git and engineering defaults | [Work Modes](../template/docs/work-modes.md) covers scope, regression tests, named compatibility needs, dependencies, toolchains, reruns and CI evidence. | [runs.py](../template/tools/runs.py) adds main and runs push refspecs alongside existing ones. A plain push can therefore affect more than the branch being discussed. |
| Document review | [Documentation Policy](../template/docs/documentation-policy.md) describes provider selection and the material sent for review. | Compare both host skills with the provider's actual input and every possible review outcome. |
| Reading budget | [check_docs.py](../template/tools/check_docs.py) in the working tree allows 7,000 characters for AGENTS and 17,000 for required reading. | Recalculate against [the template headroom test](../tests/test_template_headroom.py) after concurrent edits settle. Earlier estimates used 6,000 and 16,000. |

The local policy edits address much of the first discussion. They do not establish that every stated rule has mechanical enforcement. Keep detailed procedures in their owning policies and leave the entrypoint small.

## Recommended first changes

### 1. Report the scope of verification

[verify.py](../template/tools/verify.py) runs document, ledger, architecture and harness checks. The domain test command is commented out. [test_bootstrap_verify.py](../tests/test_bootstrap_verify.py) also checks the existing success text. Change the command and its consumer together if this proposal is selected.

Report the outcome of each configured check. An unconfigured product suite should be visible as `not configured`. A new scaffold can still initialize successfully. If the approved phase requires a product check and that check cannot run, the phase remains unverified.

| Fixture | Expected evidence |
| --- | --- |
| Fresh scaffold with no product command | Scaffold checks pass. Product tests show `not configured`. No product-health claim. |
| Configured product test fails | The failing command is identified and the process exits nonzero. |
| Previously successful run followed by a failed generation | Old output cannot satisfy the new run's acceptance clause. |
| Required evidence unavailable | State the missing evidence and keep acceptance pending. |

The third fixture generalizes an upstream [browser navigation test][navigation] that rejects content left over from a previous page. For runtime output, associate evidence with the invocation, input and produced artifact. File existence alone cannot demonstrate freshness.

### 2. Align Codex and Claude review behavior

The [Codex skill](../template/.agents/skills/doc-review/SKILL.md) bounds retries and distinguishes cached approval from an outage. The [Claude skill](../template/.claude/skills/doc-review/SKILL.md) tells the agent to rerun until it sees a literal pass. A cached result can keep returning `already approved`.

[doc_review.py](../template/tools/doc_review.py) permits a commit during an outage by default. Strict mode blocks it. Both modes leave the review incomplete. A successful exit alone cannot distinguish a fresh pass, a cached pass, no relevant changes and a permitted outage.

Use one policy for the shared outcome rules. Keep host-specific invocation details in each skill. Exercise pass, cache hit, no applicable diff, rejection, unavailable reviewer and exhausted retry budget with a fake CLI. Confirm that unrelated staged work survives.

[Planning skill tests](../template/tools/test_skills.py) currently cover `goal-plan` and `loop-plan`. Extend coverage to review behavior. Upstream [policy tests][policy-test] check both required and retired instructions. Prefer observable outcomes over freezing whole paragraphs.

### 3. Give each hard constraint a valid stopping path

The upstream [worker prompt guidance][prompt] describes a size limit that led an agent to shorten identifiers until the check passed. A similar risk exists when a documentation budget rewards dropping a required invariant.

Reuse the existing [worker result schema](../template/tools/loop_result.schema.json) and [driver](../template/tools/loop.py). For a genuine conflict, name the constraint, measured value, attempted remedies, remaining tradeoff and decision needed. Preserve the existing retry policy for unsupported claims.

**Example test.** A worker cannot fit a required contract within the document limit after removing duplication. It preserves the contract, reports the measured overage and proposes moving detail into its owning policy. The driver retains the evidence. The task remains blocked and dependents stay pending.

## Larger investments

### 4. Validate user-visible behavior independently

The upstream [Behavior Validator][behavior] starts with a [contract][contract] and evaluates the running interface or generated artifact without reading source, diffs, tests or implementation notes. This catches shared assumptions between an implementation and its tests.

For an applicable phase, add a short observable contract to the existing acceptance criteria. Give the validator only the contract, documented interface, fixtures and output access. Keep final acceptance with the session model. A deterministic black-box command can perform this role without another model.

| Contract clause for a subtitle pipeline | Probe | Evidence |
| --- | --- | --- |
| Captions reflect the selected input | Run two clips with different known phrases | Each output contains its own expected phrase. |
| Captions appear at the right time | Sample a known speech interval and a silent interval | Captions match the agreed timing tolerance and disappear during silence. |
| Failure leaves prior work intact | Use invalid input after a successful run | The failure is visible, previous output is intact and no fresh result is claimed. |

Use `pass`, `fail`, `blocked` or `out_of_scope` per clause. A required blocked clause cannot count as a pass. Scope exclusions come from the approved contract. Start with one user-visible workflow before generalizing the format.

### 5. Generate a session handoff on demand

The existing [phase handoff](../template/docs/exec-plans/README.md) closes a milestone. A session can end halfway through investigation, before a phase even exists. Upstream [handoff][handoff-local] and [pickup][pickup] checklists cover that gap.

Generate a short summary from current state. Include the objective, interaction mode, confirmed decisions, limits on authority, worktree and HEAD, pending edits, verified results, rejected approaches, running tasks, blockers and next action. Link to existing evidence instead of copying transcripts.

On pickup, compare the summary with live Git and process state. Invalidate stale proof, preserve local work and distinguish proposals from approved decisions. Keep the roadmap and active plan authoritative.

**Example test.** A research-only session hands off three recommendations. Another session changes HEAD before pickup. The receiving agent identifies the change, rechecks affected claims and retains the original discussion scope until the user assigns work.

### 6. Make existing installations diagnosable and upgradable

[bootstrap_harness.py](../bootstrap_harness.py) skips existing files. That preserves customization on initialization but gives an older project no way to identify safe updates. [runs.py setup](../template/tools/runs.py) can write Git configuration and create a branch before discovering an occupied `runs/` destination.

Upstream [sync-skills][sync] protects existing real destinations. Its scoped repair mode preflights all candidates, supports preview, checks for drift before each change and reports partial progress. Apply those principles to toolkit files. The following versioning design is a local proposal.

1. Start with a read-only diagnostic that reports installed versions, ownership, changed files, Git settings and worktree conflicts.
2. For new installations, record the installed template version and per-file baseline after generation. Define which files belong to the toolkit, project or both.
3. Compare the baseline, current file and proposed version before offering a scoped update. Recheck before writing and report any partial failure.

| Installed baseline | Current file | Proposed file | Recommended action |
| --- | --- | --- | --- |
| A | A | B | Offer an update for a toolkit-owned file. |
| A | C | A | Preserve the project's edit. |
| A | C | B | Show the conflict and preserve the file. |
| A | B | B | Skip the file. |
| Unknown | Any | Any | Report unknown ownership. Never infer permission to overwrite. |

Keep project-owned files outside automatic replacement. Test an occupied destination, a pre-existing hooks path, a dry run, repeated execution, a file changed after preview and a mid-update failure in disposable repositories. Verify preserved files, Git settings and remaining recovery work.

## Additional techniques worth retaining

| Technique | Incremental value for this toolkit | Smallest useful evaluation |
| --- | --- | --- |
| [Regression proof][regression] | The work-modes draft already recommends reproducing a defect. Preserve the evidence when it matters. | Run one unchanged assertion against the old and new implementation. Confirm the original failure matches the defect. Record an unavailable baseline honestly. |
| [Code map][map] | The current documentation budget covers prose. A generated symbol index could reduce exploratory file reads. | Try a Python AST map on demand, then inspect source for each candidate. The upstream mapper supports TS and Swift. |
| [Skill audit][cleaner] | Separate skills visible to the host from files merely installed. | Report duplicate names, sources and estimated metadata cost. Keep private session history outside the default scan. |
| [Failure recovery][recovery] | The loop already has locks, budgets and recovery. More specific failure reasons could explain lost time. | Distinguish host outage, invalid launch, interrupted process and failed acceptance in a report. Retain model and budget controls. |
| [Coordination][coordination] | Avoid duplicate polling and conflicting outward actions. | Assign one watcher per external run and serialize writes to the same target. Keep single-item jobs direct. |
| [Isolated fixtures][ci] | Exercise failure paths without touching real accounts or home directories. | Inject a failure after the first mutation. Check both remaining state and the reported outcome. |

## Suggested pickup order

If implementation is requested, first confirm the current state of the overlapping policy edits. The smallest independent change is the verification summary and its bootstrap test. Next address review outcome consistency and blocked-task reporting. Pilot the behavior contract and handoff on real workflows. Decide file ownership and migration policy before building a writer for upgrades.

Keep personal machine identities, automatic publication permissions, fixed provider recipes and sandbox bypasses out of the template. A separate agent hierarchy, a permanent second plan and a mandatory new runtime would all add maintenance cost without resolving the first three findings.

[upstream]: https://github.com/steipete/agent-scripts/tree/ee5f52261134b24267290a093c390674bc7c03ff
[agents]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/AGENTS.MD
[behavior]: https://github.com/openclaw/agent-skills/blob/main/skills/behavior-validator/SKILL.md
[contract]: https://github.com/openclaw/agent-skills/blob/main/skills/behavior-validator/references/contract-template.md
[handoff]: https://github.com/openclaw/agent-skills/blob/main/skills/handoff/SKILL.md
[navigation]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/scripts/browser-tools-navigation.test.ts
[policy-test]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/scripts/test-maintainer-orchestrator-policy
[prompt]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/skills/codex-first/SKILL.md#L241-L258
[handoff-local]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/docs/slash-commands/handoff.md
[pickup]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/docs/slash-commands/pickup.md
[sync]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/scripts/sync-skills
[regression]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/scripts/test-sync-skills
[map]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/skills/project-structure/SKILL.md
[cleaner]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/skills/skill-cleaner/SKILL.md
[recovery]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/skills/codex-first/references/resume-and-watchdog.md
[coordination]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/skills/maintainer-orchestrator/SKILL.md
[ci]: https://github.com/steipete/agent-scripts/blob/ee5f52261134b24267290a093c390674bc7c03ff/.github/workflows/ci.yml
