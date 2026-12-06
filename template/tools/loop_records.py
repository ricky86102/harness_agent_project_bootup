"""Durable loop records and phase-worktree Git operations."""
from contextlib import contextmanager
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

import check_docs as docs
import check_loop_plan as schema
from phase import BRANCH, git


class LoopError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def atomic_write(path, data):
    file = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(file.name)
    try:
        with file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def locked(path):
    """Keep the inode. The OS releases the exclusive lock when its owner dies."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as file:
        try:
            if os.name == 'nt':
                import msvcrt
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise LoopError('another lock holder is alive') from error
        yield


class PhaseRecords:
    def __init__(self, phase):
        self.phase = Path(phase).resolve()
        self.branch = git('branch', '--show-current', cwd=self.phase)
        if not BRANCH.fullmatch(self.branch) or Path(git('rev-parse', '--show-toplevel', cwd=self.phase)).resolve() != self.phase:
            raise LoopError('expected the root of a phase worktree')
        common = Path(git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=self.phase)).resolve()
        if common.is_relative_to(self.phase):
            raise LoopError('phase worktree must have external Git metadata')
        self.root = common / 'harness-loop'
        self.control = self.root / 'branches' / digest(self.branch.encode())

    def current(self):
        pointer = self.control / 'current'
        if not pointer.exists():
            raise LoopError('no run for this phase')
        return self.root / pointer.read_text(encoding='ascii')

    def select(self, run_id):
        atomic_write(self.control / 'current', run_id.encode('ascii'))


def inputs(phase, renewing=False):
    if (phase / docs.ACTIVE_DIR).resolve() != phase / docs.ACTIVE_DIR:
        raise LoopError('active plans directory must be in the phase worktree')
    plans = docs.active_plans(name for name, _, regular in schema.active_files(phase, False) if regular)
    if len(plans) != 1:
        raise LoopError('expected one active plan')
    plan = phase / plans[0]
    ledger = plan.with_suffix('') / 'tasks.json'
    approval = ledger.with_name('approval.json')
    paths = {'plan.md': plan, 'tasks.json': ledger, 'approval.json': approval}
    if any(path.resolve() != path for path in paths.values()):
        raise LoopError('plan, ledger and approval must be regular files inside the phase worktree')
    errors = schema.check_loop_plan(phase)
    if renewing:
        # A fresh approval can replace a legacy timestamp or a damaged approval file.
        prefix = approval.relative_to(phase).as_posix() + ':'
        errors = [error for error in errors if not error.startswith(prefix)]
    if errors:
        raise LoopError('\n'.join(errors))
    return paths


def validate_snapshot(blobs):
    plan, tasks = blobs['plan.md'], blobs['tasks.json']
    approval = json.loads(blobs['approval.json'])
    ledger = json.loads(tasks)
    errors = schema.validate_approval(approval) + schema.validate_ledger(ledger)
    if errors:
        raise LoopError('\n'.join(errors))
    if approval['plan_sha256'].lower() != digest(plan) or approval['ledger_sha256'].lower() != digest(tasks):
        raise LoopError('approval hash mismatch')
    if not ledger['tasks']:
        raise LoopError('empty ledger')
    current_state = docs.parse_document(ledger['plan'], plan.decode('utf-8-sig'))[0]
    return ledger, current_state


def approve(phase, by):
    records = PhaseRecords(phase)
    with locked(records.control / 'lock'):
        paths = inputs(records.phase, renewing=True)
        data = {'approved_by': by, 'approved_at': now(), 'plan_sha256': digest(paths['plan.md'].read_bytes()),
                'ledger_sha256': digest(paths['tasks.json'].read_bytes())}
        errors = schema.validate_approval(data)
        if errors:
            raise LoopError('\n'.join(errors))
        path = paths['approval.json']
        atomic_write(path, json_bytes(data))
        name = path.relative_to(records.phase).as_posix()
        git('add', '--', name, cwd=records.phase)
        git('commit', '--only', '-m', 'loop: approve ledger', '--', name, cwd=records.phase)
    return path


def git_paths(phase, *args):
    data = docs.git(phase, *args)
    return [os.fsdecode(name) for name in data.split(b'\0') if name]


def clean(phase):
    return not git('status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none', cwd=phase)


def change_sets(phase, base):
    # Inspect each layer independently, including edits undone in a later layer.
    layers = {'committed': [base, 'HEAD'], 'staged': ['--cached', 'HEAD'], 'unstaged': []}
    changes = {key: git_paths(phase, 'diff', '--no-renames', '--name-only', '-z', *refs, '--')
               for key, refs in layers.items()}
    changes['untracked'] = git_paths(phase, 'ls-files', '--others', '--exclude-standard', '-z')
    return changes


def ignored_paths(phase):
    # -uall expands ignored directories so a new sibling of an old cache file is visible.
    entries = git_paths(phase, 'status', '--porcelain=v1', '-z', '--ignored', '--untracked-files=all', '--no-renames')
    return sorted(entry[3:] for entry in entries if entry.startswith('!! '))


def matches(path, pattern):
    parts, globs = path.split('/'), pattern.split('/')

    @lru_cache(None)
    def match(i, j):
        if j == len(globs):
            return i == len(parts)
        if globs[j] == '**':
            return match(i, j + 1) or (i < len(parts) and match(i + 1, j))
        return i < len(parts) and fnmatchcase(parts[i], globs[j]) and match(i + 1, j + 1)
    return match(0, 0)


def classify_changes(phase, base, files, *, protected, gates, ignored_before, denials):
    layers = change_sets(phase, base)
    if ignored_before is not None:
        layers['ignored'] = set(ignored_paths(phase)).difference(ignored_before)
    changed = sorted(set().union(*layers.values()))
    base_paths = set()
    if any(matches(name, glob) for name in changed for glob in gates.get('weaken_acceptance', [])):
        base_paths = set(git_paths(phase, 'ls-tree', '-r', '--name-only', '-z', base))
    for gate, globs in gates.items():
        candidates = (name for name in changed if gate != 'weaken_acceptance' or name in base_paths)
        targets = {name for name in candidates if any(matches(name, glob) for glob in globs)}
        targets.update(d['target'] for d in denials if any(matches(d['target'], glob) for glob in globs))
        if targets:
            return changed, gate, sorted(targets)
    outside = {name for name in changed if any(matches(name, glob) for glob in protected)
               or not any(matches(name, glob) for glob in files)}
    outside.update(d['target'] for d in denials)
    return changed, 'scope' if outside else '', sorted(outside)


def rollback(phase, base, evidence, ignored_before=None, *, save_contents=True):
    # Save every layer before touching the worktree. Retain the original evidence on restart.
    if save_contents:
        for name, refs in [('committed', [base, 'HEAD']), ('staged', ['--cached', 'HEAD']), ('unstaged', [])]:
            patch = docs.git(phase, 'diff', '--binary', '--no-ext-diff', '--no-textconv', *refs, '--')
            dest = evidence / (name + '.patch')
            if patch and not dest.exists():
                atomic_write(dest, patch)
    names = set(git_paths(phase, 'ls-files', '--others', '--exclude-standard', '-z'))
    if ignored_before is not None:
        names.update(ignored_paths(phase))
        names.difference_update(ignored_before)
    archive = evidence / 'untracked.zip'
    if save_contents and names and not archive.exists():
        tmp = archive.with_suffix('.tmp')
        with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as files:
            for name in sorted(names):
                path = phase / name
                if path.is_symlink():
                    files.writestr(name, os.readlink(path))
                else:
                    files.write(path, name)
        os.replace(tmp, archive)
    # Unstage forced additions first: hard reset would otherwise unlink even a
    # pre-existing ignored file if the attempt added it to the index or HEAD.
    if ignored_before:
        git('reset', '--mixed', base, cwd=phase)
        names.update(git_paths(phase, 'ls-files', '--others', '--exclude-standard', '-z'))
        names.update(ignored_paths(phase))
        names.difference_update(ignored_before)
    # Remove individually before hard reset restores tracked files and .gitignore rules.
    # Never use clean -x here: the phase may already contain ignored local data.
    for name in sorted(names, reverse=True):
        path = phase / name
        if path.is_symlink() or not path.is_dir():
            path.unlink(missing_ok=True)
        elif not any(path.iterdir()):
            path.rmdir()
    git('reset', '--hard', base, cwd=phase)
    git('clean', '-fd', cwd=phase)


def trailer_commit(phase, base, attempt_id):
    rows = git('log', '--first-parent', '--format=%H %(trailers:key=Attempt-Id,valueonly,separator=%x2C)',
               base + '..HEAD', cwd=phase)
    return next((row.split()[0] for row in rows.splitlines() if row.partition(' ')[2] == attempt_id), None)


def definition_hash(task):
    fields = ('spec', 'files', 'accept', 'deps', 'tier')
    return digest(json_bytes({field: task[field] for field in fields}))


def attempt_commits(phase, head):
    rows = git('log', '--grep=^Attempt-Id:', '--format=%H %(trailers:key=Attempt-Id,valueonly,separator=%x2C)',
               head, cwd=phase)
    return {tuple(row.split()) for row in rows.splitlines() if len(row.split()) == 2}


def inheritance_candidates(records, tasks, head):
    if not (records.control / 'current').exists():
        return {}
    previous = records.current()
    old = json.loads((previous / 'state.json').read_bytes())
    if old['branch'] != records.branch:
        return {}
    definitions = {t['id']: definition_hash(t) for t in json.loads((previous / 'tasks.json').read_bytes())['tasks']}
    eligible = [t['id'] for t in tasks if old['tasks'].get(t['id'], {}).get('status') == 'done'
                and definitions.get(t['id']) == definition_hash(t)]
    if not eligible:
        return {}
    commits = attempt_commits(records.phase, head)
    proofs = {key: (p.get('commit'), p.get('attempt_id')) for key, p in old['tasks'].items()}
    if any(not proofs[key][0] for key in eligible):
        # B2 recorded the successful launch and final head but not the per-task commit.
        exists = subprocess.run(['git', 'cat-file', '-e', old['head'] + '^{commit}'], cwd=records.phase,
                                capture_output=True).returncode == 0
        shared = commits & attempt_commits(records.phase, old['head']) if exists else set()
        by_attempt = {attempt: sha for sha, attempt in shared}
        with (previous / 'log.jsonl').open('rb') as log:
            rows = [json.loads(line) for line in log.read(old['log_offset']).splitlines()]
        if old.get('pending_log'):
            rows.append(old['pending_log'])
        for row in rows:
            if row.get('final_status') == 'done' and not proofs[row['task']][0]:
                attempt = row['attempt_id']
                proofs[row['task']] = by_attempt.get(attempt), attempt
    return {key: {'commit': proofs[key][0], 'attempt_id': proofs[key][1], 'summary': old['tasks'][key]['summary'],
                  'source_run': previous.name} for key in eligible if proofs[key] in commits}


def previous_lessons(records):
    """Carry the last run's worklog and the dead ends of its unfinished tasks into a renewed run."""
    if not (records.control / 'current').exists():
        return [], {}
    old = json.loads((records.current() / 'state.json').read_bytes())
    if old['branch'] != records.branch:
        return [], {}
    tag = '[previous run] '
    lessons = {key: [item if item.startswith(tag) else tag + item for item in p.get('ruled_out', [])]
               for key, p in old['tasks'].items() if p['status'] != 'done' and p.get('ruled_out')}
    return list(old.get('worklog', [])), lessons


def flush_log(directory, state):
    """Replay a pending append at its saved offset, including after a torn write."""
    entry = state.get('pending_log')
    if entry is None:
        return
    data = (json.dumps(entry, ensure_ascii=False) + '\n').encode('utf-8')
    with (directory / 'log.jsonl').open('r+b') as file:
        file.seek(state['log_offset'])
        file.write(data)
        file.truncate()
        file.flush()
        os.fsync(file.fileno())
        state['log_offset'] = file.tell()
    del state['pending_log']
    atomic_write(directory / 'state.json', json_bytes(state))
