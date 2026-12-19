"""Single entrypoint for full project verification."""
import sys

if sys.version_info < (3, 11):
    sys.exit(
        '[ERROR] Python 3.11+ is required; running {}.{}.{}. '
        'Rerun this command with Python 3.11 or newer.'.format(*sys.version_info[:3])
    )

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# The project's own tests, e.g. [([sys.executable, "-m", "pytest"], "Unit tests")]. Use a runner that fails when it finds no tests.
PRODUCT_CHECKS = []

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

def run_command(cmd, name):
    print(f"--> [Running] {name}...")
    res = subprocess.run(cmd, cwd=ROOT)
    if res.returncode != 0:
        print(f"[FAIL] {name} failed!", file=sys.stderr)
        sys.exit(res.returncode)

def main():
    import harness
    try:
        before = harness.fingerprint(ROOT)
    except Exception:
        before = None  # not a Git repository yet: nothing to tie the result to
    result = 'fail'
    try:
        run_checks()
        result = 'pass'
    finally:
        if before:
            try:
                harness.record_verification(ROOT, before, result, [name for _, name in PRODUCT_CHECKS])
            except (OSError, harness.phase.PhaseError) as error:  # a loop sandbox write-protects Git metadata
                print(f"[NOTICE] Result not recorded for tools/harness.py status: {error}")

def run_checks():
    # 1. Documentation budget and planning invariants (working tree)
    run_command([sys.executable, "tools/check_docs.py"], "Documentation check")
    run_command([sys.executable, "tools/check_loop_plan.py"], "Loop ledger check")
    # 2. Architectural boundary check
    run_command([sys.executable, "tools/check_architecture.py"], "Architecture boundary check")
    # 3. Harness regression tests (tools/test_*.py)
    run_command([sys.executable, "-m", "unittest", "discover", "-s", "tools", "-p", "test_*.py"],
                "Harness regression tests")
    # 4. Product tests
    for cmd, name in PRODUCT_CHECKS:
        run_command(cmd, name)
    print("\n[SUCCESS] Harness checks passed.")
    if PRODUCT_CHECKS:
        print(f"[SUCCESS] Product tests passed: {', '.join(name for _, name in PRODUCT_CHECKS)}.")
    else:
        print("[NOTICE] Product tests: not configured. Product behavior is unverified; "
              "add the project's tests to PRODUCT_CHECKS in tools/verify.py.")

if __name__ == '__main__':
    main()
