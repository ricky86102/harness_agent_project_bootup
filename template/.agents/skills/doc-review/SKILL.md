---
name: doc-review
description: Review staged AGENTS.md, ARCHITECTURE.md and docs/ changes before a requested commit, or handle issues that the pre-commit document review reported.
---

# Document Review

Run from the generated repository root.

1. Stage only the documentation changes intended for the requested commit; preserve unrelated staged work. The review sends every staged document, so if unrelated ones are staged, ask the user first.
2. Run `python tools/doc_review.py`; it reviews staged documentation against `docs/documentation-policy.md` at HEAD.
3. Judge each reported issue; it is advice. Fix the ones you agree with in place: replace or delete, never append a correction.
4. Stage the fixes and rerun. Review Outcomes in the [Documentation Policy](../../../docs/documentation-policy.md) says what each result means and what it asks of you.

The pre-commit hook repeats this check. Do not change `harness.review*`, bypass hooks, or commit unless the task authorizes it.
