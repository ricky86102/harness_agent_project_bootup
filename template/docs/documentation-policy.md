# Documentation Policy

## Current State

Owner of documentation rules. `tools/check_docs.py` enforces structure, links, planning and budgets; it reports style as warnings.

### Structure

- In `docs/` (excluding `archive/`), each Markdown file has exactly one `# Title`, then `## Current State` and `## Records`. Use level 3+ headings inside sections.
- Current State: current facts only, rewritten in place. No dates, hashes or test counts.
- Current State limit: 8,000 characters for owning policies, 3,000 for the active plan, 2,000 for every other document.
- Records: `### YYYY-MM-DD Title`, newest first, at most 5 entries. `--fix` rotates older entries to `docs/archive/` and rewrites links.

- `docs/ungoverned.txt` lists product documents that keep their own format: an exact path, or a folder ending in `/`, per line.
- Only the user adds entries. Harness documents cannot be listed.

### Writing Rules

Apply to `AGENTS.md`, `ARCHITECTURE.md` and `docs/` (not `archive/`). The checker warns about rules marked (checked); warnings never block.

- One fact or rule per line or bullet, at most 200 characters (checked; code blocks exempt).
- No filler or preamble such as `please note`, `in order to`, `it is important`; the checker's `FILLER` lists them (checked; inline code exempt).
- State a rule once, in its owning document; elsewhere link to it (checked for lines of 80+ characters).
- Imperative, present tense. Name the command, path or threshold; drop the reasoning unless the rule is unclear without it.
- Edit in place: replace or delete superseded text. Never append a correction or a "Note:" paragraph.
- Prefer lists and tables to paragraphs. Add an example only when the rule is ambiguous without it.
- Near a budget: shorten existing text first, then move detail to its owning policy. Do not raise a limit to fit new text.
- Never drop a required rule to fit. If it still does not fit, report the measured overage and ask the user.

### Budgets

- `AGENTS.md` <= 7,000 characters; `ARCHITECTURE.md` <= 6,000 characters.
- Required reading <= 17,000 characters: AGENTS, ARCHITECTURE and the active plan's title and Current State.
- `AGENTS.md` is a map: always-on rules plus reading triggers. Detailed rules belong to the policy that owns them, not to AGENTS.

### Commands

- Check: `python tools/check_docs.py`
- Rotate old records: `python tools/check_docs.py --fix`, then review and stage both files.
- Pre-commit (automatic): `python tools/check_docs.py --staged`, then `python tools/doc_review.py`.
- `doc_review.py` sends a small model the staged diffs of these documents, except the roadmap and plans, their paths, this Current State at HEAD and the owner list.
- It honors `harness.reviewer` only for `claude` or `codex`; otherwise it uses environment markers, then the first available CLI.
- Before a review, confirm that the user's standing approval covers the selected provider and the content sent.
- Fresh clone: `python tools/runs.py setup`

### Review Outcomes

- `pass` and `already approved`: the staged documents are reviewed; do not rerun.
- `no document changes`: nothing was reviewed.
- `reviewer unavailable`: the documents are unreviewed even when the commit is allowed; say so in your report.
- Reported issues are advice from a smaller model: fix those you agree with, once, and name the rest in your report.
- With `git config harness.reviewStrict true`, set by the user, issues and outages block the commit.

## Records

