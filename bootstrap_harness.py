"""
bootstrap_harness.py
Universal, vendor-agnostic bootstrap script for the "Agentic Harness" development architecture.
Supports Claude Code, OpenAI Codex, Cursor, GitHub Copilot, Windsurf, and Antigravity.

Copies every file under template/ (next to this script) into the current directory, then sets up
git hooks, the protected main branch and the runs worktree, and runs the initial verification.
A trailing `.tmpl` is stripped from template names: it keeps files such as AGENTS.md, CLAUDE.md and
.gitignore from acting on this toolkit repository itself.

Usage: python <toolkit>/bootstrap_harness.py [ProjectName] [--profile app|neutral] [--check] [--replace-hooks]

--check previews the installation and writes nothing. Existing files are always kept. The installation stops before its
first write when it would disable existing Git hooks, or when setup could not finish.
"""
import sys

if sys.version_info < (3, 11):
    sys.exit(
        '[ERROR] Python 3.11+ is required; running {}.{}.{}. '
        'Rerun this command with Python 3.11 or newer.'.format(*sys.version_info[:3])
    )

import argparse
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

TEMPLATE_DIR = Path(__file__).resolve().parent / "template"
TEMPLATE_SUFFIX = ".tmpl"
# A profile replaces template files and leaves out others; `app` is the template as it is.
PROFILE_DIR = Path(__file__).resolve().parent / "profiles"
PROFILES = {"app": (), "neutral": ("src/ui/.gitkeep",)}
HARNESS_FILE = "tools/git_guard.py"

sys.dont_write_bytecode = True  # keep the toolkit checkout clean
sys.path.insert(0, str(TEMPLATE_DIR / "tools"))

# Windows console encoding compatibility
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def template_files(template_dir=TEMPLATE_DIR, profile="app"):
    """Map each generated path (POSIX, relative) to its template file."""
    files = {}
    for path in sorted(p for p in template_dir.rglob("*") if p.is_file()):
        rel = path.relative_to(template_dir).as_posix()
        if "__pycache__/" in rel + "/" or rel.endswith((".pyc", ".pyo")):
            continue
        files[rel.removesuffix(TEMPLATE_SUFFIX)] = path
    for rel in PROFILES[profile]:
        files.pop(rel, None)
    overlay = PROFILE_DIR / profile
    files.update({p.relative_to(overlay).as_posix(): p for p in sorted(overlay.rglob("*")) if p.is_file()})
    return files


def read(path):
    return path.read_bytes().decode("utf-8-sig", "replace").replace("\r\n", "\n")


def product_documents(root, files):
    """Markdown that a first installation finds under docs/: it keeps its own format."""
    import check_docs
    if (root / HARNESS_FILE).exists() or (root / check_docs.UNGOVERNED).exists() or not (root / "docs").is_dir():
        return []
    names = [p.relative_to(root).as_posix() for p in sorted((root / "docs").rglob("*.md")) if p.is_file()]
    required = (*check_docs.POLICIES, check_docs.ROADMAP)
    return [n for n in names if n not in required and not n.startswith("docs/exec-plans/")]


def preview(root, files, replace_hooks):
    """What an installation would do, worked out without writing anything: (notes, blockers)."""
    import check_docs
    import runs
    kept = [n for n in files if (root / n).is_file()]
    edited = [n for n in kept if read(root / n) != read(files[n])]
    product = product_documents(root, files)
    notes = [f"{len(files) - len(kept)} files to create, {len(kept) - len(edited)} already identical"]
    notes += [f"kept, differs from the template: {name}" for name in edited]
    notes += [f"keeps its own format ({check_docs.UNGOVERNED}): {name}" for name in product]

    listing = root / check_docs.UNGOVERNED
    exempt = tuple(product) or check_docs.ungoverned(read(listing) if listing.is_file() else "")
    present = [root / n for n in (*check_docs.LIMITS, "CLAUDE.md")] + sorted((root / "docs").rglob("*.md"))
    names = set(files) | {p.relative_to(root).as_posix() for p in present if p.is_file()}
    texts = {n: read(root / n if (root / n).is_file() else files[n]) for n in names if check_docs.is_governed(n, exempt)}
    installed = SimpleNamespace(texts=texts, ungoverned=exempt, exists=lambda name: (root / name).exists()
                                or any(f == name or f.startswith(name.rstrip("/") + "/") for f in files))
    notes += [f"settle before the first commit: {error}" for error in check_docs.check_snapshot(installed)]

    folders = {parent for name in files for parent in (root / name).parents if root in parent.parents}
    blockers = [f"{path} is a file; the harness needs a folder there" for path in sorted(folders) if path.is_file()]
    blockers += [f"{root / n} is a folder; the harness needs a file there" for n in files if (root / n).is_dir()]

    if not (root / ".git").exists():
        return notes + ["not a Git repository yet; after `git init`, run: python tools/runs.py setup"], blockers
    main = runs.main_worktree(root)
    branch = runs.guard.config("harness.mainBranch", main) or runs.guard.current_branch(main)
    notes.append(f"protected main branch: {branch or '(detached)'}; it then accepts only squash commits from a worktree")
    if runs.existing_hooks(main) and replace_hooks:
        notes.append(f"stops running: {', '.join(runs.existing_hooks(main))}")
    notes.append(f"creates the {runs.guard.runs_branch(main)} branch and the runs/ worktree unless they exist")
    if "origin" in (runs.try_git("remote", cwd=main) or "").split():
        existing = (runs.try_git("config", "--get-all", "remote.origin.push", cwd=main) or "none").replace("\n", ", ")
        notes.append(f"a plain git push would send the main and runs branches to origin; push refspecs now: {existing}")
    if runs.try_git("diff", "--cached", "--quiet", cwd=main) is None:
        notes.append("the index already holds staged changes; commit or unstage them before committing the scaffold")
    return notes, blockers + runs.setup_blockers(main, replace_hooks)


