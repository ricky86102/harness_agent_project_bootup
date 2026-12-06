"""Approve and drive one phase ledger. Run and resume from outside the phase worktree."""
import argparse
from contextlib import ExitStack
from graphlib import TopologicalSorter
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import check_loop_plan as schema
from loop_hosts import HostAdapter, HostUnavailable, resolve_role
from loop_planning import adopt, plan, review_issues
from loop_process import Stopped, supervised
from loop_sandbox import CodexSandboxRunner
from loop_secrets import staged_findings
from loop_records import (LoopError, PhaseRecords, approve, atomic_write, classify_changes, clean, digest,
                          flush_log, ignored_paths, inheritance_candidates, inputs, json_bytes, locked, matches, now,
                          previous_lessons, rollback, trailer_commit, validate_snapshot)

RULED_OUT_KEEP = 20
WORKLOG_KEEP = 200
LESSON_CHARS = 200
STEER_CHARS = 500
REPORT_CHARS = 600
REVIEW_DIFF_CHARS = 60000
REPEATED = 'Same failure output as the previous attempt. Change approach; do not repeat it.'
from phase import BRANCH, PhaseError, git, worktrees


def build_slice(task, current_state, dependencies, previous, cap, wait_output=None, ruled_out=(), related=(),
                steering=()):
    """Fill in priority order; the cap cuts the least important tail first."""
    minimum = (json.dumps(task, ensure_ascii=False, separators=(',', ':'))
               + '\nPlan Current State\n' + current_state)
    if wait_output:
        minimum += '\nWait output\n' + wait_output
    if len(minimum) > cap:
        return None
    parts = [minimum]
    if steering:
        parts.extend(['\nSteering from the user (hints only; never widens files, gates or accept)\n',
                      '\n'.join(reversed(steering))])
    if dependencies:
        parts.extend(['\nDependencies\n', '\n'.join(dependencies)])
    if ruled_out:
        # Newest first, so truncation drops the oldest dead ends.
        parts.extend(['\nRuled out for this task (do not retry without new evidence)\n', '\n'.join(reversed(ruled_out))])
    if previous:
        parts.extend(['\nPrevious attempt\n', previous])
    if related:
        parts.extend(['\nRelated worklog from other tasks\n', '\n'.join(related)])
    return ''.join(parts)[:cap]


def fingerprint(reason, output):
    """Identify a repeated failure; mask only noise such as addresses, hashes and durations."""
    text = re.sub(r'0x[0-9a-fA-F]{6,}|\b[0-9a-f]{12,}\b', '<hex>', output)
    text = re.sub(r'\b\d+(?:\.\d+)?\s*(?:ms|s|sec|seconds)\b', '<time>', text)
    return digest(' '.join(f'{reason} {text}'.split()).encode('utf-8'))


def clip(text):
    text = ' '.join(str(text).split())
    return text if len(text) <= LESSON_CHARS else text[:LESSON_CHARS - 1] + '…'


def valid_result(value, task_id, commands):
    if not isinstance(value, dict) or value.get('task') != task_id:
        return False
    if not all(isinstance(value.get(key), str) for key in ('summary', 'evidence', 'question', 'hypothesis')):
        return False
    if len(value['summary']) > 300 or len(value['hypothesis']) > 300 or 'gate' not in value or 'wait' not in value:
        return False
    ruled_out = value.get('ruled_out')
    if not isinstance(ruled_out, list) or len(ruled_out) > 5 or not all(
            isinstance(item, str) and len(item) <= LESSON_CHARS for item in ruled_out):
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


def denial_records(evidence, result):
    """Read {tool, target, reason}; target is a slash-separated worktree-relative path."""
    entries = result.get('denials', []) if isinstance(result, dict) else []
    entries = list(entries) if isinstance(entries, list) else [None]
    path = evidence / 'denials.jsonl'
    if path.exists():
        for line in path.read_bytes().splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:
                entries.append(None)
    for entry in entries:
        if isinstance(entry, dict) and all(schema.nonempty(entry.get(k)) for k in ('tool', 'target', 'reason')):
            yield entry
        else:
            yield {'tool': '', 'target': '', 'reason': 'malformed denial record'}


