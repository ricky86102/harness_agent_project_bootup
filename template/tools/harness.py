"""One read-only answer to "where am I?": Git state, phase, plan, loop and the last verification.

  python tools/harness.py status [--json]

It writes nothing, starts no review and grants no permission. Each section names its source. A verification counts as
`current` only while HEAD, tracked edits and untracked files are exactly those that tools/verify.py saw.
Exit code: 0 with a report, 2 outside a Git repository. Reports go to stdout, errors to stderr.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import check_docs as docs
import goal
import phase

RECORD = 'harness-verify.json'


def git(*args, cwd, raw=False):
    env = {**os.environ, 'GIT_OPTIONAL_LOCKS': '0'}  # never refresh the index from a read-only query
    result = subprocess.run(['git', *args], cwd=cwd, capture_output=True, env=env)
    if result.returncode:
        raise phase.PhaseError(result.stderr.decode('utf-8', 'replace').strip() or f'git {args[0]} failed')
    return result.stdout if raw else result.stdout.decode('utf-8', 'replace').strip()


def head(cwd):
    try:
        return git('rev-parse', '-q', '--verify', 'HEAD', cwd=cwd)
    except phase.PhaseError:
        return None  # no commit yet


def fingerprint(root):
    """Digest of the exact content a verification covers."""
    commit = head(root)
    value = hashlib.sha256((commit or 'no commit').encode())
    if commit:
        value.update(git('diff', 'HEAD', '--binary', '--no-ext-diff', '--no-textconv', cwd=root, raw=True))
    else:
        value.update(git('ls-files', '--stage', cwd=root, raw=True))
        value.update(git('diff', '--binary', '--no-ext-diff', '--no-textconv', cwd=root, raw=True))
    for name in sorted(filter(None, git('ls-files', '-o', '--exclude-standard', '-z', cwd=root, raw=True).split(b'\0'))):
        path = Path(root, os.fsdecode(name))
        value.update(b'\0' + name + b'\0')
        if path.is_file():
            with path.open('rb') as stream:
                value.update(hashlib.file_digest(stream, 'sha256').digest())
    return value.hexdigest()


def record_path(root):
    return Path(root, git('rev-parse', '--git-path', RECORD, cwd=root))


def record_verification(root, before, result, product_tests):
    """Called by tools/verify.py; the record stays in this worktree's Git directory, never in the project."""
    record_path(root).write_text(json.dumps({
        'fingerprint': before, 'head': head(root), 'result': result, 'product_tests': product_tests,
        'at': datetime.now(timezone.utc).replace(microsecond=0).isoformat()}), encoding='utf-8')


def verification(root):
    path = record_path(root)
    if not path.is_file():
        return {'state': 'none', 'source': str(path)}
    data = json.loads(path.read_text(encoding='utf-8'))
    return {'state': 'current' if data['fingerprint'] == fingerprint(root) else 'stale', 'result': data['result'],
            'product_tests': data['product_tests'] or 'not configured', 'head': data['head'], 'at': data['at'],
            'source': str(path)}


def changes(root):
    counts = {'staged': 0, 'unstaged': 0, 'untracked': 0}
    entries = iter(git('status', '--porcelain', '-z', cwd=root, raw=True).decode('utf-8', 'replace').split('\0'))
    for entry in entries:
        if not entry:
            continue
        index, tree = entry[0], entry[1]
        if index in 'RC':
            next(entries, None)  # the original name of a rename
        if index == '?':
            counts['untracked'] += 1
            continue
        counts['staged'] += index != ' '
        counts['unstaged'] += tree != ' '
    return {**counts, 'source': 'git status'}


def plan(root):
    texts = docs.Snapshot(Path(root)).texts
    plans = docs.active_plans(texts)
    if len(plans) != 1:
        return {'state': 'none' if not plans else 'ambiguous', 'plans': plans, 'source': str(Path(root, docs.ACTIVE_DIR))}
    state = docs.current_state(plans[0], texts[plans[0]])
    return {'state': 'active', **{key: goal.field(state, label) for key, label in
                                 (('status', 'Status'), ('next_step', 'Next Step'), ('blockers', 'Blockers'))},
            'source': str(Path(root, plans[0]))}


def loop(root):
    from loop_records import LoopError, PhaseRecords
    try:
        directory = PhaseRecords(root).current()
    except LoopError:
        return {'state': 'none'}
    state = json.loads((directory / 'state.json').read_text(encoding='utf-8'))
    return {'state': state['status'], 'reason': state['reason'], 'run_id': directory.name,
            'source': str(directory / 'state.json')}


def section(build, *args):
    """One unreadable source must not hide the others."""
    try:
        return build(*args)
    except (phase.PhaseError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        return {'state': 'unknown', 'error': str(error)}


def status(cwd):
    root = Path(git('rev-parse', '--show-toplevel', cwd=cwd))
    trees = phase.worktrees(root)
    main = trees[0][0]
    branches = {branch: str(path) for path, branch in trees if branch}
    phases = [{'branch': name, 'worktree': branches.get(name)} for name in phase.phase_branches(main)]
    fixes = [{'branch': name, 'worktree': branches.get(name)} for name in phase.phase_branches(main, phase.FIX_PREFIX)]
    work = next((item['worktree'] for item in phases if item['worktree']), None)
    return {
        'worktree': str(root), 'branch': git('branch', '--show-current', cwd=root) or None, 'head': head(root),
        'main_worktree': str(main),
        'changes': section(changes, root),
        'roadmap': section(lambda: {'state': 'ok', 'current_phase': phase.current_phase(
            Path(root, phase.ROADMAP).read_text(encoding='utf-8')), 'source': str(Path(root, phase.ROADMAP))}),
        'phases': phases, 'fixes': fixes,
        'plan': section(plan, work or root),
        'loop': section(loop, work) if work else {'state': 'none'},
        'verification': section(verification, root),
    }


def render(data):
    lines = []
    for key, value in data.items():
        if isinstance(value, dict):
            value = ', '.join(f'{k}={json.dumps(v, ensure_ascii=False)}' for k, v in value.items() if v is not None)
        elif isinstance(value, list):
            value = ', '.join(f'{item["branch"]} at {item["worktree"] or "(no worktree)"}' for item in value)
        lines.append(f'{key}: {value or "none"}')
    return '\n'.join(lines)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status').add_argument('--json', action='store_true', help='machine-readable report')
    args = parser.parse_args(argv)
    try:
        data = status(Path.cwd())
    except (phase.PhaseError, OSError) as error:
        print(f'[harness] {error}', file=sys.stderr)
        return 2
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else render(data))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
