"""Phase workflow: one git worktree per roadmap phase, squash-merged to the main branch as one commit.

  python tools/phase.py start <slug> [--loop]  create a phase worktree, optionally with an empty task ledger
  python tools/phase.py start <slug> --fix     create a worktree for a small correction outside the roadmap
  python tools/phase.py finish "<summary>" --fix  verify and squash-merge the correction as "fix: <summary>"
  python tools/phase.py status              show the phase branch and worktree
  python tools/phase.py finish "<summary>"  verify, run the plan's acceptance commands, squash-merge as
                                           "phase(<N>): <summary>", remove worktree and branch
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import check_docs as docs
from check_loop_plan import DEFAULT_BUDGET
from doc_review import session_engine
import git_guard as guard
from goal import GoalError, acceptance_commands, manual_criteria

ROADMAP = 'docs/exec-plans/roadmap.md'
COMPLETED_DIR = 'docs/exec-plans/completed/'
PREFIX = 'phase/'
FIX_PREFIX = 'fix/'
SLUG = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
BRANCH = re.compile(r'^phase/(\d+)-[a-z0-9-]+$')

class PhaseError(Exception):
    pass

def git(*args, cwd):
    result = subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if result.returncode:
        raise PhaseError(f'git {" ".join(args)} failed:\n{(result.stderr or result.stdout).strip()}')
    return result.stdout.strip()

def worktrees(cwd):
    """List of (path, branch) from git worktree list; the first entry is the main worktree."""
    items, path = [], None
    for line in git('worktree', 'list', '--porcelain', cwd=cwd).splitlines():
        if line.startswith('worktree '):
            path = Path(line[9:])
            items.append([path, ''])
        elif line.startswith('branch ') and items:
            items[-1][1] = line[7:].removeprefix('refs/heads/')
    return [tuple(item) for item in items]

def main_worktree(cwd):
    path, branch = worktrees(cwd)[0]
    if branch not in guard.protected_branches(path):
        raise PhaseError(f'main worktree {path} must have the main branch checked out (found {branch or "detached"}).')
    return path, branch

def current_phase(text):
    number = docs.current_phase(text.lstrip('\ufeff').replace('\r\n', '\n') + '\n')
    if number is None:
        raise PhaseError(f'{ROADMAP} Current State must declare exactly one "Current Phase: <N>" line with a number.')
    return number

def committed_phase(main, rev):
    try:
        text = git('show', f'{rev}:{ROADMAP}', cwd=main)
    except PhaseError as error:
        raise PhaseError(f'{rev} has no {ROADMAP}; commit the harness scaffold on the main branch first.') from error
    return current_phase(text)

def phase_branches(cwd, prefix=PREFIX):
    output = git('for-each-ref', '--format=%(refname:short)', 'refs/heads/' + prefix, cwd=cwd)
    return [b for b in output.splitlines() if b]

def clean(cwd, untracked=True):
    args = ['status', '--porcelain'] + ([] if untracked else ['--untracked-files=no'])
    return not git(*args, cwd=cwd)

def existing_test(name):
    path = PurePosixPath(name)
    return (any(part in ('tests', 'test', '__tests__') for part in path.parts[:-1])
            or path.name.startswith('test_') or path.stem.endswith(('_test', '.test', '.spec', 'Test', 'Tests')))

def loop_plan(main, base):
    """Select from the committed tree that will actually be checked out."""
    entries = git('ls-tree', '-r', '-z', base, cwd=main).split('\0')
    tracked = {}
    for entry in filter(None, entries):
        meta, name = entry.split('\t', 1)
        tracked[name] = meta.split()[0]
    plans = docs.active_plans(tracked)
    if len(plans) != 1:
        raise PhaseError(f'--loop requires exactly one active plan under {docs.ACTIVE_DIR} (found {len(plans)}).')
    plan = plans[0]
    if tracked[plan] not in ('100644', '100755'):
        raise PhaseError(f'{plan}: active plan must be a regular file.')
    directory = plan.removesuffix('.md')
    for name in (directory, directory + '/tasks.json', directory + '/approval.json'):
        if name in tracked:
            raise PhaseError(f'{name} already exists; cannot scaffold a new ledger.')
    tests = [glob.escape(name) for name in tracked if existing_test(name)]
    return plan, tests

def scaffold_loop(worktree, plan, tests):
    plan_path = worktree / plan
    ledger = plan_path.with_suffix('') / 'tasks.json'
    data = {
        'version': 1, 'plan': plan, 'host': session_engine(os.environ) or 'claude',
        'budget': DEFAULT_BUDGET,
        'protected': ['tools/**', '.githooks/**', '.claude/**', '.codex/**', '.agents/**', 'docs/exec-plans/**', 'AGENTS.md'],
        'gates': {'core_invariant': ['ARCHITECTURE.md'], 'roadmap_direction': [ROADMAP],
                  'weaken_acceptance': tests, 'delete_evidence': ['docs/exec-plans/completed/**', 'docs/archive/**']},
        'commands': {}, 'checkpoints': {'every_done': 5, 'commands': [], 'rerun_done_accepts': True, 'final_review': False}, 'tasks': [],
    }
    ledger.parent.mkdir(exist_ok=True)
    with ledger.open('x', encoding='utf-8', newline='\n') as file:
        file.write(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
    ledger_name = ledger.relative_to(worktree).as_posix()
    text = plan_path.read_bytes().decode('utf-8')
    records = next((start for level, title, start, _ in docs.headings(text) if (level, title) == (2, 'Records')), len(text))
    if ledger_name not in docs.links_in(plan, text[:records]):
        target = quote(ledger.relative_to(plan_path.parent).as_posix())
        newline = '\r\n' if '\r\n' in text else '\n'
        link = f'[Task ledger]({target})'
        plan_path.write_bytes((text[:records].rstrip('\r\n') + newline * 2 + link + newline * 2 + text[records:]).encode('utf-8'))
    git('add', '--', plan, ledger_name, cwd=worktree)
    git('commit', '-m', 'loop: scaffold ledger', cwd=worktree)

def start(slug, cwd, loop=False, fix=False):
    if not SLUG.match(slug):
        raise PhaseError('slug must be lowercase words joined by hyphens, e.g. subtitle-pipeline.')
    main, branch = main_worktree(cwd)
    kind, prefix = ('fix', FIX_PREFIX) if fix else ('phase', PREFIX)
    existing = phase_branches(main, prefix)
    if existing:
        raise PhaseError(f'one {kind} at a time; finish or remove {", ".join(existing)} first.')
    if not guard.head_exists(main):
        raise PhaseError('commit the initial scaffold on the main branch first.')
    base = git('rev-parse', branch, cwd=main)
    if fix:
        name, path = FIX_PREFIX + slug, main.parent / f'{main.name}.worktrees' / f'fix-{slug}'
        git('worktree', 'add', '-b', name, str(path), base, cwd=main)
        print(f'Fix started on {name}\n  worktree: {path}\n'
              f'Work and commit only in that worktree. Finish with: python tools/phase.py finish "<summary>" --fix')
        return
    number = committed_phase(main, base)
    if loop:
        plan, tests = loop_plan(main, base)
    name = f'{PREFIX}{number}-{slug}'
    path = main.parent / f'{main.name}.worktrees' / f'phase-{number}-{slug}'
    git('worktree', 'add', '-b', name, str(path), base, cwd=main)
    if loop:
        try:
            scaffold_loop(path, plan, tests)
        except (OSError, ValueError, PhaseError) as error:
            raise PhaseError(f'loop scaffold failed in {path} on {name}. Inspect the worktree and finish the scaffold there.\n{error}') from error
    print(f'Phase {number} started on {name}\n  worktree: {path}\n'
          f'Work and commit only in that worktree. Finish with: python tools/phase.py finish "<summary>"')

def status(cwd):
    main, branch = main_worktree(cwd)
    paths = {b: p for p, b in worktrees(main)}
    print(f'main: {branch} at {main} (roadmap Current Phase {committed_phase(main, "HEAD")})')
    for name in phase_branches(main) or ['(no phase branch)']:
        print(f'phase: {name} at {paths.get(name, "(no worktree)")}')
    for name in phase_branches(main, FIX_PREFIX):
        print(f'fix: {name} at {paths.get(name, "(no worktree)")}')

def plan_state(main, rev, path, number):
    """Current State of one committed plan, or None when it is not a plan of this phase."""
    text = git('show', f'{rev}:{path}', cwd=main).lstrip('\ufeff').replace('\r\n', '\n') + '\n'
    state = docs.current_state(path, text)
    return state if re.search(rf'^Roadmap:\s*Phase\s+{number}\.?\s*$', state, re.M) else None

def completed_plan(main, base, name, number):
    """Path and Current State of the plan this phase moved to completed/; the active plan is already the next phase's."""
    changed = git('diff', '--name-only', '--no-renames', '--diff-filter=AM', '-z', base, name, '--', COMPLETED_DIR,
                  cwd=main).split('\0')
    found = []
    for path in changed:
        if path.endswith('.md'):
            state = plan_state(main, name, path, number)
            if state is not None:
                found.append((path, state))
    if len(found) != 1:
        raise PhaseError(f'expected one plan with "Roadmap: Phase {number}" moved to {COMPLETED_DIR} in this phase, '
                         f'found {len(found)}. Complete the Planning Policy handoff in the worktree first.')
    return found[0]