def initialize(records, paths=None):
    phase = records.phase
    paths = paths or inputs(phase)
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
        head = git('rev-parse', 'HEAD', cwd=phase)
        worklog, lessons = previous_lessons(records)
        state = {'run_id': run_id, 'branch': records.branch, 'head': head,
                 'approval_path': approval_path, 'approval_blob': git('rev-parse', 'HEAD:' + approval_path, cwd=phase),
                 'start_head': head, 'status': 'ready', 'reason': '', 'active_seconds': 0.0, 'launches': 0, 'consecutive_failures': 0,
                 'open_attempt': None, 'log_offset': 0, 'wait_seconds': 0.0, 'new_done': 0,
                 'inheritance': inheritance_candidates(records, ledger['tasks'], head),
                 'worklog': worklog[-WORKLOG_KEEP:],
                 'tasks': {t['id']: {'status': 'todo', 'attempts': 0, 'failures': 0, 'reason': '',
                                     'blocks': [], 'summary': '', 'previous': '',
                                     'ruled_out': lessons.get(t['id'], [])[-RULED_OUT_KEEP:]}
                           for t in ledger['tasks']}}
        (directory / 'evidence').mkdir(exist_ok=True)
        (directory / 'log.jsonl').touch()
        atomic_write(directory / 'state.json', json_bytes(state))
        records.select(run_id)
    return directory


