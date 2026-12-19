"""The /goal condition is built only from a ready active plan's Current State."""
import unittest

import check_docs as docs
import goal

ROADMAP = "# Roadmap\n\n## Current State\n\nCurrent Phase: 2\n\n- Phase 2: active, [plan](active/p2.md)\n\n## Records\n"
STATE = ("Status: ready\nNext Step: task 1\nBlockers: none\nRoadmap: Phase 2\n\n"
         "- Acceptance: `python -m unittest tests.test_cut` exits 0\n- Attempt Budget: 4\n")


def texts(state=STATE, records=''):
    return {docs.ROADMAP: ROADMAP, docs.ACTIVE_DIR + 'p2.md': f'# P2\n\n## Current State\n\n{state}\n## Records\n{records}'}


class GoalTest(unittest.TestCase):
    def test_condition_names_commands_budget_and_rules(self):
        line = goal.build(texts(), turns=12)
        self.assertTrue(line.startswith('/goal Phase 2 plan docs/exec-plans/active/p2.md is complete'))
        for part in ('`python -m unittest tests.test_cut`', '`python tools/verify.py`', 'docs/autonomous-mode.md',
                     'LOOP heartbeat', '4 distinct approaches', 'after 12 turns', 'AGENTS.md'):
            self.assertIn(part, line)

    def test_defaults_and_no_duplicate_verify(self):
        state = STATE.replace('- Attempt Budget: 4\n', '').replace('tests.test_cut', 'tools/verify.py')
        line = goal.build(texts(state))
        self.assertEqual(line.count('python tools/verify.py'), 1)
        self.assertIn('3 distinct approaches', line)
        self.assertIn(f'after {goal.DEFAULT_TURNS} turns', line)

    def test_refuses_plans_not_ready_for_an_unattended_run(self):
        cases = [
            (STATE.replace('Status: ready', 'Status: awaiting user'), 'awaiting user'),
            (STATE.replace('Blockers: none', 'Blockers: need API key'), 'blockers'),
            (STATE.replace('- Acceptance: `python -m unittest tests.test_cut` exits 0\n', ''), 'Acceptance'),
            (STATE.replace('Attempt Budget: 4', 'Attempt Budget: many'), 'positive integer'),
        ]
        for state, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(goal.GoalError, error):
                goal.build(texts(state))

    def test_acceptance_lines_are_never_guessed_or_skipped(self):
        self.assertEqual(goal.acceptance_commands('- Acceptance: `a b` exits 0\n- Acceptance: the user approves\n'
                                                  '```text\nAcceptance: `example`\n```\n'), ['a b'])
        for line in ('Acceptance: `python check.py` returns `OK`', 'Acceptance: `python check.py', 'Acceptance: ` `',
                     'Acceptance: do not run `python obsolete.py`'):
            with self.subTest(line=line), self.assertRaisesRegex(goal.GoalError, 'exactly one command'):
                goal.acceptance_commands(line)

    def test_records_cannot_supply_acceptance(self):
        state = STATE.replace('- Acceptance: `python -m unittest tests.test_cut` exits 0\n', '')
        with self.assertRaisesRegex(goal.GoalError, 'Acceptance'):
            goal.build(texts(state, '\n### 2026-12-01 old\n\nAcceptance: `true`\n'))

    def test_refuses_without_plan_with_ledger_or_broken_planning(self):
        with self.assertRaisesRegex(goal.GoalError, 'no active plan'):
            goal.build({docs.ROADMAP: "# R\n\n## Current State\n\nCurrent Phase: 2\n\n- Phase 2\n\n## Records\n"})
        with self.assertRaisesRegex(goal.GoalError, 'loop'):
            goal.build(texts(), has_ledger=True)
        with self.assertRaisesRegex(goal.GoalError, 'Current Phase 2'):
            goal.build(texts(STATE.replace('Phase 2', 'Phase 3')))


if __name__ == '__main__':
    unittest.main()