def active_commands(main, revisions, number):
    """Acceptance commands of this phase's active plan in the first listed revision that has one."""
    for rev in revisions:
        for path in git('ls-tree', '-r', '--name-only', '-z', rev, '--', docs.ACTIVE_DIR, cwd=main).split('\0'):
            state = plan_state(main, rev, path, number) if path.endswith('.md') else None
            if state is not None:
                commands = []
                for _, line in docs.prose_lines(state):
                    try:
                        commands += acceptance_commands(line)
                    except GoalError as error:
                        print(f'[NOTICE] cannot compare an acceptance line of {path}: {error}')
                return commands
    return []

def check_planned(main, base, name, number, plan, commands):
    """The handoff must not lose a check; a change made earlier in the phase is shown for the user to judge."""
    revisions = git('log', '--format=%H', f'{base}..{name}', '--', docs.ACTIVE_DIR, cwd=main).split()
    lost = [c for c in active_commands(main, [*revisions, base], number) if c not in commands]
    if lost:
        raise PhaseError(f'{plan} lost acceptance commands of the active plan in the handoff: {"; ".join(lost)}. '
                         'Restore them. A change the user approved belongs in the active plan, committed before the handoff.')
    changed = [c for c in active_commands(main, [base], number) if c not in commands] if revisions else []
    if changed:
        print(f'[NOTICE] acceptance commands dropped since the phase started: {"; ".join(changed)}. '
              'This needs the user\'s approval.')

