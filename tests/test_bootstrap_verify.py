"""Verify the generated harness with its real filenames and entrypoint."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BOOTSTRAP = Path(__file__).resolve().parents[1] / 'bootstrap_harness.py'


class BootstrapVerifyTest(unittest.TestCase):
    def run_script(self, script, cwd):
        return subprocess.run([sys.executable, str(script)], cwd=cwd, capture_output=True, text=True,
                              encoding='utf-8', errors='replace')

    def test_generated_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_script(BOOTSTRAP, tmp)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn('--> [Running]', result.stdout)  # bootstrap only scaffolds
            result = self.run_script('tools/verify.py', tmp)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('[SUCCESS] Harness checks passed.', result.stdout)
            self.assertIn('Product tests: not configured', result.stdout)
            self.assertNotIn('Product tests passed', result.stdout)


if __name__ == '__main__':
    unittest.main()
