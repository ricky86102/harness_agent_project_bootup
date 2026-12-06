"""Loop protocol, process supervision and recovery on real linked phase worktrees."""
import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import zipfile

import loop
from loop_process import FakeHost, Stopped, TestRunner, supervised
from loop_records import (PhaseRecords, approve, classify_changes, definition_hash, digest, flush_log, locked,
                          matches, validate_snapshot)
from test_check_loop_plan import APPROVAL, LEDGER, PLAN, PLAN_TEXT, ledger, task


def command(*args):
    return subprocess.list2cmdline(args) if os.name == 'nt' else shlex.join(args)


def work(name='one', deps=(), **overrides):
    return dict(task(name, deps), **({'files': ['src/**'], 'accept': 'git diff --check'} | overrides))


def result(name='one', status='done', **fields):
    return {'task': name, 'status': status, 'summary': name + ' summary',
            'gate': None, 'evidence': '', 'question': '', 'wait': None, 'hypothesis': '', 'ruled_out': []} | fields


def step(name='one', edits=None):
    return {'result': result(name), 'edits': edits or {}}


def waiting(edits=None):
    return {'result': result(status='partial', wait='job'), 'edits': edits or {}}


def block(gate):
    return {'result': result(status='blocked', gate=gate, evidence='claim evidence', question='Approve it?'),
            'edits': {'src/retry': 'discard me'}}


class UnavailableHost:
    def launch(self, role, model, effort, prompt, cwd, timeout):
        raise loop.HostUnavailable(f'host unavailable: {model}')


def start_descendant(root):
    script = """from pathlib import Path
from time import monotonic, sleep
Path('ready').touch()
deadline = monotonic() + 10
while not Path('release').exists() and monotonic() < deadline:
    sleep(.01)
Path('escaped').touch()
"""
    subprocess.run([sys.executable, '-c', script], cwd=root, check=True)


