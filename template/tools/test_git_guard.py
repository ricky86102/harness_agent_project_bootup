"""Workflow guard regression tests: main-branch rules, agent command guard, phase parsing, runs branch."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import agent_guard
import git_guard as guard
import phase
import runs

class MessageTest(unittest.TestCase):
    def test_phase_subject_passes(self):
        self.assertEqual(guard.message_errors('phase(3): add subtitle pipeline\n'), [])
        self.assertEqual(guard.message_errors('fix: correct a typo\n'), [])

    def test_other_subjects_fail(self):
        for text in ('run: produce episode\n', 'feat: add thing\n', 'phase(x): bad number\n'):
            self.assertTrue(guard.message_errors(text), text)

    def test_long_subject_fails(self):
        self.assertTrue(guard.message_errors('phase(1): ' + 'x' * 80))

    def test_body_must_stay_short(self):
        ok = 'phase(2): ship editor\n\nWhy one.\nWhy two.\n\nCo-Authored-By: A <a@b.c>\n'
        self.assertEqual(guard.message_errors(ok), [])
        squash_log = 'phase(2): ship editor\n\n' + ''.join(f'    wip {i}\n' for i in range(9))
        self.assertTrue(any('concise' in e for e in guard.message_errors(squash_log)))

    def test_body_needs_blank_line_and_comments_ignored(self):
        self.assertTrue(guard.message_errors('phase(1): x\nbody\n'))
        self.assertEqual(guard.message_errors('# help\nphase(1): x\n# more\n'), [])

class FixScopeTest(unittest.TestCase):
    def test_rules_and_enforcement_need_a_phase(self):
        import check_docs as docs
        for path in (*docs.POLICIES, docs.ROADMAP, docs.UNGOVERNED, 'AGENTS.md', 'ARCHITECTURE.md', 'tools/verify.py',
                     '.githooks/pre-commit', 'tools/loop.py'):
            with self.subTest(path=path):
                self.assertTrue(guard.fix_errors('fix: x', [path]))
                self.assertEqual(guard.fix_errors('phase(1): x', [path]), [])
        self.assertEqual(guard.fix_errors('fix: x', ['src/a.py', 'docs/guide.md', 'tools/export.py', 'tools/loopback.py', '']), [])

class PathTest(unittest.TestCase):
    def test_runs_paths(self):
        paths = ['runs', 'runs/ep12/run.json', 'src/core/a.py', 'runsheet.md', '']
        self.assertEqual(guard.runs_paths(paths), ['runs', 'runs/ep12/run.json'])

class AgentGuardTest(unittest.TestCase):
    PROTECTED = ('main',)

    def reason(self, command, branch='main'):
        return agent_guard.blocked_reason(command, branch, self.PROTECTED, 'runs')

    def test_hook_bypass_blocked(self):
        for command in ('git commit --no-verify -m x', 'git commit -nm x', 'git -c core.hooksPath=/dev/null commit -m x',
                        'git config core.hooksPath .githooks', 'git update-ref refs/heads/main abc',
                        'git push --force origin main', 'git merge --allow-unrelated-histories runs',
                        'git config harness.reviewStrict false', 'git config --unset harness.reviewer'):
            self.assertTrue(self.reason(command), command)

    def test_bypass_is_found_inside_a_larger_command(self):
        for command in ('echo hi && git commit --no-verify', 'bash -c "git commit --no-verify"', 'x=$(git update-ref a b)',
                        'echo "$(git update-ref a b)"', 'git commit \\\n -m x \\\n --no-verify', 'git commit `\n -m x `\n -n',
                        'bash <<EOF\ngit push --force\nEOF', "git commit -F - <<'E'\nit's\nE\ngit push -f", "# don't\ngit push -f",
                        'sudo git push origin +main', 'git -c core.hookspath= commit', 'if true; then git push -f; fi',
                        r'"C:\Program Files\Git\bin\git.exe" push -f'):
            self.assertTrue(self.reason(command), command)

    def test_text_and_queries_about_git_are_not_a_bypass(self):
        for command in ('git config --get core.hooksPath', 'git config core.hooksPath', 'git log --grep="core.hooksPath"',
                        'git commit -m "docs: explain --no-verify"', 'git commit -m "feat: add -n flag"', 'git grep update-ref',
                        'grep -rn "harness.reviewer" .git/config', 'git log --grep "merge conflict"', 'git push -n origin main',
                        "git commit -F - <<'E'\nnever git push --force; it's a rule\nE",
                        "git commit -m @'\ndon't git push --force\n'@",
                        'git commit -m "$(cat <<\'E\'\nfix: explain git update-ref\nE\n)"'):
            self.assertIsNone(self.reason(command), command)

    def test_merge_follows_the_directory_it_runs_in(self):
        for command in ('git -C ../work merge main', 'cd ../work && git merge main'):
            self.assertIsNone(agent_guard.blocked_reason(command, 'main', self.PROTECTED, 'runs', lambda path: 'phase/2-x'))
            self.assertTrue(agent_guard.blocked_reason(command, 'phase/2-x', self.PROTECTED, 'runs', lambda path: 'main'))

    def test_merge_on_main(self):
        self.assertTrue(self.reason('git merge phase/2-editor'))
        self.assertTrue(self.reason('git merge --ff-only phase/2-editor'))
        self.assertTrue(self.reason('git merge --ff-only fix/typo'))
        self.assertIsNone(self.reason('git merge --squash phase/2-editor'))
        self.assertIsNone(self.reason('git merge --ff-only origin/main'))
        self.assertIsNone(self.reason('git merge main', branch='phase/2-editor'))

    def test_runs_worktree_stays_on_runs(self):
        self.assertTrue(self.reason('git switch main', branch='runs'))
        self.assertTrue(self.reason('git checkout main', branch='runs'))
        self.assertIsNone(self.reason('git checkout -- ep1/run.json', branch='runs'))
        self.assertIsNone(self.reason('git switch phase/2-x', branch='main'))

    def test_double_force_clean_blocked(self):
        self.assertTrue(self.reason('git clean -ffdx'))
        self.assertTrue(self.reason('git clean -f -f -d'))
        self.assertIsNone(self.reason('git clean -fdx'))

    def test_normal_commands_pass(self):
        for command in ('git commit -m "phase(1): x"', 'git merge-base --is-ancestor main phase/2-x',
                        'git push origin main', 'git status'):
            self.assertIsNone(self.reason(command), command)

class PhaseParsingTest(unittest.TestCase):
    def test_current_phase(self):
        self.assertEqual(phase.current_phase('# R\n\n## Current State\n\nCurrent Phase: 4\n\n## Records\n'), 4)
        with self.assertRaises(phase.PhaseError):
            phase.current_phase('no marker')

    def test_names(self):
        self.assertTrue(phase.SLUG.match('subtitle-pipeline'))
        self.assertFalse(phase.SLUG.match('Bad Slug'))
        self.assertEqual(phase.BRANCH.match('phase/12-subtitle-pipeline')[1], '12')

class RunsUnitTest(unittest.TestCase):
    def test_stamp_keeps_pipeline_fields(self):
        meta = runs.stamp({'duration': 61, 'run': 'old'}, 'ep1', 'accepted', 'abc', False, 'T')
        self.assertEqual(meta, {'duration': 61, 'run': 'ep1', 'summary': 'accepted', 'pipeline': 'abc',
                                'pipeline_dirty': False, 'recorded_at': 'T'})

    def test_missing_refspecs(self):
        existing = ['refs/heads/main:refs/heads/main']
        self.assertEqual(runs.missing_refspecs(existing, ('main', 'runs')), ['refs/heads/runs:refs/heads/runs'])

    def test_run_id(self):
        self.assertTrue(runs.RUN_ID.match('0047_the-raven'))
        self.assertFalse(runs.RUN_ID.match('../escape'))

@unittest.skipUnless(shutil.which('git'), 'git not installed')
class RunsIntegrationTest(unittest.TestCase):
    """setup creates an orphan runs worktree; record commits there and leaves the main branch untouched."""

    def git(self, *args, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd or self.main, capture_output=True, text=True,
                              check=True).stdout.strip()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.main = Path(self.tmp.name, 'repo')
        self.main.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'test')
        self.git('config', 'user.email', 'test@example.com')
        self.git('config', 'core.autocrlf', 'false')

    def tearDown(self):
        subprocess.run(['git', 'worktree', 'remove', '--force', 'runs'], cwd=self.main, capture_output=True)
        self.tmp.cleanup()

    def test_setup_and_record(self):
        runs.setup(self.main)
        runs.setup(self.main)  # idempotent
        self.assertEqual(self.git('config', 'harness.mainBranch'), 'main')
        worktree = self.main / 'runs'
        self.assertEqual(self.git('branch', '--show-current', cwd=worktree), 'runs')
        self.git('add', '.gitignore')
        self.git('commit', '-qm', 'phase(1): scaffold')
        (worktree / 'ep1').mkdir()
        (worktree / 'ep1' / 'run.json').write_text('{"duration": 61}\n', encoding='utf-8')
        (worktree / 'ep1' / 'video.mp4').write_bytes(b'media')
        runs.record('ep1', 'accept episode one', self.main)
        meta = json.loads(self.git('show', 'runs:ep1/run.json'))
        self.assertEqual(meta['pipeline'], self.git('rev-parse', 'main'))
        self.assertEqual(meta['duration'], 61)
        self.assertEqual(self.git('log', '-1', '--format=%s', 'runs', '--'), 'run(ep1): accept episode one')
        self.assertNotIn('ep1/video.mp4', self.git('ls-tree', '-r', '--name-only', 'runs'))
        self.assertEqual(self.git('log', '--format=%s', 'main', '--'), 'phase(1): scaffold')
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.assertIsNone(guard.git('merge-base', 'main', 'runs', cwd=self.main, check=False))

    def test_scaffold_can_be_added_to_existing_history_once(self):
        def staged(name, text):
            path = self.main / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
            self.git('add', name)
            cwd = os.getcwd()
            os.chdir(self.main)
            try:
                with contextlib.redirect_stderr(io.StringIO()), patch.object(guard, 'run_checks', lambda **_: 0):
                    return guard.pre_commit()
            finally:
                os.chdir(cwd)
        self.git('config', 'harness.mainBranch', 'main')
        self.git('commit', '-qm', 'old history', '--allow-empty')
        self.assertEqual(staged('app.py', 'x = 1'), 1)
        merge_head = self.main / '.git' / 'MERGE_HEAD'
        merge_head.write_text(self.git('rev-parse', 'HEAD'), encoding='utf-8')
        self.assertEqual(staged(guard.HARNESS_FILE, '# guard'), 1)
        merge_head.unlink()
        self.assertEqual(staged(guard.HARNESS_FILE, '# guard'), 0)
        self.git('commit', '-qm', 'phase(1): add the harness')
        self.assertEqual(staged('app.py', 'x = 2'), 1)

    def push_main(self, remote_sha):
        line = f"refs/heads/main {self.git('rev-parse', 'main')} refs/heads/main {remote_sha}\n"
        return subprocess.run([sys.executable, guard.__file__, 'pre-push', 'origin'], cwd=self.main, input=line,
                              capture_output=True, text=True, encoding='utf-8')

    def test_push_checks_commits_the_remote_holds_on_another_branch(self):
        self.git('config', 'harness.mainBranch', 'main')
        (self.main / 'AGENTS.md').write_text('a\n', encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-qm', 'old history')
        base = self.git('rev-parse', 'HEAD')
        (self.main / 'AGENTS.md').write_text('b\n', encoding='utf-8')
        self.git('commit', '-qam', 'fix: change the rules')
        self.git('update-ref', 'refs/remotes/origin/backup', 'HEAD')
        result = self.push_main(base)
        self.assertEqual(result.returncode, 1)
        self.assertIn('a fix must not change AGENTS.md', result.stderr)
        self.git('config', 'harness.baseline', self.git('rev-parse', 'HEAD'))
        self.assertEqual(self.push_main(guard.ZERO).returncode, 0)
        self.assertIn('git fetch origin', self.push_main('1' * 40).stderr)

    def test_setup_never_disables_existing_hooks_silently(self):
        hook = self.main / '.git' / 'hooks' / 'pre-push'
        hook.parent.mkdir(exist_ok=True)
        hook.write_text('#!/bin/sh\n', encoding='utf-8')
        hook.chmod(0o755)
        before = (self.main / '.git' / 'config').read_bytes()
        with self.assertRaisesRegex(runs.RunsError, 'pre-push.*--replace-hooks'):
            runs.setup(self.main)
        self.assertEqual((self.main / '.git' / 'config').read_bytes(), before)
        runs.setup(self.main, replace_hooks=True)
        runs.setup(self.main)  # .githooks is already in charge
        self.git('config', 'core.hooksPath', '.husky')
        runs.setup(self.main)  # a missing folder runs no hooks
        self.git('config', 'core.hooksPath', '.husky')
        (self.main / '.husky').mkdir()
        (self.main / '.husky' / 'pre-push').write_text('#!/bin/sh\n', encoding='utf-8')
        (self.main / '.husky' / 'pre-push').chmod(0o755)
        with self.assertRaisesRegex(runs.RunsError, 'husky'):
            runs.setup(self.main)

    def test_record_leaves_other_staged_runs_alone(self):
        runs.setup(self.main)
        worktree = self.main / 'runs'
        for name in ('ep1', 'ep2'):
            (worktree / name).mkdir()
            (worktree / name / 'notes.txt').write_text(name, encoding='utf-8')
        self.git('add', 'ep2', cwd=worktree)
        runs.record('ep1', 'accept episode one', self.main)
        self.assertEqual(self.git('show', '--name-only', '--format=', 'runs', '--').splitlines(),
                         ['ep1/notes.txt', 'ep1/run.json'])
        self.assertEqual(self.git('diff', '--cached', '--name-only', cwd=worktree), 'ep2/notes.txt')

    def test_setup_refuses_an_occupied_folder_before_changing_anything(self):
        (self.main / 'runs').mkdir()
        (self.main / 'runs' / 'mine.txt').write_text('keep', encoding='utf-8')
        before = (self.main / '.git' / 'config').read_bytes()
        with self.assertRaisesRegex(runs.RunsError, 'not an empty directory'):
            runs.setup(self.main)
        self.assertEqual((self.main / '.git' / 'config').read_bytes(), before)
        self.assertEqual(self.git('for-each-ref'), '')
        self.assertFalse((self.main / '.gitignore').exists())

if __name__ == '__main__':
    unittest.main()
