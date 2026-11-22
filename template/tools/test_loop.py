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
from unittest.mock import patch
import zipfile

import loop
from loop_process import FakeHost, Stopped, TestRunner, supervised
from loop_records import PhaseRecords, approve, classify_changes, digest, flush_log, locked, matches, validate_snapshot
from test_check_loop_plan import APPROVAL, LEDGER, PLAN, PLAN_TEXT, ledger, task


def command(*args):
    return subprocess.list2cmdline(args) if os.name == 'nt' else shlex.join(args)


def work(name='one', deps=(), **overrides):
    return dict(task(name, deps), **({'files': ['src/**'], 'accept': 'git diff --check'} | overrides))


def result(name='one', status='done', **fields):
    return {'task': name, 'status': status, 'summary': name + ' summary',
            'gate': None, 'evidence': '', 'question': '', 'wait': None} | fields


def step(name='one', edits=None):
    return {'result': result(name), 'edits': edits or {}}


def block(gate):
    return {'result': result(status='blocked', gate=gate, evidence='claim evidence', question='Approve it?'),
            'edits': {'src/retry': 'discard me'}}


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

    def test_result_protocol(self):
        commands = {'wait': 'script'}
        for value in [result(), block('budget')['result'], result(status='partial'), result(status='partial', wait='wait')]:
            self.assertTrue(loop.valid_result(value, 'one', commands))
        for value in [None, 'done', {}, result('other'), result(status='unknown'), result(summary='x' * 301),
                      result(status='blocked'), result(status='blocked', gate='other', evidence='e', question='q'),
                      result(wait='wait'), result(status='partial', wait=[]), result(status='partial', wait='unknown')]:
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
        for name in ('run', 'resume'):
            with self.subTest(name=name), contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(loop.main([name, '--phase', str(phase)]), 1)
                self.assertIn('isolation unavailable', stderr.getvalue())
        runner = TestRunner()
        with patch.object(runner, 'self_test', return_value=False), self.assertRaisesRegex(loop.LoopError, 'isolation unavailable'):
            loop.drive(phase, runner=runner)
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

    def register(self, tasks=None, **budget):
        data = ledger()
        data['tasks'] = [work()] if tasks is None else tasks
        data['budget'].update(budget)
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
        self.assertEqual([r['task'] for r in logs], ['one', 'two', 'three'])
        commits = self.git('rev-list', '--reverse', base + '..HEAD').splitlines()
        self.assertEqual(len(commits), 3)
        for sha, row in zip(commits, logs):
            self.assertIn('Attempt-Id: ' + row['attempt_id'], self.git('log', '-1', '--format=%B', sha))
            self.assertEqual(row['commands'][0]['exit_code'], 0)
        self.assertEqual(self.git('diff', '--name-only', commits[0], commits[2]), '')
        self.assertIn('one summary', (self.evidence(logs[1]) / 'prompt.txt').read_text(encoding='utf-8'))
        self.assertEqual(json.loads(loop.control('status', self.phase))['status'], 'awaiting acceptance')

    def test_failed_accept_rolls_back_and_strands_deps(self):
        base = self.register([work('two', ['one']), work(max_attempts=1, accept='git cat-file -e HEAD:missing')])
        state = self.drive([step(edits={'src/file': 'evidence'})])
        self.assertEqual([state['tasks'][k]['status'] for k in ('one', 'two')], ['failed', 'stranded'])
        self.assertEqual((state['status'], state['tasks']['one']['reason']), ('incomplete', 'accept'))
        self.assertEqual(self.git('rev-parse', 'HEAD'), base)
        self.assertEqual(self.git('status', '--porcelain'), '')
        with zipfile.ZipFile(self.evidence(self.log()[0]) / 'untracked.zip') as archive:
            self.assertEqual(archive.read('src/file'), b'evidence')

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
        self.assertEqual([r['reason'] for r in self.log()], ['partial', 'wait-not-implemented'])
        self.assertTrue(all(not r['commands'] for r in self.log()))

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
        self.assertEqual(classify_changes(self.phase, base, ['src/**'])[1], ['committed', 'staged', 'untracked'])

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
                base = self.register()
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