class Driver:
    def __init__(self, records, directory, host, runner, settings=None):
        self.phase, self.directory = records.phase, directory
        self.host, self.runner = host, runner
        self.state = json.loads((directory / 'state.json').read_bytes())
        blobs = {name: (directory / name).read_bytes() for name in ('plan.md', 'tasks.json', 'approval.json')}
        if (self.state['branch'] != records.branch or self.state['run_id'] != directory.name
                or digest(blobs['approval.json']) != directory.name):
            raise LoopError('snapshot does not match this run')
        self.ledger, self.current_state = validate_snapshot(blobs)
        if self.host is None:
            self.host = HostAdapter(self.ledger['host'], settings)
        self.budget = self.ledger['budget']
        self.tasks = {task['id']: task for task in self.ledger['tasks']}
        self.progress = self.state['tasks']
        self.pause = directory / 'PAUSE'
        self.state.setdefault('wait_seconds', 0.0)
        self.state.setdefault('new_done', sum(p['status'] == 'done' for p in self.progress.values()))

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
        if self.state.get('verification') and self.recover_verification() == 'checkpoint':
            return self.stop('paused', 'checkpoint')
        record = self.state['open_attempt']
        if record and ('rollback_reason' in record or self.progress[record['task']]['status'] != 'waiting'):
            if self.recover() == 'PAUSE':
                return self.stop('paused', 'PAUSE')
        while True:
            strand_dependents(self.tasks.values(), self.progress)
            statuses = [p['status'] for p in self.progress.values()]
            if self.pause.exists() or 'blocked' in statuses:
                return self.stop('paused', 'blocked' if 'blocked' in statuses else 'PAUSE')
            waiting = next((self.tasks[key] for key, p in self.progress.items() if p['status'] == 'waiting'), None)
            if waiting and self.state['open_attempt']:
                if self.run_wait(waiting, self.state['open_attempt']) == 'PAUSE':
                    return self.stop('paused', 'PAUSE')
                continue
            if not waiting and (not clean(self.phase) or git('rev-parse', 'HEAD', cwd=self.phase) != self.state['head']):
                raise LoopError('phase worktree no longer matches the recorded head')
            if self.state.get('inheritance'):
                self.inherit()
                continue
            if self.state['consecutive_failures'] >= self.budget['consecutive_failures']:
                return self.stop('paused', 'consecutive_failures')
            final = all(s == 'done' for s in statuses)
            if final or self.state['new_done'] >= self.ledger['checkpoints']['every_done']:
                if not self.checkpoint():
                    return self.stop('paused', 'checkpoint')
                if final:
                    if self.final_review() == 'PAUSE':
                        return self.stop('paused', 'PAUSE')
                    return self.stop('awaiting acceptance', 'all done')
            if self.state['launches'] >= self.budget['max_launches']:
                return self.stop('incomplete', 'max_launches')
            if self.state['active_seconds'] >= self.budget['active_hours'] * 3600:
                return self.stop('incomplete', 'active_hours')
            task = waiting or next((t for t in self.tasks.values()
                                    if self.progress[t['id']]['status'] == 'todo'
                                    and all(self.progress[d]['status'] == 'done' for d in t['deps'])), None)
            if task is None:
                return self.stop('incomplete', 'no runnable tasks')
            self.attempt(task)

    def attempt(self, task):
        p = self.progress[task['id']]
        waiting = p.get('wait_context')
        deps = [f'{d}: {self.progress[d]["summary"]}' for d in task['deps']]
        prompt = build_slice(task, self.current_state, deps, p['previous'], self.budget['slice_chars'],
                             waiting['output'] if waiting else None, p.get('ruled_out', []), self.related(task),
                             p.get('steer', []))
        if prompt is None:
            if waiting:
                rollback(self.phase, waiting['base'], self.directory / waiting['evidence'], waiting['ignored_before'])
                del p['wait_context']
            p.update(status='failed', reason='slice')
            self.save()
            return
        role = task['tier'] if p['failures'] < 2 and not p.get('repeated') else 'implementer-core'
        definition = resolve_role(self.ledger['host'], role)
        attempt_id = uuid.uuid4().hex
        ignored = ignored_paths(self.phase)
        record = {'run_id': self.directory.name, 'attempt_id': attempt_id, 'task': task['id'],
                  'kind': 'resume-after-wait' if waiting else ('retry' if p['attempts'] else 'work'),
                  'role': role, 'host': self.ledger['host'], 'model': definition.model, 'effort': definition.effort,
                  'base': waiting['base'] if waiting else self.state['head'],
                  'ignored_before': waiting['ignored_before'] if waiting else ignored,
                  'start': now(), 'active_seconds': 0.0, 'wait_seconds': 0, 'claimed_status': None,
                  'tool_calls': None, 'tool_budget': definition.tool_budget, 'files_changed': [], 'commands': [],
                  'evidence': 'evidence/' + attempt_id}
        evidence = self.directory / record['evidence']
        evidence.mkdir()
        if hasattr(self.host, 'prepare_worker'):
            self.host.prepare_worker(self.phase, evidence, self.directory.parent, self.ledger['protected'])
        atomic_write(evidence / 'prompt.txt', prompt.encode('utf-8'))
        if waiting:
            p['resumes'] = p.get('resumes', 0) + 1
            record['ignored_at_launch'] = ignored
        else:
            p['attempts'] += 1
        p.pop('gate', None)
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
        except HostUnavailable as error:
            reason = 'host unavailable'
            record['host_error'] = str(error)
        except Stopped as error:
            reason = str(error)
        finally:
            record['active_seconds'] = min(time.monotonic() - started, timeout)
            self.save()
        atomic_write(evidence / 'result.json', json_bytes(result))
        if isinstance(result, dict):
            record['claimed_status'] = result.get('status')
            record['tool_calls'] = result.get('tool_calls')
            record['turns'] = result.get('turns')
            record['exit_code'] = result.get('exit_code')
        reason = self.classify(task, record, result=result) or reason
        if not reason:
            if not valid_result(result, task['id'], self.ledger['commands']):
                reason = 'malformed'
            elif result['status'] == 'blocked':
                reason = 'blocked'
            elif result['wait'] is not None:
                if p.get('resumes', 0) < task['max_attempts']:
                    record['wait_key'] = result['wait']
                    p.update(status='waiting', reason='wait')
                    self.save()
                    return
                reason = 'wait limit'
            elif result['status'] == 'partial':
                reason = 'partial'
            else:
                reason = self.accept(task, record)
        if not reason:
            reason = self.commit(record)
        self.finish(task, record, result, reason)
        if 'host_error' in record:
            raise HostUnavailable(record['host_error'])

    def final_review(self):
        """Optional independent read-only review of the cumulative diff. A fail is reported, never a pause."""
        if not self.ledger['checkpoints'].get('final_review') or 'final_review' in self.state:
            return None
        base, head = self.state.get('start_head'), self.state['head']
        evidence = self.directory / 'evidence' / ('final-review-' + uuid.uuid4().hex)
        evidence.mkdir()
        review = {'base': base, 'head': head, 'evidence': str(evidence)}
        if not base:
            review.update(verdict='unavailable', error='run has no recorded start head')
        else:
            diff = git('diff', base, head, cwd=self.phase)
            sections = {'mode': 'final_review', 'phase_plan': (self.directory / 'plan.md').read_text(encoding='utf-8-sig'),
                        'tasks': [{key: task[key] for key in ('id', 'spec', 'accept')} for task in self.tasks.values()],
                        'changed_files': git('diff', '--name-only', base, head, cwd=self.phase).splitlines(),
                        'diff': diff[:REVIEW_DIFF_CHARS], 'diff_truncated': len(diff) > REVIEW_DIFF_CHARS}
            prompt = json.dumps(sections, ensure_ascii=False)
            atomic_write(evidence / 'prompt.txt', prompt.encode('utf-8'))
            ignored = ignored_paths(self.phase)
            timeout = self.budget['launch_timeout_min'] * 60
            started = time.monotonic()
            reply = None
            try:
                definition = resolve_role(self.ledger['host'], 'loop-reviewer')
                args = ('loop-reviewer', definition.model, definition.effort, prompt, self.phase, timeout)
                reply = supervised(self.host.launch, args, self.pause, timeout)
                review_issues(reply if isinstance(reply, dict) else {})
                review.update(verdict=reply['verdict'], issues=reply['issues'])
            except Stopped as error:
                if str(error) == 'PAUSE':
                    return 'PAUSE'
                review.update(verdict='unavailable', error=str(error))
            except (HostUnavailable, ValueError) as error:
                review.update(verdict='unavailable', error=str(error))
            finally:
                self.state['active_seconds'] += time.monotonic() - started
                atomic_write(evidence / 'result.json', json_bytes(reply))
            if not clean(self.phase) or git('rev-parse', 'HEAD', cwd=self.phase) != head:
                rollback(self.phase, head, evidence, ignored)
                review.update(verdict='unavailable', error='reviewer changed the worktree')
        self.state['final_review'] = review
        self.save()
        return None

    def related(self, task):
        """Lessons from other tasks whose attempts touched this task's files, newest first."""
        lines = []
        for entry in reversed(self.state.get('worklog', [])):
            if entry['task'] != task['id'] and any(matches(name, glob) for name in entry['files'] for glob in task['files']):
                lines.extend(f"{entry['task']} ({entry['outcome']}): {item}" for item in entry['lessons'])
        return lines

    def record_lessons(self, task, record, result, reason):
        """Keep what each attempt disproved; a fresh worker never sees older attempts otherwise."""
        if reason == 'host unavailable':
            return
        p = self.progress[task['id']]
        valid = valid_result(result, task['id'], self.ledger['commands'])
        lessons = [clip(item) for item in result['ruled_out'] if item.strip()] if valid else []
        if reason:
            hypothesis = result['hypothesis'].strip() if valid else ''
            lessons.insert(0, clip(f"attempt {p['attempts']} failed ({reason})" + (f': {hypothesis}' if hypothesis else '')))
            p['ruled_out'] = (p.get('ruled_out', []) + lessons)[-RULED_OUT_KEEP:]
        if lessons:
            worklog = self.state.setdefault('worklog', [])
            worklog.append({'run': self.directory.name, 'task': task['id'], 'attempt_id': record['attempt_id'],
                            'outcome': reason or 'done', 'files': record['files_changed'], 'lessons': lessons})
            del worklog[:-WORKLOG_KEEP]

    def classify(self, task, record, expected_head=None, result=None, pristine=False):
        evidence = self.directory / record['evidence']
        denials = list(denial_records(evidence, result))
        changed, reason, targets = classify_changes(
            self.phase, record['base'], task['files'] if task else [], protected=self.ledger['protected'],
            gates=self.ledger['gates'], ignored_before=record.get('ignored_before'), denials=denials)
        record['files_changed'] = sorted(set(record['files_changed']).union(changed))
        if reason:
            atomic_write(evidence / 'classification.json', json_bytes({'reason': reason, 'paths': targets, 'denials': denials}))
            if reason != 'scope':
                record['gate'] = reason
                return 'blocked'
            atomic_write(evidence / 'scope.json', json_bytes(targets))
            return reason
        head = git('rev-parse', 'HEAD', cwd=self.phase)
        if head != (expected_head or record['base']):
            record['unexpected_head'] = head
            return 'unexpected commit'
        if pristine and (changed or not clean(self.phase)):
            return 'changed tested commit'
        return ''

    def accept(self, task, record, expected_head=None):
        reason = self.command(task['accept'], record, 'accept')
        return self.classify(task, record, expected_head) or reason

    def command(self, command, record, kind):
        timeout = self.budget['launch_timeout_min'] * 60
        started = time.monotonic()
        try:
            code, output = supervised(self.runner.run, (command, self.phase, timeout), self.pause, timeout)
            reason = kind if code and kind != 'wait' else ''
        except Stopped as error:
            code, output, reason = None, str(error), str(error)
        item = {'kind': kind, 'command': command, 'exit_code': code, 'output': excerpt(output)}
        if record.get('checking'):
            item['name'] = record['checking']['name']
        evidence = self.directory / record['evidence']
        if kind == 'wait':
            elapsed = time.monotonic() - started
            self.state['wait_seconds'] += elapsed
            record['wait_seconds'] += elapsed
            path = evidence / f"wait-{len(record['commands']) + 1}.txt"
            atomic_write(path, item['output'].encode('utf-8'))
            item['output_path'] = str(path)
            if reason != 'PAUSE':
                record['wait_outcome'] = reason
        record['commands'].append(item)
        atomic_write(evidence / (kind + '.json'), json_bytes(record['commands']))
        self.save()
        return reason

    def run_wait(self, task, record):
        p = self.progress[task['id']]
        evidence = self.directory / record['evidence']
        result = json.loads((evidence / 'result.json').read_bytes())
        reason = self.classify(task, record)
        if not reason:
            if 'wait_outcome' in record:
                reason = record['wait_outcome']
            else:
                reason = self.command(self.ledger['commands'][record['wait_key']], record, 'wait')
            reason = self.classify(task, record) or reason
        if reason == 'PAUSE':
            self.save()
            return reason
        if reason:
            self.finish(task, record, result, reason)
            return
        p['wait_context'] = {'base': record['base'], 'ignored_before': record['ignored_before'],
                             'output': record['commands'][-1]['output_path'], 'evidence': record['evidence']}
        p['previous'] = f"{result['summary']}\n{record['wait_key']} exit code: {record['commands'][-1]['exit_code']}"
        self.close_attempt(record, 'waiting', 'wait')

    def verify_commands(self, kind, commands):
        """Check a sequence against one immutable commit, journaling before any command runs."""
        record = {'kind': kind, 'base': self.state['head'], 'ignored_before': ignored_paths(self.phase),
                  'evidence': f'evidence/{kind}-{uuid.uuid4().hex}', 'commands': [], 'files_changed': []}
        evidence = self.directory / record['evidence']
        evidence.mkdir()
        self.state['verification'] = record
        self.save()
        reason = ''
        for label, name, command in commands:
            record['checking'] = {'kind': label, 'name': name}
            self.save()
            reason = self.command(command, record, label)
            task = self.tasks[name] if label == 'accept' else None
            reason = self.classify(task, record, pristine=True) or reason
            if reason:
                break
        if not reason:
            reason = self.classify(None, record, pristine=True)
        record['reason'] = reason
        if reason:
            self.save()
            rollback(self.phase, record['base'], evidence, record['ignored_before'])
        atomic_write(evidence / 'verification.json', json_bytes(record))
        del self.state['verification']
        return record

    def recover_verification(self):
        record = self.state.pop('verification')
        evidence = self.directory / record['evidence']
        rollback(self.phase, record['base'], evidence, record['ignored_before'])
        if record['kind'] == 'inherited' and record.get('reason') and record['reason'] != 'PAUSE':
            key = record['checking']['name']
            self.reject_inheritance(key, record)
            del self.state['inheritance'][key]
        record['reason'] = record.get('reason') or 'interrupted'
        atomic_write(evidence / 'verification.json', json_bytes(record))
        if record['kind'] == 'checkpoint':
            self.record_checkpoint(record)
        self.save()
        return record['kind']

    def checkpoint(self):
        commands = [('checkpoint', key, self.ledger['commands'][key]) for key in self.ledger['checkpoints']['commands']]
        commands.extend(('accept', key, task['accept']) for key, task in self.tasks.items()
                        if self.progress[key]['status'] == 'done')
        record = self.verify_commands('checkpoint', commands)
        self.record_checkpoint(record)
        self.save()
        return not record['reason']

    def record_checkpoint(self, record):
        self.state['checkpoint'] = {'head': record['base'], 'evidence': record['evidence'], 'reason': record['reason']}
        if record['reason']:
            self.state['checkpoint']['failed'] = record.get('checking')
        else:
            self.state['new_done'] = 0

    def inherit(self):
        candidates = self.state['inheritance']
        order = TopologicalSorter({key: task['deps'] for key, task in self.tasks.items()}).static_order()
        for key in order:
            if self.pause.exists():
                return
            if key not in candidates:
                continue
            task, proof = self.tasks[key], candidates[key]
            if all(self.progress[dep]['status'] == 'done' for dep in task['deps']):
                record = self.verify_commands('inherited', [('accept', key, task['accept'])])
                if record['reason'] == 'PAUSE':
                    self.save()
                    return
                if record['reason']:
                    self.reject_inheritance(key, record)
                else:
                    self.progress[key].update(status='done', reason='inherited', **proof)
                    self.state['pending_log'] = dict(record, run_id=self.directory.name, task=key,
                                                     final_status='done', end=now(), **proof)
            del candidates[key]
            self.save()
            flush_log(self.directory, self.state)
            if self.progress[key]['status'] == 'blocked':
                return

    def reject_inheritance(self, key, record):
        p = self.progress[key]
        p.update(reason='inherited accept', previous='Evidence: ' + str(self.directory / record['evidence']))
        if record.get('gate'):
            p.update(status='blocked', reason='blocked', gate=record['gate'])

    def commit(self, record):
        git('add', '-A', cwd=self.phase)
        findings = staged_findings(self.phase)
        if findings:
            atomic_write(self.directory / record['evidence'] / 'secret-scan.json', json_bytes(findings))
            record['gate'] = 'external_decision'
            return 'blocked'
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
        p.pop('wait_context', None)
        self.record_lessons(task, record, result, reason)
        if reason:
            record['rollback_reason'] = reason
            self.save()
            rollback(self.phase, record['base'], evidence, record.get('ignored_before'),
                     save_contents=not (evidence / 'secret-scan.json').exists())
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
                gate = record.get('gate') or result['gate']
                p['gate'] = gate
                previous.insert(1, gate)
                p['blocks'].append(gate)
                if record.get('gate') or status == 'failed' or p['blocks'].count(gate) >= 2 or len(p['blocks']) >= 3:
                    status = 'blocked'
            elif reason == 'host unavailable':
                # The whole task attempt, including any pre-wait edits, was rolled back.
                p['attempts'] -= 1
                if record['kind'] == 'resume-after-wait':
                    p['resumes'] -= 1
                status = 'todo'
            else:
                p['failures'] += 1
                self.state['consecutive_failures'] += 1
                output = record['commands'][-1]['output'] if record['commands'] else ''
                mark = fingerprint(reason, output) if output.strip() else None
                if mark and mark == p.get('fingerprint'):
                    # No new evidence: escalate the next attempt instead of repeating the same tier.
                    p['repeated'] = record['repeated'] = True
                    previous.insert(1, REPEATED)
                p['fingerprint'] = mark
            p['previous'] = '\n'.join(previous)[:self.budget['slice_chars']]
        else:
            status = 'done'
            self.state['consecutive_failures'] = 0
            p['summary'] = result['summary']
            self.state['head'] = git('rev-parse', 'HEAD', cwd=self.phase)
            p.update(commit=self.state['head'], attempt_id=record['attempt_id'])
            self.state['new_done'] += 1
        p.update(status=status, reason=reason)
        self.close_attempt(record, status, reason)

    def close_attempt(self, record, status, reason):
        record.update(end=now(), final_status=status, reason=reason)
        self.state['active_seconds'] += record['active_seconds']
        self.state.update(open_attempt=None, pending_log=record)
        self.save()
        flush_log(self.directory, self.state)

    def recover(self):
        record = self.state['open_attempt']
        task = self.tasks[record['task']]
        evidence = self.directory / record['evidence']
        result_path = evidence / 'result.json'
        result = json.loads(result_path.read_bytes()) if result_path.exists() else None
        if (evidence / 'secret-scan.json').is_file():
            record.update(gate='external_decision', rollback_reason='blocked')
        if 'rollback_reason' in record:
            self.finish(task, record, result, record['rollback_reason'])
            if 'host_error' in record:
                raise HostUnavailable(record['host_error'])
            return
        commit = trailer_commit(self.phase, record['base'], record['attempt_id'])
        if not commit:
            reason = self.classify(task, record, result=result)
            if 'host_error' in record:
                self.finish(task, record, result, reason or 'host unavailable')
                raise HostUnavailable(record['host_error'])
            self.finish(task, record, result, 'blocked' if reason == 'blocked' else 'interrupted')
            return
        if commit != git('rev-parse', 'HEAD', cwd=self.phase) or git('rev-parse', commit + '^', cwd=self.phase) != record['base']:
            raise LoopError('phase history diverged after the attempt commit')
        if self.pause.exists():
            return 'PAUSE'
        if not clean(self.phase):
            # The driver may also have died during an earlier confirmation. Test the actual commit.
            interrupted = evidence / ('recovery-' + uuid.uuid4().hex)
            interrupted.mkdir()
            rollback(self.phase, commit, interrupted, record.get('ignored_before'))
        reason = self.classify(task, record, commit, result)
        if not reason:
            reason = self.accept(task, record, commit)
        if reason == 'PAUSE':
            return 'PAUSE'
        if not reason and not clean(self.phase):
            reason = 'recovered acceptance changed the commit'
        self.finish(task, record, result, reason)


