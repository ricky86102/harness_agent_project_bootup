"""verify.py never claims more than it ran."""
import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import verify


class VerifyTest(unittest.TestCase):
    def run_main(self, checks):
        output, ran = io.StringIO(), []
        with patch.object(verify, 'PRODUCT_CHECKS', checks), contextlib.redirect_stdout(output), \
                patch.object(verify, 'run_command', lambda cmd, name: ran.append(name)):
            verify.run_checks()
        return output.getvalue(), ran

    def test_missing_product_tests_are_reported(self):
        output, _ = self.run_main([])
        self.assertIn('Product tests: not configured', output)
        self.assertNotIn('Product tests passed', output)

    def test_configured_product_tests_run_and_are_named(self):
        output, ran = self.run_main([(['pytest'], 'Unit tests')])
        self.assertEqual(ran[-1], 'Unit tests')
        self.assertIn('Product tests passed: Unit tests.', output)
        self.assertNotIn('not configured', output)

    def test_skipped_harness_tests_are_reported(self):
        output = io.StringIO()
        with patch.object(verify, 'run_command') as run, contextlib.redirect_stdout(output):
            verify.run_checks(harness_tests=False)
        self.assertNotIn('Harness regression tests', [call.args[1] for call in run.call_args_list])
        self.assertIn('Harness regression tests: skipped', output.getvalue())

    def test_harness_tests_depend_on_harness_changes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(verify, 'ROOT', Path(tmp)):
            def git(*args):
                subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args], cwd=tmp, check=True,
                               capture_output=True)

            def write(name, text):
                path = Path(tmp, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding='utf-8')
            git('init', '-q', '-b', 'main')
            write('tools/phase.py', 'x = 1\n')
            self.assertTrue(verify.harness_changed())  # nothing accepted yet
            git('add', '.')
            git('commit', '-qm', 'scaffold')
            git('switch', '-qc', 'phase/2-x')
            for name in ('src/app.py', 'tools/export.py', 'docs/exec-plans/active/p.md', 'AGENTS.md'):
                write(name, 'x\n')
            self.assertFalse(verify.harness_changed())
            write('tools/test_new.py', 'x\n')
            self.assertTrue(verify.harness_changed())
            Path(tmp, 'tools/test_new.py').unlink()
            write('tools/phase.py', 'x = 2\n')
            git('commit', '-qam', 'change the harness')
            self.assertTrue(verify.harness_changed())

    def test_failing_check_stops_with_its_exit_code(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as caught:
            verify.run_command([verify.sys.executable, '-c', 'import sys; sys.exit(3)'], 'Unit tests')
        self.assertEqual(caught.exception.code, 3)


if __name__ == '__main__':
    unittest.main()
