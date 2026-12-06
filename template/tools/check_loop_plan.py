"""Validate loop ledgers and approvals in the active plan tree or Git's index."""
import argparse
from datetime import datetime
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path, PurePosixPath
import re
import subprocess

from check_docs import ACTIVE_DIR, ROOT, active_plans, git

DEFAULT_BUDGET = {'active_hours': 10, 'max_launches': 300, 'launch_timeout_min': 45,
                  'consecutive_failures': 4, 'slice_chars': 4000}
GATES = ('roadmap_direction', 'weaken_acceptance', 'core_invariant', 'delete_evidence', 'budget', 'external_decision')
RECORDS = ('tasks.json', 'approval.json')

def nonempty(value):
    return isinstance(value, str) and bool(value.strip())

def string_list(value):
    return isinstance(value, list) and all(nonempty(item) for item in value)

def positive_int(value):
    return type(value) is int and value > 0

def progress_errors(data):
    return [f'{key} is a progress field and cannot appear in the ledger' for key in ('status', 'attempts') if key in data]

def task_errors(task):
    errors = progress_errors(task)
    for key in ('id', 'title', 'spec', 'accept'):
        if not nonempty(task.get(key)):
            errors.append(f'{key} must be a non-empty string')
    if isinstance(task.get('spec'), str) and len(task['spec']) > 600:
        errors.append('spec exceeds 600 characters')
    if not string_list(task.get('deps')):
        errors.append('deps must be a list of task ids')
    if not string_list(task.get('files')) or not task['files']:
        errors.append('files must be a non-empty list of globs')
    if task.get('tier') not in ('implementer-spec', 'implementer-core'):
        errors.append('tier must be implementer-spec or implementer-core')
    if not positive_int(task.get('max_attempts')):
        errors.append('max_attempts must be a positive integer')
    return errors

def validate_tasks(tasks):
    if not isinstance(tasks, list):
        return ['tasks must be a list']
    errors, graph = [], {}
    for index, task in enumerate(tasks):
        if not isinstance(task, dict):
            errors.append(f'tasks[{index}] must be an object')
            continue
        errors.extend(f'tasks[{index}].{error}' for error in task_errors(task))
        task_id = task.get('id')
        if nonempty(task_id):
            if task_id in graph:
                errors.append(f'duplicate task id {task_id!r}')
            graph[task_id] = task['deps'] if string_list(task.get('deps')) else []
    for task_id, deps in graph.items():
        errors.extend(f'{task_id}.deps: unknown task {dep!r}' for dep in deps if dep not in graph)
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        errors.append('dependency cycle: ' + ' -> '.join(error.args[1]))
    return errors

def validate_ledger(data) -> list[str]:
    """Check an in-memory candidate. The repository check also binds it to the sole active plan."""
    if not isinstance(data, dict):
        return ['ledger must be an object']
    errors = progress_errors(data)
    if type(data.get('version')) is not int or data['version'] != 1:
        errors.append('version must be the integer 1')
    plan = data.get('plan')
    if (not nonempty(plan) or not plan.startswith(ACTIVE_DIR) or PurePosixPath(plan).suffix != '.md'
            or PurePosixPath(plan).as_posix() != plan or '..' in PurePosixPath(plan).parts or '\\' in plan):
        errors.append(f'plan must be a relative Markdown path under {ACTIVE_DIR}')
    if data.get('host') not in ('claude', 'codex'):
        errors.append('host must be claude or codex')
    budget = data.get('budget')
    if isinstance(budget, dict):
        for key in DEFAULT_BUDGET:
            if not positive_int(budget.get(key)):
                errors.append(f'budget.{key} must be a positive integer')
        errors.extend(f'unknown budget key {key!r}' for key in budget.keys() - DEFAULT_BUDGET.keys())
    else:
        errors.append('budget must be an object')
    if not string_list(data.get('protected')):
        errors.append('protected must be a list of path globs')
    gates = data.get('gates')
    if isinstance(gates, dict):
        for key, globs in gates.items():
            if key not in GATES:
                errors.append(f'unknown gate {key!r}')
            if not string_list(globs):
                errors.append(f'gates.{key} must be a list of path globs')
    else:
        errors.append('gates must be an object')
    commands = data.get('commands')
    if not isinstance(commands, dict) or not all(nonempty(k) and nonempty(v) for k, v in commands.items()):
        errors.append('commands must map non-empty command ids to non-empty command strings')
    checkpoints = data.get('checkpoints')
    if isinstance(checkpoints, dict):
        if not positive_int(checkpoints.get('every_done')):
            errors.append('checkpoints.every_done must be a positive integer')
        if checkpoints.get('rerun_done_accepts') is not True:
            errors.append('checkpoints.rerun_done_accepts must be true')
        if not isinstance(checkpoints.get('final_review', False), bool):
            errors.append('checkpoints.final_review must be true or false')
        if not string_list(checkpoints.get('commands')):
            errors.append('checkpoints.commands must be a list of registered command ids')
        elif isinstance(commands, dict):
            errors.extend(f'checkpoints.commands: unknown command {key!r}'
                          for key in checkpoints['commands'] if key not in commands)
    else:
        errors.append('checkpoints must be an object')
    return errors + validate_tasks(data.get('tasks'))

