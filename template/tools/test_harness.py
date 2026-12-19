"""harness.py status reads state without changing it and never reports an old verification as current."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import harness

ROADMAP = '# Roadmap\n\n## Current State\n\nCurrent Phase: 2\n\n- Phase 2: [plan](active/p2.md)\n\n## Records\n'
PLAN = ('# P2\n\n## Current State\n\nStatus: in progress\nNext Step: cut clips\nBlockers: none\nRoadmap: Phase 2\n\n'
        '## Records\n')


@unittest.skipUnless(shutil.which('git'), 'git not installed')
class StatusTest(unittest.TestCase):
    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.root, capture_output=True, text=True, check=True).stdout.strip()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name, 'repo')
        self.root.mkdir()
        self.git('init', '-q', '-b', 'main')
        for key, value in (('user.name', 'test'), ('user.email', 'test@example.com'), ('core.autocrlf', 'false')):
            self.git('config', key, value)
        self.write('docs/exec-plans/roadmap.md', ROADMAP)
        self.write('docs/exec-plans/active/p2.md', PLAN)
        self.git('add', '.')
        self.git('commit', '-qm', 'phase(1): scaffold')

    def test_reports_plan_changes_and_missing_verification(self):
        self.write('new.txt', 'x')
        self.write('docs/exec-plans/roadmap.md', ROADMAP + '\n')
        data = harness.status(self.root)
        self.assertEqual((data['branch'], data['roadmap']['current_phase']), ('main', 2))
        self.assertEqual((data['plan']['next_step'], data['plan']['blockers']), ('cut clips', 'none'))
        self.assertEqual([data['changes'][k] for k in ('staged', 'unstaged', 'untracked')], [0, 1, 1])
        self.assertEqual(data['verification']['state'], 'none')
        self.assertIn('next_step="cut clips"', harness.render(data))

    def test_verification_is_current_only_for_the_same_content(self):
        harness.record_verification(self.root, harness.fingerprint(self.root), 'pass', [])
        seen = harness.status(self.root)['verification']
        self.assertEqual((seen['state'], seen['result'], seen['product_tests']), ('current', 'pass', 'not configured'))
        for change in (lambda: self.write('new.txt', 'x'), lambda: self.git('add', 'new.txt'),
                       lambda: self.git('commit', '-qm', 'next')):
            change()
            self.assertEqual(harness.status(self.root)['verification']['state'], 'stale')

    def test_unreadable_section_does_not_hide_the_rest(self):
        self.write('docs/exec-plans/roadmap.md', '# Roadmap\n')
        data = harness.status(self.root)
        self.assertEqual(data['roadmap']['state'], 'unknown')
        self.assertEqual(data['plan']['state'], 'active')

    def test_status_changes_nothing(self):
        self.write('docs/exec-plans/roadmap.md', ROADMAP + '\n')
        before = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.root.rglob('*') if p.is_file()}
        harness.status(self.root)
        self.assertEqual({p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.root.rglob('*') if p.is_file()}, before)

    def test_json_output_and_exit_codes(self):
        cwd, output = os.getcwd(), io.StringIO()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.root)
        with contextlib.redirect_stdout(output):
            self.assertEqual(harness.main(['status', '--json']), 0)
        self.assertEqual(json.loads(output.getvalue())['branch'], 'main')
        os.chdir(self.root.parent)
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(harness.main(['status']), 2)


if __name__ == '__main__':
    unittest.main()
