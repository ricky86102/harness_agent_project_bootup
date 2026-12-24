---
name: doc-review
description: Review staged documentation changes (AGENTS.md, ARCHITECTURE.md, docs/) for cleanliness before committing. Use before git commit when such files are staged, or after the pre-commit document review reported issues.
---

# Document Review

1. Stage only the document changes meant for this commit; leave other staged work alone. The review sends every staged document, so if unrelated ones are staged, ask the user first.
2. Run `python tools/doc_review.py`. It judges the staged document diff against `docs/documentation-policy.md` at HEAD.
3. Judge each reported issue; it is advice. Fix the ones you agree with in place: replace or delete, never append a correction.
4. Stage the fixes and rerun. Review Outcomes in the [Documentation Policy](../../../docs/documentation-policy.md) says what each result means and what it asks of you.

The pre-commit hook runs the same review.

Never change `harness.review*` git settings and never bypass the hook.