def bootstrap():
    parser = argparse.ArgumentParser(description="Bootstrap Agent Harness")
    parser.add_argument("project_name", nargs="?", default="MyProject", help="Project name")
    parser.add_argument("--profile", choices=PROFILES, default="app",
                        help="app: core, services, presentation and UI layers; neutral: for a CLI, library or service")
    parser.add_argument("--check", action="store_true", help="preview the installation and write nothing")
    parser.add_argument("--replace-hooks", action="store_true", help="let .githooks replace existing Git hooks")
    args = parser.parse_args()

    if not TEMPLATE_DIR.is_dir():
        sys.exit(f"[ERROR] Template directory not found: {TEMPLATE_DIR}. Run this script from the toolkit checkout.")

    root = Path.cwd()
    files = template_files(profile=args.profile)
    notes, blockers = preview(root, files, args.replace_hooks)
    if args.check or blockers:
        print("\n".join(f"  - {note}" for note in notes))
        print("\n".join(f"  ! [BLOCKED] {blocker}" for blocker in blockers) or "  ✓ Nothing blocks the installation.")
        print("[INFO] Nothing was written.")
        sys.exit(1 if blockers else 0)
    product = product_documents(root, files)
    print(f"[INFO] Initializing Universal Agent Harness for {args.project_name} in {root}...")

    for rel_path, source in files.items():
        file_path = root / rel_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        if not file_path.exists():
            # Text mode normalizes CRLF checkouts; generated files always use LF.
            content = source.read_text(encoding="utf-8")
            file_path.write_text(content, encoding="utf-8", newline="\n")
            print(f"  + [Created] {rel_path}")
        else:
            print(f"  . [Exists - Skipped] {rel_path}")

    if product:
        from check_docs import UNGOVERNED
        (root / UNGOVERNED).write_text("# Product documents that keep their own format; only the user adds entries.\n"
                                       + "\n".join(product) + "\n", encoding="utf-8", newline="\n")
        print(f"  + [Created] {UNGOVERNED} ({len(product)} existing documents)")

    # Set execute permissions for git hooks on Unix systems
    if os.name != "nt":
        for hook_file in (root / ".githooks").glob("*"):
            try:
                hook_file.chmod(0o755)
            except Exception:
                pass

    # Inside a Git repository: exempt existing history, then hooks, main branch, runs branch + worktree
    if (root / ".git").exists():
        head = subprocess.run(["git", "rev-parse", "-q", "--verify", "HEAD"], cwd=root,
                              capture_output=True, text=True).stdout.strip()
        baseline = subprocess.run(["git", "config", "--get", "harness.baseline"], cwd=root,
                                  capture_output=True, text=True).stdout.strip()
        if head and not baseline:
            subprocess.run(["git", "config", "--local", "harness.baseline", head], cwd=root, check=True)
            print(f"  ✓ [GIT] Existing history before {head[:10]} is exempt from the pre-push rules")
        print("  → [GIT] python tools/runs.py setup")
        res = subprocess.run([sys.executable, "tools/runs.py", "setup",
                              *(["--replace-hooks"] if args.replace_hooks else [])], cwd=root)
        if res.returncode:
            print("\n[WARN] Git workflow setup failed. Fix the problem above, then run: python tools/runs.py setup")
            sys.exit(res.returncode)
    else:
        print("  ! [NOTE] Directory is not a Git repo yet. After `git init`, run: python tools/runs.py setup")

    # Run initial verification
    print("\n[INFO] Running initial health and boundary verification...")
    res = subprocess.run([sys.executable, "tools/verify.py"], cwd=root)
    if res.returncode == 0:
        print(f"\n[SUCCESS] Congratulations! {args.project_name} successfully initialized with Universal Agent Harness!")
    else:
        print("\n[WARN] Initial validation failed. Please check the logs above.")
        sys.exit(res.returncode)


if __name__ == "__main__":
    bootstrap()
