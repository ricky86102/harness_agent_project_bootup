"""Exercise complete planning rounds with scripted replies and no host processes."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import loop
import loop_planning as planning
from test_check_loop_plan import APPROVAL, LEDGER, PLAN, PLAN_TEXT, ledger

PASS = {'verdict': 'pass', 'issues': []}
FAIL = {'verdict': 'fail', 'issues': [{'task': 'one', 'problem': 'too broad', 'fix': 'limit the glob'}]}
PRIVATE = 'private planner rationale 1735'


def draft(candidate=None):
    return {'candidate': json.dumps(ledger() if candidate is None else candidate), 'rationale': PRIVATE}


class PlanningTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.phase = Path(tmp.name) / 'phase'
        self.root = Path(tmp.name) / 'common/harness-loop'
        target = self.phase / LEDGER
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps(dict(ledger(), tasks=[])))
        (self.phase / PLAN).write_bytes(PLAN_TEXT.encode('utf-8'))
        self.start_files = sorted(self.phase.rglob('*'))
        records = SimpleNamespace(root=self.root, phase=self.phase, branch='phase/2-test', control=self.root / 'branch')
        self.enterContext(patch.object(planning, 'PhaseRecords', return_value=records))
        self.host = self.enterContext(patch.object(planning, 'HostAdapter')).return_value
        def call(method, args, flag, timeout):
            self.assertEqual(method, self.host.launch)
            if args[0] == 'loop-reviewer':
                self.assertEqual(list(self.root.rglob('rationale.txt')), [])
            return method(*args)
        self.enterContext(patch.object(planning, 'supervised', side_effect=call))
        self.commit = self.enterContext(patch.object(planning, 'git', return_value=''))

    def invoke(self, replies, *, success=True):
        self.host.launch.side_effect = replies
        with redirect_stdout(io.StringIO()) as stdout:
            code = loop.main(['plan', '--phase', str(self.phase)])
        self.assertEqual(code, 0 if success else 1)
        lines = stdout.getvalue().splitlines()
        path = Path(lines[0])
        self.assertEqual(path.parents[2], self.root / 'plans')
        self.assertEqual(self.start_files, sorted(self.phase.rglob('*')))
        for call in self.host.launch.call_args_list:
            role, model, effort, prompt, cwd, timeout = call.args
            sections = json.loads(prompt)
            self.assertEqual((effort, cwd, timeout), ('high', self.phase, 45 * 60))
            self.assertEqual(sections['phase_plan'], PLAN_TEXT)
            if role == 'loop-reviewer':
                self.assertEqual(model, 'sonnet')
                self.assertEqual(set(sections), {'phase_plan', 'candidate'})
                self.assertNotIn(PRIVATE, prompt)
            else:
                self.assertEqual((role, model), ('loop-planner', 'opus'))
        return path, lines[1:]

    def test_round_one_pass_artifacts_and_adopt_without_approval(self):
        path, issues = self.invoke([draft(), PASS])
        self.assertEqual(issues, [])
        self.assertEqual(path.parent.name, 'round-1')
        self.assertEqual(json.loads(path.read_bytes()), ledger())
        self.assertEqual(path.with_name('rationale.txt').read_text(), PRIVATE)
        self.assertEqual(json.loads(path.with_name('review.json').read_bytes())['verdict'], 'pass')
        with redirect_stdout(io.StringIO()):
            self.assertEqual(loop.main(['adopt', path.parents[1].name, '--phase', str(self.phase)]), 0)
        self.assertEqual((self.phase / LEDGER).read_bytes(), path.read_bytes())
        self.assertFalse((self.phase / APPROVAL).exists())
        self.commit.assert_called_with('commit', '--only', '--allow-empty', '-m', 'loop: adopt ledger', '--', LEDGER,
                                       cwd=self.phase)

    def test_validation_error_returns_to_planner_without_review(self):
        bad = ledger()
        bad['tasks'][0]['accept'] = ''
        path, _ = self.invoke([draft(bad), draft(), PASS])
        calls = self.host.launch.call_args_list
        self.assertEqual([c.args[0] for c in calls], ['loop-planner', 'loop-planner', 'loop-reviewer'])
        second = json.loads(calls[1].args[3])
        self.assertIn('accept', second['feedback'][0])
        self.assertEqual(second['previous_candidate'], bad)
        first = path.parents[1] / 'round-1/review.json'
        self.assertFalse(json.loads(first.read_bytes())['reviewed'])
        with self.assertRaisesRegex(loop.LoopError, 'exact reviewed revision'):
            planning.adopt(self.phase, path.parents[1].name, 1)

    def test_failed_review_then_pass_and_round_selection(self):
        old = ledger()
        old['tasks'][0]['files'] = ['**']
        path, _ = self.invoke([draft(old), FAIL, draft(), PASS])
        self.assertEqual(path.parent.name, 'round-2')
        second = json.loads(self.host.launch.call_args_list[2].args[3])
        self.assertIn('limit the glob', second['feedback'][0])
        self.assertEqual(second['previous_candidate'], old)
        plan_id = path.parents[1].name
        with redirect_stdout(io.StringIO()):
            self.assertEqual(loop.main(['adopt', plan_id, '--round', '1', '--phase', str(self.phase)]), 0)
        self.assertEqual(json.loads((self.phase / LEDGER).read_bytes()), old)
        path.write_bytes(path.read_bytes() + b' ')
        with self.assertRaisesRegex(loop.LoopError, 'exact reviewed revision'):
            planning.adopt(self.phase, plan_id)

    def test_three_failed_rounds_print_final_path_and_unresolved_issues(self):
        path, issues = self.invoke([draft(), FAIL] * 3, success=False)
        self.assertEqual(path.parent.name, 'round-3')
        self.assertEqual(self.host.launch.call_count, 6)
        self.assertEqual(issues, ['one: too broad (fix: limit the glob)'])

    def test_invalid_review_does_not_mark_a_candidate_reviewed(self):
        path, issues = self.invoke([draft(), {'verdict': 'pass', 'issues': [{}]}] * 3, success=False)
        self.assertIn('review requires', issues[0])
        with self.assertRaisesRegex(loop.LoopError, 'exact reviewed revision'):
            planning.adopt(self.phase, path.parents[1].name)

    def test_unavailable_reviewer_stops_with_the_candidate_and_reason(self):
        self.host.launch.side_effect = [draft(), loop.HostUnavailable('host unavailable: sonnet')]
        with self.assertRaisesRegex(loop.HostUnavailable, 'candidate.json.*host unavailable'):
            planning.plan(self.phase)
        review, = self.root.rglob('review.json')
        self.assertFalse(json.loads(review.read_bytes())['reviewed'])
        self.assertEqual(review.with_name('rationale.txt').read_text(), PRIVATE)


if __name__ == '__main__':
    unittest.main()