def drive(phase, *, resume=False, runner=None, host=None, settings=None):
    phase = Path(phase).resolve()
    if Path(__file__).resolve().is_relative_to(phase):
        raise LoopError('driver is inside the phase worktree')
    use_cli = runner is None
    if use_cli:
        runner = CodexSandboxRunner(phase)
    records = PhaseRecords(phase)
    with locked(records.control / 'lock'):
        paths = None
        if use_cli:
            if resume:
                runner.ledger_path = records.current() / 'tasks.json'
            else:
                paths = inputs(phase)
                runner.ledger_path = paths['tasks.json']
        if not runner.self_test():
            raise LoopError('isolation unavailable: ' + (getattr(runner, 'error', '') or 'self-test failed'))
        directory = records.current() if resume else initialize(records, paths)
        with locked(directory / 'lock'):
            driver = Driver(records, directory, host, runner, settings)
            try:
                if getattr(runner, 'protection', None):
                    driver.state['in_worktree_protection'] = runner.protection
                    driver.save()
                if hasattr(driver.host, 'prepare'):
                    driver.host.prepare()
                return driver.execute()
            except HostUnavailable as error:
                driver.stop('paused', str(error))
                raise


def steer(phase, task_id, note, by):
    """Record a user hint for the next attempts of one task. The run must be stopped."""
    note = note.strip()
    if not note or len(note) > STEER_CHARS:
        raise LoopError(f'steering note must be 1..{STEER_CHARS} characters')
    directory = PhaseRecords(phase).current()
    with ExitStack() as stack:
        try:
            stack.enter_context(locked(directory / 'lock'))
        except LoopError as error:
            raise LoopError('the run is active; pause it and wait for it to stop before steering') from error
        state = json.loads((directory / 'state.json').read_bytes())
        progress = state['tasks'].get(task_id)
        if progress is None:
            raise LoopError(f'unknown task {task_id!r}')
        if progress['status'] == 'done':
            raise LoopError(f'task {task_id!r} is already done')
        state.setdefault('steering', []).append({'task': task_id, 'note': note, 'by': by, 'at': now()})
        progress.setdefault('steer', []).append(note)
        atomic_write(directory / 'state.json', json_bytes(state))
    return f'steering recorded for {task_id}'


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
    report = {'run_id': directory.name, 'status': state['status'], 'reason': state['reason'],
              'pause_requested': flag.exists(), 'tasks': {k: v['status'] for k, v in state['tasks'].items()}}
    if state['reason'] == 'checkpoint':
        report['checkpoint'] = state['checkpoint']
    for key in ('steering', 'final_review'):
        if state.get(key):
            report[key] = state[key]
    return json.dumps(report, ensure_ascii=False)


