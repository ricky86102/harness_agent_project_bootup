# Test Responsibilities

Tests are partitioned strictly by responsibility to avoid redundant coverage:

1. **Architecture (`tools/check_architecture.py`, tested by `tools/test_check_architecture.py`)**: Comment- and string-aware verification of core purity, forbidden dependencies, and UI layout constraints.
2. **Documentation Guard (`tools/test_check_docs.py`)**: Ensures documentation parser, planning rules and archive rotation continue to work.
3. **Workflow Guard (`tools/test_git_guard.py`, `tools/test_phase.py`, `tools/test_harness.py`)**: Main-branch rules, the agent command guard, phase and fix landing, and read-only status.
4. **Document Review (`tools/test_doc_review.py`)**: Reviewer scope, prompt assembly, reply validation and caching, with a fake CLI.
5. **Model Routing (`tools/test_agent_budget.py`, `tools/test_codex_config.py`)**: Claude step-budget hooks; Codex definition/budget-file consistency and built-in model mappings.
6. **Unit & Integration Tests**: Verify `src/core/` algorithms, state transitions, and edge cases.

Register the product suite in `PRODUCT_CHECKS` in `tools/verify.py`; until then it reports product tests as not configured.

Run all checks via `python tools/verify.py` with Python 3.11+. The harness's own tests (1-5) are skipped while harness files match the main branch; `--all` runs them (`tomllib` validates Codex definitions without external dependencies).