def validate_approval(data):
    if not isinstance(data, dict):
        return ['approval must be an object']
    errors = []
    if not nonempty(data.get('approved_by')):
        errors.append('approved_by must be a non-empty string')
    stamp = data.get('approved_at')
    try:
        if not isinstance(stamp, str) or not re.match(r'^\d{4}-\d\d-\d\d[Tt ]\d\d', stamp):
            raise ValueError
        if not re.search(r'(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$', stamp) or datetime.fromisoformat(stamp).utcoffset() is None:
            raise ValueError
    except ValueError:
        errors.append('approved_at must be an ISO 8601 timestamp with a timezone offset')
    for key in ('plan_sha256', 'ledger_sha256'):
        if not isinstance(data.get(key), str) or not re.fullmatch('[0-9a-fA-F]{64}', data[key]):
            errors.append(f'{key} must be 64 hexadecimal characters')
    return errors

def active_files(root, staged):
    """Yield (relative path, index blob id or None, regular file) from one snapshot."""
    if staged:
        for entry in git(root, 'ls-files', '--stage', '-z', '--', ACTIVE_DIR).split(b'\0'):
            if not entry:
                continue
            meta, raw_name = entry.split(b'\t', 1)
            mode, oid, stage = meta.split()
            name = raw_name.decode('utf-8')
            if stage != b'0':
                raise ValueError(f'{name}: unmerged index entry')
            yield name, oid.decode('ascii'), mode in (b'100644', b'100755')
    else:
        for path in (root / ACTIVE_DIR).rglob('*'):
            if path.is_symlink() or not path.is_dir():
                yield path.relative_to(root).as_posix(), None, not path.is_symlink() and path.is_file()

def check_loop_plan(root: Path, staged=False) -> list[str]:
    errors = []
    try:
        files = {name: (oid, regular) for name, oid, regular in active_files(root, staged)}
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        return [f'{ACTIVE_DIR}: {error}']
    plans = active_plans(files)
    for name, (oid, regular) in sorted(files.items()):
        record = PurePosixPath(name)
        if record.name not in RECORDS:
            continue
        if not regular:
            errors.append(f'{name}: must be a regular file')
            continue
        try:
            raw = git(root, 'cat-file', 'blob', oid) if staged else (root / name).read_bytes()
            data = json.loads(raw.decode('utf-8-sig'))
        except (OSError, ValueError, RecursionError, subprocess.CalledProcessError) as error:
            errors.append(f'{name}: cannot read JSON: {error}')
            continue
        if record.name == 'approval.json':
            issues = validate_approval(data)
            if record.with_name('tasks.json').as_posix() not in files:
                issues.append('approval requires a sibling tasks.json')
        else:
            issues = validate_ledger(data)
            expected = record.parent.as_posix() + '.md'
            if plans != [expected] or not files[expected][1] or not isinstance(data, dict) or data.get('plan') != expected:
                issues.append(f'plan must name the sole active plan and its ledger directory must match (expected {expected})')
        errors.extend(f'{name}: {issue}' for issue in issues)
    return errors

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--staged', action='store_true', help='Validate the Git index (pre-commit).')
    errors = check_loop_plan(ROOT, parser.parse_args().staged)
    if errors:
        print('\n'.join(errors))
        return 1
    print('loop plans OK')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