class LoopUnitTest(unittest.TestCase):
    def test_gate_precedence_in_all_layers_and_denials(self):
        for gate in loop.schema.GATES:
            with self.subTest(gate=gate), patch('loop_records.change_sets', return_value={'staged': ['outside', 'tools/t']}), \
                    patch('loop_records.git_paths', return_value=['tools/t']):
                policy = dict(protected=['tools/**'], gates={gate: ['tools/*']}, ignored_before=None, denials=[])
                self.assertEqual(classify_changes(None, 'base', [], **policy),
                                 (['outside', 'tools/t'], gate, ['tools/t']))
        with patch('loop_records.change_sets', return_value={'untracked': ['tests/new.py']}), \
                patch('loop_records.git_paths', return_value=['tests/old.py']):
            policy = dict(protected=[], gates={'weaken_acceptance': ['tests/*.py']}, ignored_before=None, denials=[])
            self.assertEqual(classify_changes(None, 'base', ['tests/*'], **policy)[1:], ('', []))
            policy['denials'] = [{'tool': 'Write', 'target': 'tests/old.py', 'reason': 'protected'}]
            self.assertEqual(classify_changes(None, 'base', ['tests/*'], **policy)[1:], ('weaken_acceptance', ['tests/old.py']))
            policy['denials'][0]['target'] = 'tests/other'
            self.assertEqual(classify_changes(None, 'base', ['tests/*'], **policy)[1:], ('scope', ['tests/other']))

    def test_denial_sources_include_guard_file_and_envelope(self):
        first = {'tool': 'Edit', 'target': 'tools/a', 'reason': 'protected'}
        second = {'tool': 'Write', 'target': 'docs/b', 'reason': 'outside scope'}
        with zipfile.ZipFile(io.BytesIO(), 'w') as archive:
            evidence = zipfile.Path(archive, 'evidence/attempt/')
            archive.writestr('evidence/attempt/denials.jsonl', json.dumps(second) + '\n')
            self.assertEqual(list(loop.denial_records(evidence, result(denials=[first]))), [first, second])
            self.assertEqual(list(loop.denial_records(evidence, None)), [second])

    def test_new_ignored_files_and_protected_files_override_task_scope(self):
        with patch('loop_records.change_sets', return_value={'unstaged': ['tools/a']}), \
                patch('loop_records.ignored_paths', return_value=['cache/old', 'cache/new']):
            self.assertEqual(classify_changes(None, 'base', ['tools/**'], gates={}, protected=['tools/**'],
                                              ignored_before=['cache/old'], denials=[]),
                             (['cache/new', 'tools/a'], 'scope', ['cache/new', 'tools/a']))

    def test_definition_hash_covers_only_approved_inheritance_fields(self):
        original = work()
        for field, value in [('files', ['lib/**']), ('spec', 'new'), ('deps', ['new']), ('tier', 'implementer-core'),
                             ('accept', 'new')]:
            self.assertNotEqual(definition_hash(original), definition_hash(original | {field: value}))
        self.assertEqual(definition_hash(original), definition_hash(work(title='renamed', max_attempts=1)))

    def test_wait_pause_and_command_completion_keep_original_attempt(self):
        driver = object.__new__(loop.Driver)
        driver.progress = {'one': {'status': 'waiting', 'attempts': 1}}
        driver.ledger = {'commands': {'job': 'registered command'}}
        driver.directory = Path('records')
        driver.save, driver.close_attempt = Mock(), Mock()
        driver.classify = Mock(return_value='')
        record = {'wait_key': 'job', 'base': 'original SHA', 'ignored_before': ['cache/old'], 'evidence': 'evidence/id',
                  'commands': []}

        def run_registered(command_text, current, kind):
            self.assertEqual((command_text, current, kind), ('registered command', record, 'wait'))
            if not current['commands']:
                current['commands'].append({'exit_code': None, 'output_path': 'interrupted.txt'})
                return 'PAUSE'
            current['commands'].append({'exit_code': 0, 'output_path': 'completed.txt'})
            return ''

        driver.command = run_registered
        with patch.object(Path, 'read_bytes', return_value=json.dumps(waiting()['result']).encode()):
            self.assertEqual(driver.run_wait(work(), record), 'PAUSE')
            driver.close_attempt.assert_not_called()
            driver.run_wait(work(), record)
        driver.close_attempt.assert_called_once_with(record, 'waiting', 'wait')
        self.assertEqual(driver.progress['one']['attempts'], 1)
        self.assertEqual(driver.progress['one']['wait_context'],
                         {'base': 'original SHA', 'ignored_before': ['cache/old'], 'evidence': 'evidence/id',
                          'output': 'completed.txt'})
        self.assertEqual(driver.classify.call_count, 4)

    def test_periodic_then_final_checkpoint_uses_registered_commands_and_done_tasks(self):
        driver = object.__new__(loop.Driver)
        driver.ledger = ledger()
        driver.tasks = {t['id']: t for t in driver.ledger['tasks']}
        driver.progress = {'two': {'status': 'todo'}, 'one': {'status': 'done'}}
        driver.state = {'new_done': 1}
        driver.verify_commands = Mock(return_value={'reason': '', 'base': 'commit', 'evidence': 'evidence/checkpoint'})
        driver.save = Mock()
        for keys in [('one',), ('two', 'one')]:
            self.assertTrue(driver.checkpoint())
            commands = [('checkpoint', 'all', driver.ledger['commands']['all'])]
            commands += [('accept', key, driver.tasks[key]['accept']) for key in keys]
            driver.verify_commands.assert_called_with('checkpoint', commands)
            self.assertEqual(driver.state['new_done'], 0)
            driver.progress['two']['status'] = 'done'

    def test_failed_inheritance_verification_skips_transitive_dependents(self):
        driver = object.__new__(loop.Driver)
        driver.tasks = {t['id']: t for t in [work('three', ['two']), work('two', ['one']), work('one'), work('other')]}
        driver.progress = {key: {'status': 'todo'} for key in driver.tasks}
        driver.state = {'inheritance': {key: {'attempt_id': key, 'commit': 'sha', 'summary': key}
                                        for key in driver.tasks}}
        driver.directory = Path('records')
        driver.pause = Mock()
        driver.pause.exists.return_value = False
        driver.save = Mock()
        driver.verify_commands = Mock(side_effect=[{'reason': 'scope', 'evidence': 'evidence/first'},
                                                    {'reason': '', 'evidence': 'evidence/other'}])
        with patch('loop.flush_log'):
            driver.inherit()
        self.assertEqual([call.args[1][0][1] for call in driver.verify_commands.call_args_list], ['one', 'other'])
        self.assertEqual([p['status'] for p in driver.progress.values()], ['todo', 'todo', 'todo', 'done'])
        self.assertEqual(driver.state['inheritance'], {})

    def test_snapshot_hashes_exact_bytes_and_extracts_only_current_state(self):
        plan = PLAN_TEXT.replace('\n', '\r\n').encode('utf-8-sig')
        tasks = json.dumps(ledger()).encode()
        approval = {'plan_sha256': digest(plan), 'ledger_sha256': digest(tasks), 'approved_by': 'reviewer',
                    'approved_at': '2026-11-22T10:05:00+08:00'}
        blobs = {'plan.md': plan, 'tasks.json': tasks, 'approval.json': json.dumps(approval).encode()}
        data, current = validate_snapshot(blobs)
        self.assertEqual(data, ledger())
        self.assertIn('Next Step: build', current)
        self.assertNotIn('## Records', current)
        with self.assertRaisesRegex(loop.LoopError, 'hash mismatch'):
            validate_snapshot(blobs | {'plan.md': plan.replace(b'\r\n', b'\n')})
        with self.assertRaisesRegex(loop.LoopError, 'hash mismatch'):
            validate_snapshot(blobs | {'tasks.json': tasks + b' '})

    def test_slice_exact_boundary_and_evidence_truncated_first(self):
        item = work()
        minimum = loop.build_slice(item, '狀態', [], '', 10000)
        self.assertEqual(loop.build_slice(item, '狀態', ['deps'], 'evidence', len(minimum)), minimum)
        self.assertIsNone(loop.build_slice(item, '狀態', [], '', len(minimum) - 1))
        full = loop.build_slice(item, '狀態', ['dep result'], 'x' * 10, 10000)
        self.assertEqual(loop.build_slice(item, '狀態', ['dep result'], 'x' * 10, len(full) - 2), full[:-2])

    def test_slice_orders_lessons_and_truncates_related_worklog_first(self):
        item = work()
        full = loop.build_slice(item, '狀態', ['dep'], 'last attempt', 10000, ruled_out=['old', 'new'],
                                related=['two (accept): shared file'])
        self.assertLess(full.index('dep'), full.index('new'))
        self.assertLess(full.index('new'), full.index('old'))
        self.assertLess(full.index('old'), full.index('last attempt'))
        self.assertTrue(full.endswith('two (accept): shared file'))
        self.assertEqual(loop.build_slice(item, '狀態', ['dep'], 'last attempt', len(full) - 5, ruled_out=['old', 'new'],
                                          related=['two (accept): shared file']), full[:-5])
        self.assertEqual(len(loop.clip('x' * 500)), loop.LESSON_CHARS)

    def test_fingerprint_masks_noise_but_keeps_progress(self):
        same = loop.fingerprint('accept', 'FAIL packet 384 at 0x7ffd1234abcd in 3.2s')
        self.assertEqual(same, loop.fingerprint('accept', 'FAIL  packet 384 at 0x7ffd9999ffff in 12.75s'))
        self.assertNotEqual(same, loop.fingerprint('accept', 'FAIL packet 400 at 0x7ffd1234abcd in 3.2s'))
        self.assertNotEqual(same, loop.fingerprint('scope', 'FAIL packet 384 at 0x7ffd1234abcd in 3.2s'))
        steered = loop.build_slice(work(), '狀態', ['dep result'], '', 10000, steering=['first hint', 'second hint'])
        self.assertLess(steered.index('second hint'), steered.index('first hint'))
        self.assertLess(steered.index('first hint'), steered.index('dep result'))

    def test_result_protocol(self):
        commands = {'wait': 'script'}
        for value in [result(), block('budget')['result'], result(status='partial'), result(status='partial', wait='wait')]:
            self.assertTrue(loop.valid_result(value, 'one', commands))
        for value in [None, 'done', {}, result('other'), result(status='unknown'), result(summary='x' * 301),
                      result(status='blocked'), result(status='blocked', gate='other', evidence='e', question='q'),
                      result(wait='wait'), result(status='partial', wait=[]), result(status='partial', wait='unknown'),
                      result(hypothesis='x' * 301), result(ruled_out='x'), result(ruled_out=['x'] * 6),
                      result(ruled_out=['x' * 201]), result(ruled_out=[1])]:
            with self.subTest(value=value):
                self.assertFalse(loop.valid_result(value, 'one', commands))
        for key in result():
            value = result()
            del value[key]
            self.assertFalse(loop.valid_result(value, 'one', {}))

    def test_globs_and_transitive_stranding(self):
        for name, pattern in [('src/a/b', 'src/**'), ('src/file.py', 'src/**/*.py'),
                              ('src/tests/test_[ui].py', '**/test_[[]ui].py')]:
            self.assertTrue(matches(name, pattern))
        self.assertFalse(matches('src/nested/file.py', 'src/*.py'))
        self.assertFalse(matches('src2/file.py', 'src/**'))
        items = [work('three', ['two']), work('two', ['one']), work('one')]
        for status in ('failed', 'blocked'):
            progress = {t['id']: {'status': 'todo'} for t in items}
            progress['one']['status'] = status
            loop.strand_dependents(items, progress)
            self.assertEqual([p['status'] for p in progress.values()], ['stranded', 'stranded', status])

    def test_cli_isolation_and_driver_location(self):
        phase = Path(__file__).with_name('example-phase')
        with patch.object(loop, 'PhaseRecords'), patch.object(loop, 'locked'), patch.object(loop, 'inputs'), \
                patch.object(loop, 'CodexSandboxRunner') as factory, patch.object(loop, 'Driver') as driver:
            factory.return_value.self_test.return_value = False
            factory.return_value.error = 'network reachable'
            for name in ('run', 'resume'):
                with self.subTest(name=name), contextlib.redirect_stderr(io.StringIO()) as stderr:
                    self.assertEqual(loop.main([name, '--phase', str(phase)]), 1)
                    self.assertIn('isolation unavailable: network reachable', stderr.getvalue())
            self.assertEqual(factory.return_value.self_test.call_count, 2)
            driver.assert_not_called()
        with self.assertRaisesRegex(loop.LoopError, 'inside the phase worktree'):
            loop.drive(Path(loop.__file__).resolve().parents[1])

    def test_log_replays_torn_and_duplicate_appends(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / 'log.jsonl'
            for tail in (b'{"at', b'{"attempt_id": "b"}\n'):
                log.write_bytes(b'{}\n' + tail)
                state = {'pending_log': {'attempt_id': 'b'}, 'log_offset': 3}
                flush_log(root, state)
                flush_log(root, state)
                self.assertEqual([json.loads(s) for s in log.read_bytes().splitlines()], [{}, {'attempt_id': 'b'}])
                self.assertEqual(json.loads((root / 'state.json').read_bytes()), {'log_offset': log.stat().st_size})

    def test_deadline_kills_running_descendant(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(Stopped, '^timeout$'):
                supervised(start_descendant, (root,), root / 'PAUSE', 2.5)
            self.assertTrue((root / 'ready').exists(), 'grandchild must have started before the deadline')
            (root / 'release').touch()
            time.sleep(.3)
            self.assertFalse((root / 'escaped').exists())

    def test_monitored_adapters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host = FakeHost([step(edits={'src/file': 'content'})])
            value = supervised(host.launch, ('role', 'fake', 'fake', 'prompt', root, 5), root / 'PAUSE', 5)
            self.assertEqual((value, host.calls.value), (result(), 1))
            code, output = supervised(TestRunner().run, (command(sys.executable, '-c', "print('accepted')"), root, 5),
                                      root / 'PAUSE', 5)
            self.assertEqual((code, output.strip()), (0, 'accepted'))
            self.assertEqual((root / 'src/file').read_text(), 'content')


class Crash(Exception):
    pass


@unittest.skipUnless(shutil.which('git'), 'git not installed')
class LoopRepoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.repo, self.phase, self.hooks = root / 'main', root / 'phase', root / 'hooks'
        self.repo.mkdir()
        self.hooks.mkdir()
        self.git('init', '-q', '-b', 'main', cwd=self.repo)
        for key, value in [('user.name', 'test'), ('user.email', 'test@example.com'), ('core.autocrlf', 'false'),
                           ('core.hooksPath', str(self.hooks)), ('commit.gpgSign', 'false')]:
            self.git('config', key, value, cwd=self.repo)
        (self.repo / PLAN).parent.mkdir(parents=True)
        (self.repo / PLAN).write_text(PLAN_TEXT, encoding='utf-8')
        self.git('add', '.', cwd=self.repo)
        self.git('commit', '-qm', 'baseline', cwd=self.repo)
        self.git('worktree', 'add', '-qb', 'phase/2-test', str(self.phase), cwd=self.repo)
        self.records = PhaseRecords(self.phase)

    def git(self, *args, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd or self.phase, check=True, capture_output=True,
                              text=True, encoding='utf-8').stdout.strip()

    def register(self, tasks=None, *, commands=None, gates=None, cadence=5, checkpoint_commands=None, **budget):
        data = ledger()
        data['tasks'] = [work()] if tasks is None else tasks
        data['budget'].update(budget)
        data['commands'] = {'all': 'git diff --check'} | (commands or {})
        data['checkpoints']['every_done'] = cadence
        if checkpoint_commands is not None:
            data['checkpoints']['commands'] = checkpoint_commands
        if gates is not None:
            data['gates'] = gates
        path = self.phase / LEDGER
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding='utf-8')
        self.git('add', LEDGER)
        self.git('commit', '--allow-empty', '-qm', 'reviewed ledger')
        approve(self.phase, 'reviewer')
        self.assertEqual(self.git('log', '-1', '--format=%s'), 'loop: approve ledger')
        return self.git('rev-parse', 'HEAD')

    def drive(self, steps=(), resume=False):
        self.host = FakeHost(steps)
        return loop.drive(self.phase, resume=resume, host=self.host, runner=TestRunner())

    def log(self):
        return [json.loads(line) for line in (self.records.current() / 'log.jsonl').read_bytes().splitlines()]

    def evidence(self, record):
        return self.records.current() / record['evidence']

    def test_admission_hashes_empty_invalid_and_dirty_baseline(self):
        self.register([])
        with self.assertRaisesRegex(loop.LoopError, 'empty ledger'):
            self.drive()
        self.register()
        for name in [LEDGER, PLAN]:
            path = self.phase / name
            original = path.read_bytes()
            path.write_bytes(original + b'\n')
            with self.assertRaisesRegex(loop.LoopError, 'hash mismatch'):
                self.drive()
            path.write_bytes(original)
        (self.phase / 'local').touch()
        with self.assertRaisesRegex(loop.LoopError, 'must be clean'):
            self.drive()
        (self.phase / LEDGER).write_text('{}', encoding='utf-8')
        with self.assertRaisesRegex(loop.LoopError, 'version'):
            self.drive()

    def test_adopt_commits_only_the_reviewed_revision_in_linked_phase(self):
        import loop_planning

        path = self.phase / LEDGER
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(ledger(), tasks=[])), encoding='utf-8')
        self.git('add', LEDGER)
        self.git('commit', '-qm', 'scaffold')
        (self.phase / 'other').touch()
        self.git('add', 'other')
        host = Mock()
        host.launch.side_effect = [{'candidate': json.dumps(ledger()), 'rationale': 'internal'},
                                   {'verdict': 'pass', 'issues': []}]
        with patch.object(loop_planning, 'supervised', side_effect=lambda method, args, *_: method(*args)):
            candidate, issues = loop.plan(self.phase, host=host)
        self.assertFalse(issues)
        self.assertTrue(candidate.is_relative_to(self.records.root / 'plans'))
        loop.adopt(self.phase, candidate.parents[1].name)
        self.assertEqual(self.git('log', '-1', '--format=%s'), 'loop: adopt ledger')
        self.assertEqual(self.git('diff', 'HEAD^', 'HEAD', '--name-only'), LEDGER)
        self.assertEqual(self.git('diff', '--cached', '--name-only'), 'other')
        self.assertEqual(path.read_bytes(), candidate.read_bytes())
        self.assertFalse((self.phase / APPROVAL).exists())

    def test_new_approval_new_identity_and_exclusive_lock(self):
        self.register()
        first = self.drive([step()])
        with self.assertRaisesRegex(loop.LoopError, 'already has a run'):
            self.drive()
        with locked(self.records.current() / 'lock'), self.assertRaisesRegex(loop.LoopError, 'lock holder'):
            self.drive(resume=True)
        approve(self.phase, 'second review')
        with self.assertRaisesRegex(loop.LoopError, 'different approval'):
            self.drive(resume=True)
        directory = loop.initialize(self.records)
        state = json.loads((directory / 'state.json').read_bytes())
        self.assertNotEqual(directory.name, first['run_id'])
        self.assertEqual((state['tasks']['one']['status'], state['launches']), ('todo', 0))
        for src, dst in [(PLAN, 'plan.md'), (LEDGER, 'tasks.json'), (APPROVAL, 'approval.json')]:
            self.assertEqual((self.phase / src).read_bytes(), (directory / dst).read_bytes())

    def test_scheduling_commits_trailers_empty_commit_and_status(self):
        base = self.register([work('two', ['one']), work('one'), work('three')])
        state = self.drive([step(edits={'src/task': 'done'}), step('two'), step('three')])
        self.assertEqual(state['status'], 'awaiting acceptance')
        logs = self.log()
        self.assertTrue(all((r['model'], r['effort'], r['tool_budget']) == ('sonnet', 'medium', 25) for r in logs))
        self.assertEqual([r['task'] for r in logs], ['one', 'two', 'three'])
        commits = self.git('rev-list', '--reverse', base + '..HEAD').splitlines()
        self.assertEqual(len(commits), 3)
        for sha, row in zip(commits, logs):
            self.assertIn('Attempt-Id: ' + row['attempt_id'], self.git('log', '-1', '--format=%B', sha))
            self.assertEqual(row['commands'][0]['exit_code'], 0)
        self.assertEqual(self.git('diff', '--name-only', commits[0], commits[2]), '')
        self.assertIn('one summary', (self.evidence(logs[1]) / 'prompt.txt').read_text(encoding='utf-8'))
        self.assertEqual(json.loads(loop.control('status', self.phase))['status'], 'awaiting acceptance')

    def test_host_refusal_stops_without_retry_and_resume_uses_snapshot_host(self):
        self.register()
        with patch.object(loop, 'HostAdapter', return_value=UnavailableHost()) as factory:
            with self.assertRaisesRegex(loop.HostUnavailable, 'host unavailable: sonnet'):
                loop.drive(self.phase, runner=TestRunner(), settings='sandbox.json')
            factory.assert_called_once_with('claude', 'sandbox.json')
        log, = self.log()
        self.assertEqual((log['reason'], log['final_status']), ('host unavailable', 'todo'))
        state = json.loads((self.records.current() / 'state.json').read_bytes())
        self.assertEqual((state['status'], state['consecutive_failures'], state['tasks']['one']['attempts']),
                         ('paused', 0, 0))
        with patch.object(loop, 'HostAdapter', return_value=FakeHost([step()])) as factory:
            self.assertEqual(loop.drive(self.phase, runner=TestRunner(), resume=True)['status'], 'awaiting acceptance')
            factory.assert_called_once_with('claude', None)

    def test_failed_accept_rolls_back_and_strands_deps(self):
        base = self.register([work('two', ['one']), work(max_attempts=1, accept='git cat-file -e HEAD:missing')])
        state = self.drive([step(edits={'src/file': 'evidence'})])
        self.assertEqual([state['tasks'][k]['status'] for k in ('one', 'two')], ['failed', 'stranded'])
        self.assertEqual((state['status'], state['tasks']['one']['reason']), ('incomplete', 'accept'))
        self.assertEqual(self.git('rev-parse', 'HEAD'), base)
        self.assertEqual(self.git('status', '--porcelain'), '')
        with zipfile.ZipFile(self.evidence(self.log()[0]) / 'untracked.zip') as archive:
            self.assertEqual(archive.read('src/file'), b'evidence')

    def test_dead_ends_accumulate_across_attempts_tasks_and_runs(self):
        failing = 'git cat-file -e HEAD:missing'
        self.register([work(accept=failing), work('two', files=['src/**'], max_attempts=1)])
        tried = [{'result': result(hypothesis=f'guess {n}', ruled_out=[f'approach {n} fails']),
                  'edits': {'src/shared': str(n)}} for n in (1, 2, 3)]
        state = self.drive(tried + [step('two')])
        third = (self.evidence(self.log()[2]) / 'prompt.txt').read_text(encoding='utf-8')
        for lesson in ('attempt 1 failed (accept): guess 1', 'approach 1 fails', 'approach 2 fails'):
            self.assertIn(lesson, third)
        self.assertNotIn('approach 3 fails', third)
        self.assertLess(third.index('approach 2 fails'), third.index('approach 1 fails'))
        sibling = (self.evidence(self.log()[3]) / 'prompt.txt').read_text(encoding='utf-8')
        self.assertIn('one (accept): approach 3 fails', sibling)
        self.assertEqual(state['tasks']['one']['ruled_out'][-1], 'approach 3 fails')
        self.assertEqual([entry['task'] for entry in state['worklog']], ['one'] * 3)
        self.assertEqual(state['worklog'][0]['files'], ['src/shared'])

        self.register([work(accept=failing, spec='revised after dead ends'), work('two', files=['src/**'])])
        renewed = json.loads((loop.initialize(self.records) / 'state.json').read_bytes())
        self.assertEqual(renewed['worklog'], state['worklog'])
        self.assertEqual(renewed['tasks']['one']['ruled_out'][0], '[previous run] attempt 1 failed (accept): guess 1')
        self.assertEqual(renewed['tasks']['two']['ruled_out'], [])

    def test_repeated_failure_escalates_early_and_is_flagged(self):
        failing = command(sys.executable, '-c', "import sys; print('FAIL packet 384 in 0.5s'); sys.exit(1)")
        self.register([work(accept=failing, max_attempts=3)], consecutive_failures=9)
        self.drive([step(), step(), step()])
        self.assertEqual([r['role'] for r in self.log()], ['implementer-spec', 'implementer-spec', 'implementer-core'])
        self.assertEqual([r.get('repeated', False) for r in self.log()], [False, True, True])
        third = (self.evidence(self.log()[2]) / 'prompt.txt').read_text(encoding='utf-8')
        self.assertIn(loop.REPEATED, third)

    def test_steering_needs_a_stopped_run_and_reaches_the_next_slice(self):
        self.register([work(max_attempts=2, accept='git cat-file -e HEAD:missing'), work('two')], consecutive_failures=1)
        with self.assertRaises(loop.LoopError):
            loop.steer(self.phase, 'one', 'hint', 'user')  # no run yet
        state = self.drive([step()])
        self.assertEqual((state['status'], state['reason']), ('paused', 'consecutive_failures'))
        for task_id, note, error in [('missing', 'hint', 'unknown task'), ('one', ' ', '1..500'), ('one', 'x' * 501, '1..500')]:
            with self.subTest(task=task_id), self.assertRaisesRegex(loop.LoopError, error):
                loop.steer(self.phase, task_id, note, 'user')
        directory = self.records.current()
        with locked(directory / 'lock'):
            with self.assertRaisesRegex(loop.LoopError, 'pause it'):
                loop.steer(self.phase, 'one', 'check the DMA barrier first', 'user')
        self.assertEqual(loop.steer(self.phase, 'one', 'check the DMA barrier first', 'user'), 'steering recorded for one')
        loop.control('unpause', self.phase)
        state = self.drive([step()], resume=True)
        prompt = (self.evidence(self.log()[1]) / 'prompt.txt').read_text(encoding='utf-8')
        self.assertIn('Steering from the user', prompt)
        self.assertIn('check the DMA barrier first', prompt)
        report = json.loads(loop.control('status', self.phase))
        self.assertEqual([(s['task'], s['by']) for s in report['steering']], [('one', 'user')])

    def test_report_gives_outcomes_evidence_and_signals(self):
        failing = command(sys.executable, '-c', 'import sys; print("still broken"); sys.exit(1)')
        self.register([work('one'), work('two', accept=failing, max_attempts=2)])
        state = self.drive([step(edits={'src/one': 'x'}), {'result': result('two'), 'edits': {'src/two': 'y'}},
                            dict(block('budget'), result=dict(block('budget')['result'], task='two'))])
        self.assertEqual(state['status'], 'paused')
        report = json.loads(loop.report(self.phase))
        self.assertEqual((report['status'], report['counts']), ('paused', {'done': 1, 'blocked': 1}))
        self.assertEqual(report['time']['launches'], 3)
        one = report['done']['one']
        self.assertEqual((one['summary'], one['files_changed'], one['accept']['exit_code']),
                         ('one summary', ['src/one'], 0))
        self.assertEqual(one['commit'], self.git('rev-parse', 'HEAD'))
        blocked = report['blocked']['two']
        self.assertEqual((blocked['gate'], blocked['question'], blocked['evidence']), ('budget', 'Approve it?', 'claim evidence'))
        self.assertTrue(Path(blocked['evidence_dir']).is_dir())
        log = self.log()
        self.assertEqual(report['signals']['false_done'], [log[1]['attempt_id']])
        self.assertEqual(report['signals']['idle_stops'], [])
        self.assertIn('checkpoint', report)
        self.assertNotIn('diff', report)
        with patch.object(sys, 'argv', ['loop.py']), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertFalse(loop.main(['report', '--phase', str(self.phase)]))
        self.assertEqual(json.loads(out.getvalue())['run_id'], report['run_id'])

    def test_final_review_is_optional_reported_and_never_pauses(self):
        self.register()
        self.assertNotIn('final_review', self.drive([step(edits={'src/file': 'x'})]))
        cases = [({'verdict': 'fail', 'issues': [{'task': 'phase', 'problem': 'missing barrier', 'fix': 'add it'}]}, 'fail'),
                 ({'verdict': 'pass', 'issues': []}, 'pass'), ('not JSON', 'unavailable')]
        for reply, verdict in cases:
            with self.subTest(verdict=verdict):
                data = json.loads((self.phase / LEDGER).read_text(encoding='utf-8'))
                data['checkpoints']['final_review'] = True
                data['tasks'] = [work(spec=verdict)]
                (self.phase / LEDGER).write_text(json.dumps(data), encoding='utf-8')
                self.git('add', LEDGER)
                self.git('commit', '-qm', 'enable review')
                approve(self.phase, 'reviewer')
                state = self.drive([step(edits={'src/file': verdict}), {'result': reply}])
                self.assertEqual(state['status'], 'awaiting acceptance')
                self.assertEqual(state['final_review']['verdict'], verdict)
                prompt = json.loads((Path(state['final_review']['evidence']) / 'prompt.txt').read_text(encoding='utf-8'))
                self.assertEqual((prompt['mode'], prompt['changed_files']), ('final_review', ['src/file']))
                self.assertIn('+' + verdict, prompt['diff'])
                self.assertEqual(json.loads(loop.control('status', self.phase))['final_review']['verdict'], verdict)

    def test_secret_in_staged_attempt_blocks_before_commit_and_rolls_back(self):
        base = self.register()
        state = self.drive([step(edits={'src/settings': 'password=' + 'example' * 3})])
        task_state = state['tasks']['one']
        self.assertEqual((state['status'], task_state['status'], task_state['gate']), ('paused', 'blocked', 'external_decision'))
        self.assertEqual(self.git('rev-parse', 'HEAD'), base)
        self.assertEqual(self.git('status', '--porcelain'), '')
        evidence = self.evidence(self.log()[0])
        self.assertEqual(json.loads((evidence / 'secret-scan.json').read_bytes()),
                         [{'line': 1, 'path': 'src/settings', 'pattern': 'password assignment'}])
        self.assertFalse((evidence / 'staged.patch').exists())

    @unittest.skipUnless(shutil.which('codex'), 'Codex CLI missing')
    def test_real_codex_sandbox_in_linked_worktree(self):
        (self.phase / 'AGENTS.md').write_text('protected probe target')
        self.records.root.mkdir(exist_ok=True)
        runner = loop.CodexSandboxRunner(self.phase)
        passed = runner.self_test()
        if not passed and 'CreateRestrictedToken failed: 87' in runner.error:
            self.skipTest('nested Windows sandbox unavailable')
        if os.name == 'nt':
            # Measured on codex-cli 0.171.0: raw TCP egress is not blocked natively, so strict admission refuses.
            # A project under %TEMP% can also be unreadable inside the sandbox; either way admission must refuse.
            self.assertFalse(passed)
            self.assertTrue(runner.error)
            self.assertFalse(list(self.phase.glob('.harness-probe-*')))
            return
        self.assertTrue(passed, runner.error)
        self.assertIn(runner.protection, ('enforced', 'contained'))
        script = self.phase / 'print one argument.py'
        script.write_text('import sys\nprint(sys.argv[1])\nsys.exit(7)')
        code, output = runner.run(command(sys.executable, str(script), 'quoted & argument'), self.phase, 15)
        self.assertEqual(code, 7)
        self.assertIn('quoted & argument', output)
        self.assertEqual((self.phase / 'AGENTS.md').read_text(), 'protected probe target')
        self.assertFalse(list(self.phase.glob('.harness-probe-*')))

    def test_malformed_breaker_escalation_and_unpause(self):
        self.register(consecutive_failures=2)
        state = self.drive([{'result': 'not JSON'}, step('wrong')])
        self.assertEqual((state['status'], state['reason']), ('paused', 'consecutive_failures'))
        self.assertEqual([r['reason'] for r in self.log()], ['malformed', 'malformed'])
        loop.control('unpause', self.phase)
        self.assertEqual(self.drive([step()], resume=True)['status'], 'awaiting acceptance')
        self.assertEqual([r['role'] for r in self.log()], ['implementer-spec', 'implementer-spec', 'implementer-core'])

    def test_partial_and_wait_count_toward_launch_budget(self):
        self.register(max_launches=2)
        state = self.drive([{'result': result(status='partial')}, {'result': result(status='partial', wait='all')}])
        self.assertEqual((state['status'], state['reason']), ('incomplete', 'max_launches'))
        self.assertEqual([r['reason'] for r in self.log()], ['partial', 'wait'])
        self.assertEqual(state['tasks']['one']['status'], 'waiting')
        self.assertEqual([c['kind'] for r in self.log() for c in r['commands']], ['wait'])

    def test_block_retries(self):
        for gates, ending in [(['budget', 'budget'], 'paused'), (['budget', 'external_decision', 'core_invariant'], 'paused'),
                              (['budget'], 'awaiting acceptance')]:
            with self.subTest(gates=gates):
                self.register()
                scripts = [block(gate) for gate in gates]
                if ending == 'awaiting acceptance':
                    scripts.append(step())
                state = self.drive(scripts)
                self.assertEqual(state['status'], ending)
                self.assertEqual(state['tasks']['one']['status'], 'done' if ending == 'awaiting acceptance' else 'blocked')
                self.assertFalse((self.phase / 'src/retry').exists())
                self.assertEqual(len(self.log()), len(scripts))
                prompt = (self.evidence(self.log()[1]) / 'prompt.txt').read_text(encoding='utf-8')
                for claim in ('budget', 'claim evidence', 'Approve it?'):
                    self.assertIn(claim, prompt)

    def test_blocked_at_attempt_limit_and_gate_signal_without_retry(self):
        for limit, target, gate in [(1, None, 'budget'), (3, 'tools/rule', 'core_invariant')]:
            with self.subTest(limit=limit):
                base = self.register([work(max_attempts=limit)], gates={'core_invariant': ['tools/**']})
                claim = block('budget')
                if target:
                    claim['edits'][target] = 'gate evidence'
                state = self.drive([claim])
                p = state['tasks']['one']
                self.assertEqual((state['status'], p['status'], p['gate'], p['attempts']), ('paused', 'blocked', gate, 1))
                self.assertEqual(self.git('rev-parse', 'HEAD'), base)
                self.assertEqual(self.git('status', '--porcelain'), '')
                self.assertEqual(self.log()[0]['commands'], [])

    def test_denied_without_edits(self):
        for target, expected in [('ARCHITECTURE.md', 'blocked'), ('src/in-scope', 'failed')]:
            with self.subTest(target=target):
                self.register([work(max_attempts=1)], gates={'core_invariant': ['ARCHITECTURE.md']})
                denied = {'tool': 'Edit', 'target': target, 'reason': 'guard refused'}
                state = self.drive([{'result': result(denials=[denied])}])
                self.assertEqual(state['tasks']['one']['status'], expected)
                row, = self.log()
                self.assertEqual(row['files_changed'], [])
                classification = json.loads((self.evidence(row) / 'classification.json').read_bytes())
                self.assertEqual(classification['denials'], [denied])
                self.assertEqual(classification['reason'], 'core_invariant' if expected == 'blocked' else 'scope')

    def test_guard_file_during_accept_blocks_and_preserves_evidence(self):
        self.register(gates={'roadmap_direction': ['plans/**']})
        original = loop.Driver.command

        def guard_denial(driver, command_text, record, kind):
            value = original(driver, command_text, record, kind)
            denied = {'tool': 'Write', 'target': 'plans/roadmap.md', 'reason': 'guard refused'}
            path = driver.directory / record['evidence'] / 'denials.jsonl'
            path.write_text(json.dumps(denied) + '\n', encoding='utf-8')
            return value

        with patch.object(loop.Driver, 'command', guard_denial):
            state = self.drive([step()])
        self.assertEqual((state['status'], state['tasks']['one']['gate'], state['launches']), ('paused', 'roadmap_direction', 1))
        self.assertEqual(self.log()[0]['commands'][0]['exit_code'], 0)

    def test_weaken_acceptance_existing_and_new(self):
        policy = {'weaken_acceptance': ['tests/test_*.py']}
        tasks = [work(files=['tests/**'])]
        name = 'tests/test_feature.py'
        for content, expected in [('new', 'done'), ('changed', 'blocked'), (None, 'blocked')]:
            with self.subTest(content=content):
                self.register([t | {'spec': str(content)} for t in tasks], gates=policy)
                state = self.drive([step(edits={name: content})])
                self.assertEqual(state['tasks']['one']['status'], expected)
                self.assertEqual((self.phase / name).read_text(), 'new')
                if expected == 'blocked':
                    self.assertEqual(state['tasks']['one']['gate'], 'weaken_acceptance')

    def test_ignored_sibling_and_protected_path_are_saved_and_removed(self):
        (self.phase / '.gitignore').write_text('cache/\n')
        self.git('add', '.gitignore')
        self.git('commit', '-qm', 'ignore local cache')
        (self.phase / 'cache').mkdir()
        (self.phase / 'cache/old').write_text('keep')
        self.register([work(files=['tools/**'], max_attempts=1)])
        state = self.drive([step(edits={'tools/rule': 'protected', 'cache/new': 'ignored'})])
        self.assertEqual(state['tasks']['one']['reason'], 'scope')
        row, = self.log()
        self.assertEqual(row['files_changed'], ['cache/new', 'tools/rule'])
        with zipfile.ZipFile(self.evidence(row) / 'untracked.zip') as archive:
            self.assertEqual(archive.read('cache/new'), b'ignored')
        self.assertFalse((self.phase / 'cache/new').exists())
        self.assertFalse((self.phase / 'tools/rule').exists())
        self.assertEqual((self.phase / 'cache/old').read_text(), 'keep')

    def test_repeated_wait_reserves_tree_even_when_accept_would_pass(self):
        job = command(sys.executable, '-c', "from pathlib import Path; print(Path('src/work').read_text()); raise SystemExit(7)")
        base = self.register([work(max_attempts=2), work('other')], commands={'job': job})
        state = self.drive([waiting({'src/work': 'original'}), waiting(), step(), step('other')])
        self.assertEqual(state['status'], 'awaiting acceptance')
        self.assertEqual((state['tasks']['one']['attempts'], state['tasks']['one']['resumes']), (1, 2))
        rows = self.log()
        self.assertEqual([r['task'] for r in rows], ['one', 'one', 'one', 'other'])
        self.assertEqual([r['kind'] for r in rows], ['work', 'resume-after-wait', 'resume-after-wait', 'work'])
        self.assertEqual([r['base'] for r in rows[:3]], [base] * 3)
        for first, following in zip(rows[:2], rows[1:3]):
            self.assertEqual(first['final_status'], 'waiting')
            entry, = first['commands']
            self.assertEqual((entry['kind'], entry['command'], entry['exit_code']), ('wait', job, 7))
            self.assertEqual(Path(entry['output_path']).read_text().strip(), 'original')
            self.assertIn(entry['output_path'], (self.evidence(following) / 'prompt.txt').read_text(encoding='utf-8'))
        self.assertGreater(state['wait_seconds'], 0)
        for field in ('active_seconds', 'wait_seconds'):
            self.assertAlmostEqual(state[field], sum(row[field] for row in rows))

    def test_wait_limit_and_wait_scope_roll_back_to_original_base(self):
        for job, steps, reason in [
                ('git diff --check', [waiting({'src/work': 'original'}), waiting()], 'wait limit'),
                (command(sys.executable, '-c', "open('outside', 'w').close()"), [waiting({'src/work': 'original'})], 'scope'),
                ('git diff --check', [waiting({'src/work': 'original'}), step(edits={'outside': 'later'})], 'scope')]:
            with self.subTest(reason=reason, job=job):
                base = self.register([work(max_attempts=1)], commands={'job': job})
                state = self.drive(steps)
                self.assertEqual((state['tasks']['one']['reason'], state['launches']), (reason, len(steps)))
                self.assertEqual(self.git('rev-parse', 'HEAD'), base)
                self.assertEqual(self.git('status', '--porcelain'), '')
                with zipfile.ZipFile(self.evidence(self.log()[-1]) / 'untracked.zip') as archive:
                    self.assertEqual(archive.read('src/work'), b'original')

    def test_pause_during_wait_then_resume(self):
        script = ("from pathlib import Path; import time; p=Path('src/ready'); first=not p.exists(); "
                  "p.touch(); time.sleep(8 if first else 0); print('finished')")
        base = self.register([work(max_attempts=1), work('other')], commands={'job': command(sys.executable, '-c', script)})
        cancel = threading.Event()

        def pause_wait():
            while not cancel.wait(.02):
                if (self.phase / 'src/ready').exists():
                    loop.control('pause', self.phase)
                    return

        thread = threading.Thread(target=pause_wait, daemon=True)
        thread.start()
        try:
            state = self.drive([waiting({'src/work': 'keep'})])
        finally:
            cancel.set()
            thread.join()
        self.assertEqual((state['reason'], state['tasks']['one']['status'], state['tasks']['other']['status']),
                         ('PAUSE', 'waiting', 'todo'))
        self.assertEqual(self.git('rev-parse', 'HEAD'), base)
        self.assertEqual((self.phase / 'src/work').read_text(), 'keep')
        loop.control('unpause', self.phase)
        state = self.drive([step(), step('other')], resume=True)
        self.assertEqual((state['status'], state['launches']), ('awaiting acceptance', 3))
        self.assertEqual([c['exit_code'] for c in self.log()[0]['commands']], [None, 0])
        self.assertEqual(self.log()[1]['kind'], 'resume-after-wait')

    def test_periodic_checkpoint_names_earlier_accept_broken_by_later_task(self):
        check = command(sys.executable, '-c', "from pathlib import Path; assert Path('src/value').read_text() == 'ok'")
        self.register([work(accept=check), work('two'), work('three')], cadence=2)
        state = self.drive([step(edits={'src/value': 'ok'}), step('two', {'src/value': 'changed'})])
        self.assertEqual((state['status'], state['reason'], state['launches']), ('paused', 'checkpoint', 2))
        self.assertEqual(state['checkpoint']['failed'], {'kind': 'accept', 'name': 'one'})
        self.assertEqual(state['tasks']['three']['status'], 'todo')

    def test_final_checkpoint_restores_tracked_edit_and_names_command(self):
        mutate = command(sys.executable, '-c', "open('src/value', 'w').write('checkpoint change')")
        self.register(commands={'mutate': mutate}, checkpoint_commands=['mutate'], cadence=99)
        state = self.drive([step(edits={'src/value': 'tested'})])
        self.assertEqual((state['status'], state['reason']), ('paused', 'checkpoint'))
        self.assertEqual(state['checkpoint']['failed'], {'kind': 'checkpoint', 'name': 'mutate'})
        self.assertEqual(self.git('rev-parse', 'HEAD'), state['checkpoint']['head'])
        self.assertEqual((self.phase / 'src/value').read_text(), 'tested')
        self.assertIn(b'checkpoint change', (self.evidence(state['checkpoint']) / 'unstaged.patch').read_bytes())
        self.assertEqual(self.git('status', '--porcelain'), '')

    def test_inherit_unchanged_and_reset_changed_spec_and_dependents(self):
        tasks = [work('child', ['one']), work(), work('independent')]
        self.register(tasks)
        first = self.drive([step(), step('child'), step('independent')])
        self.register([tasks[0], tasks[1] | {'title': 'renamed', 'max_attempts': 1}, tasks[2]])
        inherited = self.drive()
        self.assertEqual((inherited['status'], inherited['launches']), ('awaiting acceptance', 0))
        self.assertEqual({r['task'] for r in self.log() if r['kind'] == 'inherited'}, set(first['tasks']))
        self.assertTrue(all(r['commands'][0]['exit_code'] == 0 for r in self.log()))
        self.register([tasks[0], tasks[1] | {'spec': 'new specification'}, tasks[2]])
        changed = self.drive([step(), step('child')])
        self.assertEqual(changed['launches'], 2)
        self.assertEqual([(r['task'], r['kind']) for r in self.log()],
                         [('independent', 'inherited'), ('one', 'work'), ('child', 'work')])

    def test_inherited_commit_must_be_on_phase_head(self):
        base = self.register()
        first = self.drive([step()])
        self.git('reset', '--hard', base)
        self.git('commit', '--allow-empty', '-qm', 'unrelated commit', '-m', 'Attempt-Id: ' + first['tasks']['one']['attempt_id'])
        self.register()
        self.assertEqual(self.drive([step()])['launches'], 1)
        self.assertEqual(self.log()[0]['kind'], 'work')

    def test_inherited_accept_failure_resets_dependents_before_launch(self):
        check = command(sys.executable, '-c', "from pathlib import Path; assert Path('src/proof').exists()")
        tasks = [work('child', ['one']), work(accept=check), work('independent')]
        self.register(tasks)
        self.drive([step(edits={'src/proof': 'ok'}), step('child'), step('independent')])
        self.git('rm', 'src/proof')
        self.git('commit', '-qm', 'new baseline invalidates earlier acceptance')
        self.register(tasks)
        state = self.drive([step(edits={'src/proof': 'again'}), step('child')])
        self.assertEqual((state['status'], state['launches']), ('awaiting acceptance', 2))
        self.assertEqual([(r['task'], r['kind']) for r in self.log()],
                         [('independent', 'inherited'), ('one', 'work'), ('child', 'work')])

    def test_inherited_accept_gate_preserves_evidence_before_first_launch(self):
        script = "from pathlib import Path; Path('rule').write_text('changed') if Path('enabled').exists() else None"
        tasks = [work(accept=command(sys.executable, '-c', script))]
        gates = {'core_invariant': ['rule']}
        self.register(tasks, gates=gates)
        self.drive([step()])
        (self.phase / 'enabled').touch()
        self.git('add', 'enabled')
        self.git('commit', '-qm', 'new acceptance environment')
        self.register(tasks, gates=gates)
        state = self.drive()
        self.assertEqual((state['status'], state['launches'], state['tasks']['one']['gate']),
                         ('paused', 0, 'core_invariant'))
        self.assertFalse((self.phase / 'rule').exists())
        archive, = (self.records.current() / 'evidence').glob('inherited-*/untracked.zip')
        with zipfile.ZipFile(archive) as evidence:
            self.assertEqual(evidence.read('rule'), b'changed')

    def test_pause_between_launches(self):
        self.register([work(), work('two')])
        finish = loop.Driver.finish

        def pause_after_finish(driver, *args):
            finish(driver, *args)
            loop.control('pause', self.phase)

        with patch.object(loop.Driver, 'finish', pause_after_finish):
            state = self.drive([step(), step('two')])
        self.assertEqual((state['status'], state['launches']), ('paused', 1))
        loop.control('unpause', self.phase)
        self.assertEqual(self.drive([step('two')], resume=True)['status'], 'awaiting acceptance')

    def test_pause_during_launch(self):
        self.register()
        cancel = threading.Event()

        def pause_running():
            while not cancel.wait(.02):
                if (self.phase / 'src/ready').exists():
                    loop.control('pause', self.phase)
                    return

        thread = threading.Thread(target=pause_running, daemon=True)
        thread.start()
        try:
            state = self.drive([step(edits={'src/ready': '1'}) | {'delay': 5}])
        finally:
            cancel.set()
            thread.join()
        self.assertEqual((state['status'], self.log()[0]['reason']), ('paused', 'PAUSE'))
        self.assertFalse((self.phase / 'src/ready').exists())
        self.assertEqual(self.log()[0]['commands'], [])

    def test_only_active_time_counts_and_running_limit_is_enforced(self):
        self.register(active_hours=1)
        directory = loop.initialize(self.records)
        path = directory / 'state.json'
        state = json.loads(path.read_bytes())
        state['active_seconds'] = 3599.7
        path.write_text(json.dumps(state), encoding='utf-8')
        time.sleep(.4)  # idle between invocations
        state = self.drive([step() | {'delay': 2}], resume=True)
        self.assertEqual((state['status'], state['reason'], state['launches']), ('incomplete', 'active_hours', 1))
        self.assertEqual(self.log()[0]['reason'], 'timeout')

    def test_large_ledger_and_minimum_slice_overflow(self):
        items = [work(str(i), spec='x' * 600) for i in range(25)]
        self.register(items, slice_chars=1200, max_launches=1)
        state = self.drive([step('0')])
        self.assertEqual(state['tasks']['0']['status'], 'done')
        self.assertLessEqual(len((self.evidence(self.log()[0]) / 'prompt.txt').read_text(encoding='utf-8')), 1200)
        self.register(slice_chars=10)
        state = self.drive()
        self.assertEqual((state['tasks']['one']['reason'], state['launches'], self.host.calls.value), ('slice', 0, 0))

    def test_scope_checked_after_worker_and_after_accept(self):
        touch = command(sys.executable, '-c', "open('outside','w').close()")
        for scripts, accept, commands in [([step(edits={'outside': 'x'})], 'git diff --check', 0), ([step()], touch, 1)]:
            with self.subTest(accept=accept):
                self.register([work(max_attempts=1, accept=accept)])
                state = self.drive(scripts)
                self.assertEqual(state['tasks']['one']['reason'], 'scope')
                self.assertEqual(len(self.log()[0]['commands']), commands)
                self.assertFalse((self.phase / 'outside').exists())

    def test_scope_detects_committed_staged_and_reverted_worktree_edits(self):
        base = self.register()
        (self.phase / 'committed').touch()
        self.git('add', 'committed')
        self.git('commit', '-qm', 'unexpected')
        (self.phase / 'staged').touch()
        self.git('add', 'staged')
        (self.phase / 'staged').unlink()
        (self.phase / 'untracked').touch()
        self.assertEqual(classify_changes(self.phase, base, ['src/**'], protected=[], gates={},
                                          ignored_before=[], denials=[])[2], ['committed', 'staged', 'untracked'])

    def test_interrupted_before_commit_saves_dirty_tree_without_reading_modified_tools(self):
        base = self.register([work(max_attempts=1)])
        with patch.object(loop.Driver, 'commit', side_effect=Crash), self.assertRaises(Crash):
            self.drive([step(edits={'src/file': 'keep this evidence'})])
        self.git('add', 'src/file')
        (self.phase / LEDGER).write_text('{broken', encoding='utf-8')
        (self.phase / 'tools').mkdir()
        (self.phase / 'tools/loop.py').write_text('raise AssertionError()', encoding='utf-8')
        state = self.drive(resume=True)
        self.assertEqual((state['launches'], state['tasks']['one']['reason']), (1, 'interrupted'))
        self.assertEqual(self.git('rev-parse', 'HEAD'), base)
        self.assertEqual(self.git('status', '--porcelain'), '')
        evidence = self.evidence(self.log()[0])
        self.assertIn(b'keep this evidence', (evidence / 'staged.patch').read_bytes())
        self.assertIn(b'{broken', (evidence / 'unstaged.patch').read_bytes())
        with zipfile.ZipFile(evidence / 'untracked.zip') as archive:
            self.assertIn('tools/loop.py', archive.namelist())

    def test_interrupted_after_real_or_empty_commit_rechecks_without_replay(self):
        for edits in ({'src/file': 'verified'}, {}):
            with self.subTest(edits=edits):
                base = self.register([work(spec='recover ' + str(edits))])
                with patch.object(loop.Driver, 'finish', side_effect=Crash), self.assertRaises(Crash):
                    self.drive([step(edits=edits)])
                head = self.git('rev-parse', 'HEAD')
                self.assertNotEqual(base, head)
                self.assertEqual(bool(self.git('diff', '--name-only', base, head)), bool(edits))
                state = self.drive(resume=True)
                self.assertEqual((state['status'], state['launches'], self.host.calls.value), ('awaiting acceptance', 1, 0))
                self.assertEqual(self.git('rev-parse', 'HEAD'), head)
                self.drive(resume=True)
                self.assertEqual(len(self.log()), 1)
                self.assertEqual([r['exit_code'] for r in self.log()[0]['commands']], [0, 0])

    def test_rejected_hook_is_a_failed_attempt_with_output(self):
        base = self.register([work(max_attempts=1)])
        hook = self.hooks / 'pre-commit'
        hook.write_bytes(b'#!/bin/sh\necho "review hook refused" >&2\nexit 1\n')
        hook.chmod(0o755)
        state = self.drive([step(edits={'src/file': 'rollback'})])
        self.assertEqual(state['tasks']['one']['reason'], 'commit rejected')
        self.assertEqual(base, self.git('rev-parse', 'HEAD'))
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.assertIn('review hook refused', (self.evidence(self.log()[0]) / 'commit.txt').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