def accept_excerpt(entry):
    item = next((c for c in reversed(entry.get('commands', [])) if c['kind'] == 'accept'), None)
    return item and {'command': item['command'], 'exit_code': item['exit_code'], 'output': item['output'][-REPORT_CHARS:]}


def report(phase):
    """Outcomes and evidence of the current run, read from its records; never a diff."""
    directory = PhaseRecords(phase).current()
    state = json.loads((directory / 'state.json').read_bytes())
    data = (directory / 'log.jsonl').read_bytes()[:state.get('log_offset', 0)]
    log = [json.loads(line) for line in data.decode('utf-8').splitlines() if line.strip()]
    attempts = [entry for entry in log if entry.get('kind') in ('work', 'retry', 'resume-after-wait')]
    progress = state['tasks']
    counts = {}
    for p in progress.values():
        counts[p['status']] = counts.get(p['status'], 0) + 1
    done, blocks, failures = {}, {}, {}
    for key, p in progress.items():
        entries = [entry for entry in log if entry.get('task') == key]
        last = entries[-1] if entries else {}
        if p['status'] == 'done':
            proof = next((e for e in reversed(entries) if e.get('final_status') == 'done'), {})
            done[key] = {'summary': p['summary'], 'reason': p['reason'], 'commit': p.get('commit'),
                         'files_changed': proof.get('files_changed', []), 'accept': accept_excerpt(proof)}
        elif p['status'] == 'blocked':
            result_path = directory / last['evidence'] / 'result.json' if last.get('evidence') else None
            result = json.loads(result_path.read_bytes()) if result_path and result_path.exists() else None
            result = result if isinstance(result, dict) else {}
            blocks[key] = {'gate': p.get('gate'), 'evidence': result.get('evidence'), 'question': result.get('question'),
                           'evidence_dir': str(directory / last['evidence']) if last.get('evidence') else None}
        elif p['status'] in ('failed', 'stranded') or p['reason']:
            failures[key] = {'status': p['status'], 'reason': p['reason'], 'attempts': p['attempts'],
                             'failures': p['failures'], 'previous': p['previous'][-REPORT_CHARS:]}
    hours = state['active_seconds'] / 3600
    false_done = [e['attempt_id'] for e in attempts if e.get('claimed_status') == 'done' and e.get('reason') == 'accept']
    idle = [e['attempt_id'] for e in attempts
            if e.get('final_status') != 'done' and not e.get('files_changed') and e.get('tool_budget')
            and isinstance(e.get('tool_calls'), int) and e['tool_calls'] < 0.2 * e['tool_budget']]
    rate = (lambda n: round(n / hours, 2)) if hours else (lambda n: None)
    summary = {'run_id': directory.name, 'status': state['status'], 'reason': state['reason'], 'counts': counts,
               'time': {'active_seconds': round(state['active_seconds']), 'wait_seconds': round(state['wait_seconds']),
                        'launches': state['launches']},
               'done': done, 'blocked': blocks, 'failed_or_stranded': failures,
               'checkpoint': state.get('checkpoint'), 'final_review': state.get('final_review'),
               'signals': {'false_done': false_done, 'idle_stops': idle,
                           'repeated': [e['attempt_id'] for e in attempts if e.get('repeated')],
                           'blocked_per_active_hour': rate(sum(e.get('reason') == 'blocked' for e in attempts)),
                           'done_per_active_hour': rate(sum(e.get('final_status') == 'done' for e in attempts))},
               'evidence': str(directory / 'evidence')}
    if state.get('steering'):
        summary['steering'] = state['steering']
    return json.dumps(summary, ensure_ascii=False, indent=1)