def check_fix(main, branch, name):
    changed = git('diff', '--name-only', '--no-renames', '-z', branch, name, cwd=main).split('\0')
    errors = guard.fix_errors('fix: ', changed)
    if errors:
        raise PhaseError('; '.join(errors))

def run_acceptance(plan, commands, path):
    for command in commands:
        print(f'--> acceptance: {command}', flush=True)
        if subprocess.run(command, shell=True, cwd=path).returncode:
            raise PhaseError(f'acceptance command failed: {command}; nothing was merged.')
    if not commands:
        print(f'[NOTICE] {plan} has no "Acceptance: `<command>`" line; acceptance rests on the evidence it records.')

def snapshot(main, branch, name):
    """Both branch tips and which branch each worktree has checked out."""
    return git('rev-parse', branch, name, cwd=main), worktrees(main)

def handoff(main, branch, name, number):
    """The finished plan and its acceptance commands, once the Planning Policy handoff is complete."""
    if committed_phase(main, name) == number:
        raise PhaseError(f'roadmap on {name} still says Current Phase: {number}. Complete the Planning Policy '
                         'handoff in the worktree first.')
    plan, state = completed_plan(main, branch, name, number)
    try:
        commands, manual = acceptance_commands(state), manual_criteria(state)
    except GoalError as error:
        raise PhaseError(f'{plan}: {error}') from error
    check_planned(main, branch, name, number, plan, commands)
    for criterion in manual:
        print(f'[NOTICE] manual criterion, not checked here: {criterion}')
    return plan, commands

