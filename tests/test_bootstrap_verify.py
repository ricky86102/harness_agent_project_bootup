"""Verify the generated harness with its real filenames and entrypoint."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BOOTSTRAP = Path(__file__).resolve().parents[1] / 'bootstrap_harness.py'


class BootstrapVerifyTest(unittest.TestCase):
    def test_generated_verify(self):
        # bootstrap invokes the generated python tools/verify.py and propagates its exit code.
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(BOOTSTRAP)], cwd=tmp,
                                    capture_output=True, text=True, encoding='utf-8', errors='replace')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('[SUCCESS] Harness checks passed.', result.stdout)
            self.assertIn('Product tests: not configured', result.stdout)
            self.assertNotIn('Product tests passed', result.stdout)


if __name__ == '__main__':
    unittest.main()
