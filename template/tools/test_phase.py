"""phase.py finish merges only after the completed plan's acceptance commands pass."""
import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import phase

PLAN = """# Phase {number}

## Current State

Status: {status}
Next Step: none
Blockers: none
Roadmap: Phase {number}

{acceptance}

## Records
"""
ROADMAP = "# Roadmap\n\n## Current State\n\nCurrent Phase: {number}\n\n## Records\n"
PASS = f'"{Path(sys.executable).as_posix()}" -c "import sys"'
FAIL = f'"{Path(sys.executable).as_posix()}" -c "import sys; sys.exit(3)"'
LITTER = f'"{Path(sys.executable).as_posix()}" -c "open(\'left.txt\', \'w\').close()"'


@unittest.skipUnless(shutil.which('git'), 'git not installed')
class FinishTest(unittest.TestCase):
    def git(self, *args, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd or self.main, capture_output=True, text=True, check=True).stdout.strip()

    def write(self, root, name, text):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.main = Path(self.tmp.name, 'repo')
        self.main.mkdir()
        self.git('init', '-q', '-b', 'main')
        for key, value in (('user.name', 'test'), ('user.email', 'test@example.com'), ('core.autocrlf', 'false'),
                           ('core.hooksPath', (self.main / 'no-hooks').as_posix())):
            self.git('config', key, value)
        self.write(self.main, 'tools/verify.py', '')
        self.write(self.main, phase.ROADMAP, ROADMAP.format(number=2))
        self.git('add', '.')
        self.git('commit', '-qm', 'phase(1): scaffold')
        with contextlib.redirect_stdout(io.StringIO()):
            phase.start('editor', self.main)
        self.work = Path(self.tmp.name, 'repo.worktrees', 'phase-2-editor')

    def fix(self, name, text):
        with contextlib.redirect_stdout(io.StringIO()):
            phase.start('typo', self.main, fix=True)
        work = Path(self.tmp.name, 'repo.worktrees', 'fix-typo')
        self.write(work, name, text)
        self.git('add', '.', cwd=work)
        self.git('commit', '-qm', 'wip', cwd=work)
        with contextlib.redirect_stdout(io.StringIO()):
            phase.finish('correct a typo', self.main, fix=True)
        return work

    def test_fix_lands_beside_an_open_phase_without_a_handoff(self):
        work = self.fix('src/app.py', 'x = 1\n')
        self.assertEqual(self.git('log', '-1', '--format=%s', 'main'), 'fix: correct a typo')
        self.assertFalse(work.exists())
        self.assertTrue(self.work.is_dir())

    def test_fix_cannot_change_direction_rules_or_invariants(self):
        with self.assertRaisesRegex(phase.PhaseError, 'a fix must not change ARCHITECTURE.md'):
            self.fix('ARCHITECTURE.md', 'new\n')
        self.assertEqual(self.git('log', '--format=%s', 'main'), 'phase(1): scaffold')

    def test_start_without_a_committed_roadmap_says_what_to_do(self):
        self.git('rm', '-q', phase.ROADMAP)
        self.git('commit', '-qm', 'phase(1): drop')
        self.git('worktree', 'remove', str(self.work))
        self.git('branch', '-D', 'phase/2-editor')
        with self.assertRaisesRegex(phase.PhaseError, 'commit the harness scaffold'):
            phase.start('next', self.main)

    def finish(self, acceptance, plan='completed/p2.md', number=2, bom=''):
        """Do the handoff: the finished plan sits in completed/ and the next phase is already active."""
        self.write(self.work, 'docs/exec-plans/' + plan,
                   bom + PLAN.format(number=number, status='complete', acceptance=acceptance))
        self.write(self.work, 'docs/exec-plans/active/p3.md',
                   PLAN.format(number=3, status='ready', acceptance=f'- Acceptance: `{FAIL}`'))
        self.write(self.work, phase.ROADMAP, ROADMAP.format(number=3))
        self.git('add', '.', cwd=self.work)
        self.git('commit', '-qm', 'handoff', cwd=self.work)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            phase.finish('ship editor', self.main)
        return output.getvalue()

    def refused(self, pattern, *args, **kwargs):
        with self.assertRaisesRegex(phase.PhaseError, pattern):
            self.finish(*args, **kwargs)
        self.assertEqual(self.git('log', '--format=%s', 'main'), 'phase(1): scaffold')
        self.assertTrue(self.work.is_dir())

    def test_runs_the_completed_plan_and_not_the_next_one(self):
        output = self.finish(f'- Acceptance: `{PASS}`')
        self.assertIn('--> acceptance: ' + PASS, output)
        self.assertNotIn(FAIL, output)
        self.assertEqual(self.git('log', '-1', '--format=%s', 'main'), 'phase(2): ship editor')
        self.assertFalse(self.work.exists())

    def test_failed_acceptance_merges_nothing(self):
        self.refused('acceptance command failed', f'- Acceptance: `{PASS}`\n- Acceptance: `{FAIL}`')

    def test_acceptance_that_changes_the_worktree_merges_nothing(self):
        self.refused('changed during verification', f'- Acceptance: `{LITTER}`')

    def test_handoff_without_the_finished_plan_is_refused(self):
        self.refused('expected one plan', f'- Acceptance: `{PASS}`', plan='completed/old.md', number=1)

    def test_handoff_cannot_lose_a_planned_command(self):
        self.write(self.work, 'docs/exec-plans/active/p2.md',
                   PLAN.format(number=2, status='ready', acceptance=f'- Acceptance: `{FAIL}`'))
        self.git('add', '.', cwd=self.work)
        self.git('commit', '-qm', 'plan', cwd=self.work)
        (self.work / 'docs/exec-plans/active/p2.md').unlink()
        self.refused('lost acceptance commands', f'- Acceptance: `{PASS}`')

    def test_handoff_cannot_lose_a_command_planned_on_main(self):
        self.write(self.main, 'docs/exec-plans/active/p2.md',
                   PLAN.format(number=2, status='ready', acceptance=f'- Acceptance: `{FAIL}`'))
        self.git('add', '.')
        self.git('commit', '-qm', 'phase(1): plan')
        self.git('merge', '-q', 'main', cwd=self.work)
        (self.work / 'docs/exec-plans/active/p2.md').unlink()
        with self.assertRaisesRegex(phase.PhaseError, 'lost acceptance commands'):
            self.finish(f'- Acceptance: `{PASS}`')

    def test_switching_the_main_worktree_during_acceptance_merges_nothing(self):
        real = phase.run_acceptance

        def switched(*args):
            real(*args)
            self.git('switch', '-q', '-c', 'other')
        with patch.object(phase, 'run_acceptance', switched), \
                self.assertRaisesRegex(phase.PhaseError, 'changed during verification'):
            self.finish(f'- Acceptance: `{PASS}`')
        self.assertTrue(self.work.is_dir())

    def test_main_moving_during_acceptance_merges_nothing(self):
        real = phase.run_acceptance

        def moved(*args):
            real(*args)
            self.git('commit', '-q', '--allow-empty', '-m', 'phase(1): late')
        with patch.object(phase, 'run_acceptance', moved), \
                self.assertRaisesRegex(phase.PhaseError, 'changed during verification'):
            self.finish(f'- Acceptance: `{PASS}`')
        self.assertEqual(self.git('log', '-1', '--format=%s', 'main'), 'phase(1): late')

    def test_plan_with_a_byte_order_mark_is_found(self):
        self.assertIn('--> acceptance: ', self.finish(f'- Acceptance: `{PASS}`', bom='\ufeff'))

    def test_plan_without_commands_merges_with_a_notice(self):
        output = self.finish('- Acceptance: the user accepts the layout')
        self.assertIn('acceptance rests on the evidence', output)
        self.assertIn('manual criterion, not checked here: the user accepts the layout', output)


if __name__ == '__main__':
    unittest.main()
