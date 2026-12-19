# Architecture and Invariants

## Dependency Direction

```text
  entry points (CLI, API, jobs)
            ↓
  services (orchestration, transactions, retries)
            ↓
  src/core (pure logic, deterministic computation, no side-effects)
            ↑
  adapters (files, network, databases, processes)
```

## Ownership

- Entry points parse input and render output; they hold no business rules.
- Services own state changes; a failed change leaves the previous state intact.
- Adapters encapsulate one external system each and translate its errors.

## Invariants

- `src/core` is pure deterministic logic and imports no other layer; only `src/data`, `src/schema` and `src/models` are shared.
- Public interfaces and persisted formats change only with a migration or a stated break.
- All feature changes must have automated tests protecting these boundaries.

## Verification & Reference

- [Architecture Check](tools/check_architecture.py) enforces core purity and core imports, and names what it scanned.
- Detailed domain rules are indexed in the [Documentation Index](docs/README.md).
