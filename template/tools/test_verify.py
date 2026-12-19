"""verify.py never claims more than it ran."""
import contextlib
import io
import unittest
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

    def test_failing_check_stops_with_its_exit_code(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as caught:
            verify.run_command([verify.sys.executable, '-c', 'import sys; sys.exit(3)'], 'Unit tests')
        self.assertEqual(caught.exception.code, 3)


if __name__ == '__main__':
    unittest.main()
