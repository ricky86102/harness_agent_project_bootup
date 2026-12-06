"""Loop ledger schema, snapshot, pre-commit and phase worktree regression tests."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import check_docs as docs
import check_loop_plan as loop

PLAN = docs.ACTIVE_DIR + 'nested/phase.2.md'
LEDGER = PLAN[:-3] + '/tasks.json'
APPROVAL = PLAN[:-3] + '/approval.json'
PLAN_TEXT = '# P2\n\n## Current State\n\nStatus: active\nNext Step: build\nBlockers: none\nRoadmap: Phase 2\n\n## Records\n'

def task(task_id, deps=()):
    return {'id': task_id, 'title': 'Add command', 'spec': 'Implement command dispatch.', 'deps': list(deps),
            'files': ['src/cmd/**'], 'accept': 'python -m unittest', 'tier': 'implementer-spec', 'max_attempts': 3}

def ledger():
    return {'version': 1, 'plan': PLAN, 'host': 'claude',
            'budget': {'active_hours': 10, 'max_launches': 300, 'launch_timeout_min': 45,
                       'consecutive_failures': 4, 'slice_chars': 4000},
            'protected': ['tools/**'], 'gates': dict.fromkeys(loop.GATES, []),
            'commands': {'all': 'python tools/verify.py'},
            'checkpoints': {'every_done': 5, 'commands': ['all'], 'rerun_done_accepts': True},
            'tasks': [task('two', ['one']), task('one')]}

def approval():
    return {'approved_by': 'user', 'approved_at': '2026-11-22T12:34:56Z',
            'plan_sha256': 'AF' * 32, 'ledger_sha256': 'ab' * 32}

class SchemaTest(unittest.TestCase):
    def test_valid_ledgers_and_empty_scaffold(self):
        data = ledger()
        self.assertEqual(loop.validate_ledger(data), [])
        data['host'] = 'codex'
        data['tasks'][0].update(tier='implementer-core', spec='語' * 600)
        self.assertEqual(loop.validate_ledger(data), [])
        data.update(tasks=[], commands={}, gates={}, protected=[])
        data['checkpoints']['commands'] = []
        self.assertEqual(loop.validate_ledger(data), [])

    def test_required_fields(self):
        for section in ('ledger', 'budget', 'checkpoints', 'task'):
            def fields(data):
                if section == 'ledger':
                    return data
                if section == 'task':
                    return data['tasks'][0]
                return data[section]
            for key in fields(ledger()):
                with self.subTest(section=section, key=key):
                    data = ledger()
                    del fields(data)[key]
                    self.assertIn(key, '\n'.join(loop.validate_ledger(data)))

    def test_ledger_field_values(self):
        cases = [
            ('version', True, 'version'), ('version', 2, 'version'), ('version', 1.0, 'version'),
            ('plan', 'src/phase.md', 'plan'), ('plan', docs.ACTIVE_DIR + '../a.md', 'plan'),
            ('plan', docs.ACTIVE_DIR + 'a.json', 'plan'), ('host', 'default', 'host'),
            ('budget', [], 'budget'), ('protected', 'tools/**', 'protected'), ('protected', [42], 'protected'),
            ('gates', [], 'gates'), ('gates', {'other': []}, 'unknown gate'),
            ('gates', {'budget': 'x'}, 'gates.budget'), ('gates', {'budget': [None]}, 'gates.budget'),
            ('commands', [], 'commands'), ('commands', {'': 'x'}, 'commands'),
            ('commands', {'all': ' '}, 'commands'), ('commands', {'all': 1}, 'commands'),
            ('checkpoints', 1, 'checkpoints'), ('tasks', {}, 'tasks'), ('tasks', ['a'], 'tasks[0]'),
            ('status', 'todo', 'progress field'), ('attempts', 0, 'progress field'),
        ]
        self.assertIn('object', loop.validate_ledger([])[0])
        for key, value, message in cases:
            with self.subTest(key=key, value=value):
                self.assertIn(message, '\n'.join(loop.validate_ledger(dict(ledger(), **{key: value}))))

    def test_budget_and_checkpoints(self):
        for key in ledger()['budget']:
            for value in (0, -1, False, True, 1.5, '1'):
                with self.subTest(key=key, value=value):
                    data = ledger()
                    data['budget'][key] = value
                    self.assertIn('budget.' + key, '\n'.join(loop.validate_ledger(data)))
        data = ledger()
        data['budget']['extra'] = 10
        self.assertIn('unknown budget key', '\n'.join(loop.validate_ledger(data)))
        for key, value in [('every_done', 0), ('every_done', True), ('commands', 'all'), ('commands', [1]),
                           ('commands', ['missing']), ('rerun_done_accepts', False), ('rerun_done_accepts', 1)]:
            with self.subTest(key=key, value=value):
                data = ledger()
                data['checkpoints'][key] = value
                self.assertIn('checkpoints.' + key, '\n'.join(loop.validate_ledger(data)))

    def test_task_values_and_dependencies(self):
        for key, value, message in [
                ('id', [], 'id'), ('title', ' ', 'title'), ('spec', '語' * 601, '600'), ('spec', 2, 'spec'),
                ('deps', 'one', 'deps'), ('deps', [{}], 'deps'), ('deps', ['absent'], 'unknown task'),
                ('deps', ['two'], 'cycle'), ('files', [], 'files'), ('files', [42], 'files'),
                ('files', 'src/**', 'files'), ('accept', ' ', 'accept'), ('accept', ['cmd'], 'accept'),
                ('tier', 'researcher', 'tier'), ('max_attempts', 0, 'max_attempts'), ('max_attempts', True, 'max_attempts'),
                ('status', 'todo', 'status'), ('attempts', 0, 'attempts'), ('id', 'one', 'duplicate task id')]:
            with self.subTest(key=key, value=value):
                data = ledger()
                data['tasks'][0][key] = value
                self.assertIn(message, '\n'.join(loop.validate_ledger(data)))
        data = ledger()
        data['tasks'][1]['deps'] = ['two']
        self.assertIn('cycle', '\n'.join(loop.validate_ledger(data)))

    def test_approval_fields(self):
        self.assertEqual(loop.validate_approval(approval()), [])
        for offset in ('+08:00', '-03:30'):
            self.assertEqual(loop.validate_approval(dict(approval(), approved_at='2026-11-22T12:34:56' + offset)), [])
        self.assertIn('object', loop.validate_approval([])[0])
        for key in approval():
            data = approval()
            del data[key]
            self.assertIn(key, '\n'.join(loop.validate_approval(data)))
        for key, value in [('approved_by', ' '), ('approved_at', 'yesterday'), ('approved_at', '2026-02-30T12:00Z'),
                           ('approved_at', '2026-11-22'), ('approved_at', '2026-11-22T12:34:56'),
                           ('approved_at', '2026-11-22T12:34:56+0830'), ('approved_at', '2026-11-22T12:34:56+08:60'),
                           ('plan_sha256', '0' * 63), ('ledger_sha256', 'z' * 64)]:
            with self.subTest(key=key, value=value):
                self.assertIn(key, '\n'.join(loop.validate_approval(dict(approval(), **{key: value}))))

@unittest.skipUnless(shutil.which('git'), 'git not installed')
class LoopRepoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name, 'project')
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'test')
        self.git('config', 'user.email', 'test@example.com')
        self.git('config', 'core.autocrlf', 'false')
        self.write(docs.ROADMAP, '# R\n\n## Current State\n\nCurrent Phase: 2\n- Phase 2: [plan](active/nested/phase.2.md)\n\n## Records\n')
        self.write(PLAN, PLAN_TEXT)
        for script in ('check_docs.py', 'check_loop_plan.py'):
            target = self.repo / 'tools' / script
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(Path(__file__).with_name(script), target)

    def write(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')

    def git(self, *args, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd or self.repo, capture_output=True, text=True,
                              encoding='utf-8', check=True).stdout.strip()

    def check(self, staged=False):
        return loop.check_loop_plan(self.repo, staged)

    def test_ledger_binding_and_orphan_approval(self):
        self.write(LEDGER, json.dumps(ledger()))
        self.write(APPROVAL, json.dumps(approval()))
        self.assertEqual(self.check(), [])
        plan_path = self.repo / PLAN
        plan_path.rename(plan_path.with_name('other.md'))
        self.assertIn('sole active plan', self.check()[0])
        self.write(PLAN, PLAN_TEXT)
        self.assertIn('sole active plan', self.check()[0])
        plan_path.with_name('other.md').unlink()
        self.write(LEDGER, json.dumps(dict(ledger(), plan=docs.ACTIVE_DIR + 'wrong.md')))
        self.assertIn('sole active plan', self.check()[0])
        (self.repo / LEDGER).unlink()
        self.assertIn('sibling tasks.json', self.check()[0])
        self.write(APPROVAL, '{')
        self.assertIn(APPROVAL + ': cannot read JSON', self.check()[0])

    def test_staged_uses_index_for_plan_ledger_and_approval(self):
        self.write(LEDGER, 'broken')
        self.write(APPROVAL, '{}')
        self.git('add', '.')
        self.write(LEDGER, json.dumps(ledger()))
        self.write(APPROVAL, json.dumps(approval()))
        self.assertEqual(self.check(), [])
        args = [sys.executable, 'tools/check_loop_plan.py', '--staged']
        result = subprocess.run(args, cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn(LEDGER + ': cannot read JSON', result.stdout)
        self.assertIn(APPROVAL + ': approved_by', result.stdout)
        self.git('add', '.')
        (self.repo / PLAN).unlink()
        self.write(LEDGER, 'broken')
        self.write(APPROVAL, '{}')
        self.assertEqual(self.check(staged=True), [])
        self.git('add', '-u', '--', PLAN)
        self.write(PLAN, PLAN_TEXT)
        self.assertIn('sole active plan', self.check(staged=True)[0])

    def test_large_ledger_outside_document_budget(self):
        self.write('AGENTS.md', ''.join(f'[policy]({p})\n' for p in docs.POLICIES))
        self.write('CLAUDE.md', '@AGENTS.md\n')
        self.write('ARCHITECTURE.md', '# Architecture\n')
        for name in docs.POLICIES:
            self.write(name, '# Policy\n\n## Current State\n\nRules.\n\n## Records\n')
        data = ledger()
        data['tasks'] = [dict(task(str(i)), spec='x' * 600) for i in range(24)]
        content = json.dumps(data)
        self.assertGreater(len(content), 10000)
        self.write(LEDGER, content)
        self.git('add', '.')
        for staged in (False, True):
            with self.subTest(staged=staged):
                self.assertNotIn(LEDGER, docs.Snapshot(self.repo, staged).texts)
                self.assertEqual(docs.check_docs(self.repo, staged), [])
                self.assertEqual(self.check(staged), [])

    def test_phase_branch_pre_commit_blocks_invalid_index(self):
        self.git('add', '.')
        self.git('commit', '-qm', 'baseline')
        self.git('switch', '-qc', 'phase/2-test')
        hook = self.repo / '.git/hooks/pre-commit'
        hook.write_bytes((Path(__file__).resolve().parents[1] / '.githooks/pre-commit').read_bytes().replace(b'\r\n', b'\n'))
        # The shipped hook resolves tools relative to its directory.
        hooks = self.repo / '.githooks'
        hooks.mkdir()
        hook = hook.rename(hooks / 'pre-commit')
        hook.chmod(0o755)
        self.git('config', 'core.hooksPath', str(hooks))
        shutil.copyfile(Path(__file__).with_name('git_guard.py'), self.repo / 'tools/git_guard.py')
        self.write(LEDGER, json.dumps(dict(ledger(), host='unknown')))
        self.git('add', LEDGER)
        self.write(LEDGER, json.dumps(ledger()))
        result = subprocess.run(['git', 'commit', '-m', 'bad ledger'], cwd=self.repo, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(LEDGER + ': host', result.stderr + result.stdout)
        self.git('add', LEDGER)
        self.git('commit', '-qm', 'fixed ledger')

    def start(self, *flags, host=None):
        env = {k: v for k, v in os.environ.items() if k != 'CLAUDECODE' and not k.startswith('CODEX_')}
        if host:
            env[host] = '1'
        return subprocess.run([sys.executable, str(Path(__file__).with_name('phase.py')), 'start', 'editor', *flags],
                              cwd=self.repo, env=env, capture_output=True, text=True)

    def test_phase_loop_scaffolds_and_commits_in_new_worktree(self):
        self.write('tests/test_[ui].py', '# test\n')
        self.write('tools/test_cmd.py', '# test\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'baseline')
        self.write(docs.ACTIVE_DIR + 'local.md', '# uncommitted plan\n')
        self.write('tests/test_local.py', '# untracked\n')
        result = self.start('--loop', host='CODEX_SANDBOX')
        self.assertEqual(result.returncode, 0, result.stderr)
        worktree = self.repo.parent / 'project.worktrees/phase-2-editor'
        self.assertEqual(self.git('branch', '--show-current', cwd=worktree), 'phase/2-editor')
        self.assertEqual(self.git('log', '-1', '--format=%s', cwd=worktree), 'loop: scaffold ledger')
        self.assertEqual(self.git('status', '--porcelain', cwd=worktree), '')
        self.assertEqual(self.git('log', '-1', '--format=%s'), 'baseline')
        self.assertFalse((self.repo / LEDGER).exists())
        self.assertEqual(loop.check_loop_plan(worktree, staged=True), [])
        data = json.loads((worktree / LEDGER).read_text(encoding='utf-8'))
        self.assertEqual((data['plan'], data['host'], data['budget']), (PLAN, 'codex', ledger()['budget']))
        self.assertEqual(data['tasks'], [])
        self.assertEqual(data['commands'], {})
        self.assertEqual(data['checkpoints'], {'every_done': 5, 'commands': [], 'rerun_done_accepts': True, 'final_review': False})
        self.assertEqual(data['protected'], ['tools/**', '.githooks/**', '.claude/**', '.codex/**', '.agents/**',
                                             'docs/exec-plans/**', 'AGENTS.md'])
        self.assertEqual(data['gates'], {'core_invariant': ['ARCHITECTURE.md'], 'roadmap_direction': [docs.ROADMAP],
                                         'weaken_acceptance': ['tests/test_[[]ui].py', 'tools/test_cmd.py'],
                                         'delete_evidence': ['docs/exec-plans/completed/**', 'docs/archive/**']})
        state = docs.current_state(PLAN, (worktree / PLAN).read_text(encoding='utf-8'))
        self.assertIn(LEDGER, docs.links_in(PLAN, state))

    def test_phase_loop_defaults_to_claude_and_preserves_existing_plan_link(self):
        original = PLAN_TEXT.replace('## Records', '[Ledger](phase.2/tasks.json)\n\n## Records')
        self.write(PLAN, original)
        self.git('add', '.')
        self.git('commit', '-qm', 'baseline')
        result = self.start('--loop')
        self.assertEqual(result.returncode, 0, result.stderr)
        branch = 'phase/2-editor'
        self.assertEqual(json.loads(self.git('show', f'{branch}:{LEDGER}'))['host'], 'claude')
        self.assertEqual(self.git('diff', '--name-only', 'main', branch), LEDGER)

    def test_loop_requires_one_committed_plan_before_creating_branch(self):
        (self.repo / PLAN).unlink()
        self.git('add', '.')
        self.git('commit', '-qm', 'no plan')
        for count in (0, 2):
            if count:
                self.write(PLAN, PLAN_TEXT)
                self.write(docs.ACTIVE_DIR + 'other.md', PLAN_TEXT)
                self.git('add', '.')
                self.git('commit', '-qm', 'two plans')
            result = self.start('--loop')
            self.assertEqual(result.returncode, 1)
            self.assertIn(f'exactly one active plan under {docs.ACTIVE_DIR} (found {count})', result.stderr)
            self.assertEqual(self.git('branch', '--list', 'phase/*'), '')
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git('rev-parse', 'main'), self.git('rev-parse', 'phase/2-editor'))

    def test_loop_preserves_existing_ledger(self):
        self.write(LEDGER, json.dumps(ledger()))
        self.git('add', '.')
        self.git('commit', '-qm', 'existing ledger')
        result = self.start('--loop')
        self.assertEqual(result.returncode, 1)
        self.assertIn(LEDGER + ' already exists', result.stderr)
        self.assertEqual(self.git('branch', '--list', 'phase/*'), '')

if __name__ == '__main__':
    unittest.main()