def finish(summary, cwd, keep=False, fix=False):
    main, branch = main_worktree(cwd)
    kind = 'fix' if fix else 'phase'
    names = phase_branches(main, FIX_PREFIX if fix else PREFIX)
    if len(names) != 1:
        raise PhaseError(f'expected exactly one {kind} branch, found {names or "none"}.')
    name = names[0]
    match = BRANCH.match(name)
    if not fix and not match:
        raise PhaseError(f'{name}: branch name must be phase/<N>-<slug>.')
    number = None if fix else int(match[1])
    before = snapshot(main, branch, name)
    message = f'fix: {summary.strip()}' if fix else f'phase({number}): {summary.strip()}'
    errors = guard.message_errors(message)
    if errors:
        raise PhaseError('; '.join(errors))
    path = {b: p for p, b in worktrees(main)}.get(name)
    if path is None:
        raise PhaseError(f'{name} has no worktree; recreate it with git worktree add.')
    if not clean(path):
        raise PhaseError(f'{path} has uncommitted or untracked changes; commit those of this {kind} '
                         'and ask the user about any others.')
    if not clean(main, untracked=False):
        raise PhaseError(f'main worktree {main} has uncommitted changes.')
    if subprocess.run(['git', 'merge-base', '--is-ancestor', branch, name], cwd=main).returncode:
        raise PhaseError(f'{branch} moved since the {kind} started. In {path} run: git merge {branch}, '
                         're-verify, commit, then finish again.')
    if git('rev-list', '--count', f'{branch}..{name}', cwd=main) == '0':
        raise PhaseError(f'{name} has no commits beyond {branch}.')
    plan, commands = None, []
    if fix:
        check_fix(main, branch, name)
    else:
        plan, commands = handoff(main, branch, name, number)
    print(f'--> verifying {name} in {path}', flush=True)
    if subprocess.run([sys.executable, 'tools/verify.py'], cwd=path).returncode:
        raise PhaseError(f'verification failed in the {kind} worktree; nothing was merged.')
    if plan:
        run_acceptance(plan, commands, path)
    if snapshot(main, branch, name) != before or not clean(path) or not clean(main, untracked=False):
        raise PhaseError(f'{main} or {path} changed during verification; inspect the changes, then finish again. '
                         'Nothing was merged.')
    verified = before[0].split()[1]
    git('merge', '--squash', verified, cwd=main)
    committed = subprocess.run(['git', 'commit', '-m', message], cwd=main)
    if committed.returncode:
        subprocess.run(['git', 'reset', '--merge'], cwd=main)
        raise PhaseError('squash commit rejected by the hooks; the main branch is unchanged.')
    print(f'Merged {name} into {branch} as: {message}')
    if git('rev-parse', name, cwd=main) != verified:
        print(f'[NOTICE] {name} received commits after verification; they are not merged. Kept {path} and the branch.')
    elif not keep:
        git('worktree', 'remove', str(path), cwd=main)
        git('update-ref', '-d', f'refs/heads/{name}', verified, cwd=main)  # refuses if the branch moved
        print(f'Removed worktree {path} and branch {name}.')

def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8')
            sys.stderr.reconfigure(encoding='utf-8')
        except Exception:
            pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    begin = commands.add_parser('start')
    begin.add_argument('slug')
    kind = begin.add_mutually_exclusive_group()
    kind.add_argument('--loop', action='store_true', help='scaffold a ledger for the active plan')
    kind.add_argument('--fix', action='store_true', help='a small correction that leaves plan, rules and invariants alone')
    commands.add_parser('status')
    end = commands.add_parser('finish')
    end.add_argument('summary')
    end.add_argument('--fix', action='store_true', help='finish the fix worktree instead of the phase')
    end.add_argument('--keep', action='store_true', help='keep the worktree and branch after merging')
    args = parser.parse_args(argv)
    cwd = Path.cwd()
    try:
        if args.command == 'start':
            start(args.slug, cwd, args.loop, args.fix)
        elif args.command == 'status':
            status(cwd)
        else:
            finish(args.summary, cwd, args.keep, args.fix)
    except PhaseError as error:
        print(f'[phase] {error}', file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
