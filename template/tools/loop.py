"""Approve and drive one phase ledger. Run and resume from outside the phase worktree."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import check_loop_plan as schema
from loop_process import Stopped, supervised
from loop_records import (LoopError, PhaseRecords, approve, atomic_write, classify_changes, clean, digest,
                          flush_log, inputs, json_bytes, locked, now, rollback, trailer_commit, validate_snapshot)
from phase import BRANCH, PhaseError, git, worktrees


def build_slice(task, current_state, dependencies, previous, cap):
    minimum = (json.dumps(task, ensure_ascii=False, separators=(',', ':'))
               + '\nPlan Current State\n' + current_state)
    if len(minimum) > cap:
        return None
    parts = [minimum]
    if dependencies:
        parts.extend(['\nDependencies\n', '\n'.join(dependencies)])
    if previous:
        parts.extend(['\nPrevious attempt\n', previous])
    return ''.join(parts)[:cap]


def valid_result(value, task_id, commands):
    if not isinstance(value, dict) or value.get('task') != task_id:
        return False
    if not all(isinstance(value.get(key), str) for key in ('summary', 'evidence', 'question')):
        return False
    if len(value['summary']) > 300 or 'gate' not in value or 'wait' not in value:
        return False
    gate, wait = value['gate'], value['wait']
    if value.get('status') == 'blocked':
        return gate in schema.GATES and all(value[key].strip() for key in ('evidence', 'question')) and wait is None
    if value.get('status') == 'partial':
        return gate is None and (wait is None or isinstance(wait, str) and wait in commands)
    return value.get('status') == 'done' and gate is None and wait is None


def excerpt(output):
    output = re.sub(r'(?i)(authorization\s*:\s*(?:bearer|basic)\s+|(?:token|password|api[_-]?key)\s*[=:]\s*)\S+',
                    r'\1[redacted]', output)
    return output[-2000:]


def strand_dependents(tasks, progress):
    while True:
        stranded = [t for t in tasks if progress[t['id']]['status'] == 'todo'
                    and any(progress[d]['status'] in ('failed', 'blocked', 'stranded') for d in t['deps'])]
        if not stranded:
            return
        for task in stranded:
            progress[task['id']].update(status='stranded', reason='dependency')


def final_checkpoint(driver):
    """B3 runs the registered checkpoint and rechecks completed tasks here."""
    return True


def initialize(records):
    phase = records.phase
    paths = inputs(phase)
    blobs = {name: path.read_bytes() for name, path in paths.items()}
    ledger, _ = validate_snapshot(blobs)
    if not clean(phase):
        raise LoopError('phase worktree must be clean before starting')
    run_id = digest(blobs['approval.json'])
    directory = records.root / run_id
    directory.mkdir(exist_ok=True)
    with locked(directory / 'lock'):
        if (directory / 'state.json').exists():
            if json.loads((directory / 'state.json').read_bytes())['branch'] != records.branch:
                raise LoopError('this approval belongs to another phase; renew approval')
            records.select(run_id)
            raise LoopError('this approval already has a run; use resume')
        for name, data in blobs.items():
            atomic_write(directory / name, data)
        approval_path = paths['approval.json'].relative_to(phase).as_posix()
        state = {'run_id': run_id, 'branch': records.branch, 'head': git('rev-parse', 'HEAD', cwd=phase),
                 'approval_path': approval_path, 'approval_blob': git('rev-parse', 'HEAD:' + approval_path, cwd=phase),
                 'status': 'ready', 'reason': '', 'active_seconds': 0.0, 'launches': 0, 'consecutive_failures': 0,
                 'open_attempt': None, 'log_offset': 0,
                 'tasks': {t['id']: {'status': 'todo', 'attempts': 0, 'failures': 0, 'reason': '',
                                     'blocks': [], 'summary': '', 'previous': ''} for t in ledger['tasks']}}
        (directory / 'evidence').mkdir(exist_ok=True)
        (directory / 'log.jsonl').touch()
        atomic_write(directory / 'state.json', json_bytes(state))
        records.select(run_id)
    return directory


class Driver:
    def __init__(self, records, directory, host, runner):
        self.phase, self.directory = records.phase, directory
        self.host, self.runner = host, runner
        self.state = json.loads((directory / 'state.json').read_bytes())
        blobs = {name: (directory / name).read_bytes() for name in ('plan.md', 'tasks.json', 'approval.json')}
        if (self.state['branch'] != records.branch or self.state['run_id'] != directory.name
                or digest(blobs['approval.json']) != directory.name):
            raise LoopError('snapshot does not match this run')
        self.ledger, self.current_state = validate_snapshot(blobs)
        self.budget = self.ledger['budget']
        self.tasks = {task['id']: task for task in self.ledger['tasks']}
        self.progress = self.state['tasks']
        self.pause = directory / 'PAUSE'

    def save(self):
        atomic_write(self.directory / 'state.json', json_bytes(self.state))

    def stop(self, status, reason):
        self.state.update(status=status, reason=reason)
        self.save()
        return self.state

    def execute(self):
        flush_log(self.directory, self.state)
        if self.state['approval_blob'] != git('rev-parse', 'HEAD:' + self.state['approval_path'], cwd=self.phase):
            raise LoopError('different approval; start a new run')
        if self.state['open_attempt'] and self.recover() == 'PAUSE':
            return self.stop('paused', 'PAUSE')
        while True:
            if not clean(self.phase) or git('rev-parse', 'HEAD', cwd=self.phase) != self.state['head']:
                raise LoopError('phase worktree no longer matches the recorded head')
            strand_dependents(self.tasks.values(), self.progress)
            statuses = [p['status'] for p in self.progress.values()]
            if self.pause.exists() or 'blocked' in statuses:
                return self.stop('paused', 'blocked' if 'blocked' in statuses else 'PAUSE')
            if self.state['consecutive_failures'] >= self.budget['consecutive_failures']:
                return self.stop('paused', 'consecutive_failures')
            if all(s == 'done' for s in statuses):
                if final_checkpoint(self):
                    return self.stop('awaiting acceptance', 'all done')
                return self.stop('paused', 'checkpoint')
            if self.state['launches'] >= self.budget['max_launches']:
                return self.stop('incomplete', 'max_launches')
            if self.state['active_seconds'] >= self.budget['active_hours'] * 3600:
                return self.stop('incomplete', 'active_hours')
            task = next((t for t in self.tasks.values() if self.progress[t['id']]['status'] == 'todo'
                         and all(self.progress[d]['status'] == 'done' for d in t['deps'])), None)
            if task is None:
                return self.stop('incomplete', 'no runnable tasks')
            self.attempt(task)

    def attempt(self, task):
        p = self.progress[task['id']]
        deps = [f'{d}: {self.progress[d]["summary"]}' for d in task['deps']]
        prompt = build_slice(task, self.current_state, deps, p['previous'], self.budget['slice_chars'])
        if prompt is None:
            p.update(status='failed', reason='slice')
            self.save()
            return
        role = task['tier'] if p['failures'] < 2 else 'implementer-core'
        attempt_id = uuid.uuid4().hex
        record = {'run_id': self.directory.name, 'attempt_id': attempt_id, 'task': task['id'],
                  'kind': 'retry' if p['attempts'] else 'work', 'role': role, 'host': self.ledger['host'],
                  'model': 'fake', 'effort': 'fake', 'base': self.state['head'],
                  'start': now(), 'active_seconds': 0.0, 'wait_seconds': 0, 'claimed_status': None,
                  'tool_calls': None, 'tool_budget': None, 'files_changed': [], 'commands': [],
                  'evidence': 'evidence/' + attempt_id}
        evidence = self.directory / record['evidence']
        evidence.mkdir()
        atomic_write(evidence / 'prompt.txt', prompt.encode('utf-8'))
        p['attempts'] += 1
        p['status'] = 'doing'
        self.state['launches'] += 1
        self.state.update(status='running', reason='', open_attempt=record)
        self.save()
        timeout = min(self.budget['launch_timeout_min'] * 60,
                      self.budget['active_hours'] * 3600 - self.state['active_seconds'])

        def heartbeat(elapsed):
            if elapsed - record['active_seconds'] >= 1:
                record['active_seconds'] = min(elapsed, timeout)
                self.save()

        started = time.monotonic()
        result, reason = None, ''
        try:
            args = (role, record['model'], record['effort'], prompt, self.phase, timeout)
            result = supervised(self.host.launch, args, self.pause, timeout, heartbeat)
        except Stopped as error:
            reason = str(error)
        finally:
            record['active_seconds'] = min(time.monotonic() - started, timeout)
            self.save()
        atomic_write(evidence / 'result.json', json_bytes(result))
        if isinstance(result, dict):
            record['claimed_status'] = result.get('status')
            record['tool_calls'] = result.get('tool_calls')
            record['tool_budget'] = result.get('tool_budget')
        reason = self.classify(task, record) or reason
        if not reason:
            if not valid_result(result, task['id'], self.ledger['commands']):
                reason = 'malformed'
            elif result['status'] == 'blocked':
                reason = 'blocked'
            elif result['status'] == 'partial':
                reason = 'wait-not-implemented' if result['wait'] is not None else 'partial'
            else:
                reason = self.accept(task, record)
        if not reason:
            reason = self.commit(record)
        self.finish(task, record, result, reason)

    def classify(self, task, record, expected_head=None):
        changed, outside = classify_changes(self.phase, record['base'], task['files'])
        record['files_changed'] = sorted(set(record['files_changed']).union(changed))
        if outside:
            atomic_write(self.directory / record['evidence'] / 'scope.json', json_bytes(outside))
            return 'scope'
        if git('rev-parse', 'HEAD', cwd=self.phase) != (expected_head or record['base']):
            return 'unexpected commit'
        return ''

    def accept(self, task, record, expected_head=None):
        timeout = self.budget['launch_timeout_min'] * 60
        args = (task['accept'], self.phase, timeout)
        try:
            code, output = supervised(self.runner.run, args, self.pause, timeout)
            reason = 'accept' if code else ''
        except Stopped as error:
            code, output, reason = None, str(error), str(error)
        command = {'command': task['accept'], 'exit_code': code, 'output': excerpt(output)}
        record['commands'].append(command)
        atomic_write(self.directory / record['evidence'] / 'accept.json', json_bytes(record['commands']))
        self.save()
        return self.classify(task, record, expected_head) or reason

    def commit(self, record):
        git('add', '-A', cwd=self.phase)
        result = subprocess.run(['git', 'commit', '--allow-empty', '-m', 'loop: ' + record['task'],
                                 '-m', 'Attempt-Id: ' + record['attempt_id']], cwd=self.phase,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
        if result.returncode:
            output = excerpt(result.stdout)
            atomic_write(self.directory / record['evidence'] / 'commit.txt', output.encode('utf-8'))
            return 'commit rejected'
        return ''

    def finish(self, task, record, result, reason):
        p = self.progress[task['id']]
        evidence = self.directory / record['evidence']
        if reason:
            rollback(self.phase, record['base'], evidence)
            status = 'failed' if p['attempts'] >= task['max_attempts'] else 'todo'
            previous = [reason]
            if valid_result(result, task['id'], self.ledger['commands']):
                previous.extend([result['summary'], result['evidence'], result['question']])
            if record['commands']:
                previous.append(record['commands'][-1]['output'])
            if reason == 'commit rejected':
                previous.append((evidence / 'commit.txt').read_text(encoding='utf-8'))
            if record['files_changed']:
                previous.append('Changed files: ' + ', '.join(record['files_changed']))
            previous.append('Evidence: ' + str(evidence))
            if reason == 'blocked':
                gate = result['gate']
                previous.insert(1, gate)
                p['blocks'].append(gate)
                if p['blocks'].count(gate) >= 2 or len(p['blocks']) >= 3:
                    status = 'blocked'
            else:
                p['failures'] += 1
                self.state['consecutive_failures'] += 1
            p['previous'] = '\n'.join(previous)[:self.budget['slice_chars']]
        else:
            status = 'done'
            self.state['consecutive_failures'] = 0
            p['summary'] = result['summary']
            self.state['head'] = git('rev-parse', 'HEAD', cwd=self.phase)
        p.update(status=status, reason=reason)
        record.update(end=now(), final_status=status, reason=reason)
        self.state['active_seconds'] += record['active_seconds']
        self.state.update(open_attempt=None, pending_log=record)
        self.save()
        flush_log(self.directory, self.state)

    def recover(self):
        record = self.state['open_attempt']
        task = self.tasks[record['task']]
        commit = trailer_commit(self.phase, record['base'], record['attempt_id'])
        if not commit:
            self.classify(task, record)
            self.finish(task, record, None, 'interrupted')
            return
        if commit != git('rev-parse', 'HEAD', cwd=self.phase) or git('rev-parse', commit + '^', cwd=self.phase) != record['base']:
            raise LoopError('phase history diverged after the attempt commit')
        if self.pause.exists():
            return 'PAUSE'
        evidence = self.directory / record['evidence']
        if not clean(self.phase):
            # The driver may also have died during an earlier confirmation. Test the actual commit.
            interrupted = evidence / ('recovery-' + uuid.uuid4().hex)
            interrupted.mkdir()
            rollback(self.phase, commit, interrupted)
        result = json.loads((evidence / 'result.json').read_bytes())
        reason = self.classify(task, record, commit)
        if not reason:
            reason = self.accept(task, record, commit)
        if reason == 'PAUSE':
            return 'PAUSE'
        if not reason and not clean(self.phase):
            reason = 'recovered acceptance changed the commit'
        self.finish(task, record, result, reason)


def drive(phase, *, resume=False, runner=None, host=None):
    phase = Path(phase).resolve()
    if Path(__file__).resolve().is_relative_to(phase):
        raise LoopError('driver is inside the phase worktree')
    if runner is None or not runner.self_test():
        raise LoopError('isolation unavailable')
    if host is None:
        raise LoopError('host unavailable')
    records = PhaseRecords(phase)
    with locked(records.control / 'lock'):
        directory = records.current() if resume else initialize(records)
        with locked(directory / 'lock'):
            return Driver(records, directory, host, runner).execute()


def control(command, phase):
    records = PhaseRecords(phase)
    directory = records.current()
    flag = directory / 'PAUSE'
    if command == 'pause':
        flag.touch()
        return 'pause requested'
    if command == 'unpause':
        with locked(directory / 'lock'):
            state = json.loads((directory / 'state.json').read_bytes())
            if state['reason'] == 'consecutive_failures':
                state['consecutive_failures'] = 0
                atomic_write(directory / 'state.json', json_bytes(state))
            flag.unlink(missing_ok=True)
        return 'unpaused'
    state = json.loads((directory / 'state.json').read_bytes())
    return json.dumps({'run_id': directory.name, 'status': state['status'], 'reason': state['reason'],
                       'pause_requested': flag.exists(), 'tasks': {k: v['status'] for k, v in state['tasks'].items()}})


def default_phase():
    phases = [path for path, branch in worktrees(Path.cwd()) if BRANCH.fullmatch(branch)]
    if len(phases) != 1:
        raise LoopError('specify --phase <worktree>')
    return phases[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('approve', 'run', 'resume', 'status', 'pause', 'unpause'):
        sub = commands.add_parser(name)
        sub.add_argument('--phase', type=Path, required=name in ('run', 'resume'))
        if name == 'approve':
            sub.add_argument('--by', required=True)
    args = parser.parse_args(argv)
    try:
        phase = args.phase or default_phase()
        if args.command == 'approve':
            print(approve(phase, args.by))
        elif args.command in ('run', 'resume'):
            print(drive(phase, resume=args.command == 'resume')['status'])
        else:
            print(control(args.command, phase))
    except (LoopError, PhaseError, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f'[loop] {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