def default_phase():
    phases = [path for path, branch in worktrees(Path.cwd()) if BRANCH.fullmatch(branch)]
    if len(phases) != 1:
        raise LoopError('specify --phase <worktree>')
    return phases[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('plan', 'adopt', 'approve', 'run', 'resume', 'status', 'report', 'pause', 'unpause', 'steer'):
        sub = commands.add_parser(name)
        sub.add_argument('--phase', type=Path, required=name in ('run', 'resume', 'plan', 'adopt'))
        if name in ('run', 'resume', 'plan'):
            sub.add_argument('--settings', type=Path, help='Claude loop settings file')
        if name == 'adopt':
            sub.add_argument('plan_id')
            sub.add_argument('--round', dest='round_number', type=int)
        if name in ('approve', 'steer'):
            sub.add_argument('--by', required=True)
        if name == 'steer':
            sub.add_argument('task')
            sub.add_argument('note')
    args = parser.parse_args(argv)
    try:
        phase = args.phase or default_phase()
        if args.command == 'plan':
            candidate, issues = plan(phase, settings=args.settings)
            print(candidate)
            for issue in issues:
                print(issue)
            return int(bool(issues))
        elif args.command == 'adopt':
            print(adopt(phase, args.plan_id, args.round_number))
        elif args.command == 'approve':
            print(approve(phase, args.by))
        elif args.command == 'steer':
            print(steer(phase, args.task, args.note, args.by))
        elif args.command == 'report':
            print(report(phase))
        elif args.command in ('run', 'resume'):
            print(drive(phase, resume=args.command == 'resume', settings=args.settings)['status'])
        else:
            print(control(args.command, phase))
    except (LoopError, PhaseError, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f'[loop] {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
