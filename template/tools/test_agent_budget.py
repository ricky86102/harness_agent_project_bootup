"""Model routing regression tests: step budgets, repeat warnings, agent definitions."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import agent_budget as budget

ROOT = Path(__file__).resolve().parents[1]
CONFIG = budget.load_config()

def fresh():
    return budget.load_state(Path('missing-state-file.json'))

class BudgetTest(unittest.TestCase):
    def call(self, state, tool='Bash', agent='implementer-sonnet', **tool_input):
        """One allowed call; return the warnings shown after it."""
        tool_input = tool_input or {'command': f'echo {state["calls"]}'}
        self.assertIsNone(budget.pre_step(state, agent, tool, tool_input, CONFIG))
        return ' '.join(budget.post_step(state, agent, CONFIG))

    def test_budget_warns_and_only_a_runaway_is_stopped(self):
        state, limit = fresh(), budget.budget_of('implementer-sonnet', CONFIG)
        warnings = [self.call(state) for _ in range(limit * CONFIG['hard_stop'])]
        self.assertEqual(sum('tool calls used' in w for w in warnings), 1)
        self.assertIn('far beyond', budget.pre_step(state, 'implementer-sonnet', 'Read', {'file_path': 'a.py'}, CONFIG))

    def test_edit_and_test_cycles_are_normal_work(self):
        state = fresh()
        for i in range(8):
            self.assertEqual(self.call(state, 'Edit', file_path='a.py', old_string=str(i), new_string='x'), '')
            self.assertNotIn('same call', self.call(state, command='pytest'))
        state = fresh()
        for i in range(5):  # edits made through the shell count as changes too
            self.call(state, command=f'sed -i s/{i}/x/ a.py')
            self.assertNotIn('same call', self.call(state, command='pytest'))

    def test_repeating_a_call_without_a_change_warns(self):
        state, seen = fresh(), []
        for i in range(CONFIG['repeat_limit']):
            seen.append(self.call(state, command='pytest'))
            self.call(state, 'Read', file_path=f'{i}.py')
        self.assertEqual(['same call' in w for w in seen], [False] * (CONFIG['repeat_limit'] - 1) + [True])

    def test_listed_roles_do_not_delegate(self):
        call = ('Agent', {'subagent_type': 'researcher-haiku'}, CONFIG)
        self.assertIn('does not delegate', budget.pre_step(fresh(), 'implementer-sonnet', *call))
        self.assertIsNone(budget.pre_step(fresh(), 'fork', *call))

    def test_unlisted_agents_have_no_budget(self):
        state = fresh()
        state['calls'], state['read_streak'] = 500, 99
        self.assertEqual(self.call(state, agent='fork'), '')

    def test_read_streak_warns_once_and_spares_read_only_roles(self):
        for agent, count in (('implementer-sonnet', 1), ('researcher-haiku', 0)):
            state = fresh()
            state['read_streak'] = CONFIG['read_streak']
            warnings = self.call(state, 'Read', agent, file_path='a') + self.call(state, 'Read', agent, file_path='b')
            self.assertEqual(warnings.count('read-only calls'), count)

class HookProcessTest(unittest.TestCase):
    """Run the hook as Claude Code does: JSON payload on stdin, exit 2 to block."""

    def run_hook(self, mode, payload, state_dir):
        env = dict(os.environ, AGENT_BUDGET_STATE=state_dir)
        return subprocess.run([sys.executable, str(Path(budget.__file__)), mode], input=json.dumps(payload),
                              capture_output=True, text=True, env=env)

    def test_dispatch_is_free_and_a_runaway_subagent_is_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            for agent in ('general-purpose', 'fork', 'some-plugin:reviewer'):
                dispatch = {'tool_name': 'Agent', 'tool_input': {'subagent_type': agent, 'prompt': 'x'}}
                self.assertEqual(self.run_hook('pre', dispatch, tmp).returncode, 0)
            sub = {'session_id': 's1', 'agent_id': 'a1', 'agent_type': 'researcher-haiku', 'tool_name': 'Grep'}
            limit = budget.budget_of('researcher-haiku', CONFIG) * CONFIG['hard_stop']
            codes = [self.run_hook('pre', dict(sub, tool_input={'pattern': f'p{i}'}), tmp).returncode
                     for i in range(limit + 1)]
            self.assertEqual(codes, [0] * limit + [2])

class DefinitionTest(unittest.TestCase):
    def frontmatter(self, name):
        text = (ROOT / '.claude' / 'agents' / f'{name}.md').read_text(encoding='utf-8')
        block = text.split('---')[1]
        return dict(line.split(':', 1) for line in block.strip().splitlines()), text

    def project_tiers(self):
        return {name: limits for name, limits in CONFIG['agents'].items() if 'models' not in limits}

    def test_every_tier_has_a_matching_definition(self):
        self.assertTrue({'loop-planner', 'loop-reviewer'} <= self.project_tiers().keys())
        for name, limits in self.project_tiers().items():
            meta, text = self.frontmatter(name)
            self.assertEqual(meta['name'].strip(), name)
            self.assertGreater(int(meta['maxTurns']), limits['tool_calls'] * CONFIG['hard_stop'],
                               'the hook stops a runaway first, so the agent can still report')
            if name in ('loop-planner', 'loop-reviewer'):
                self.assertTrue(limits.get('read_only'))
                self.assertEqual(meta['effort'].strip(), 'high')
                fields = ('candidate', 'rationale') if name == 'loop-planner' else ('verdict', 'issues', 'task', 'problem', 'fix')
                for field in fields:
                    self.assertIn(field, text)
            else:
                self.assertIn('Status:', text)

    def test_builtin_entries_have_no_project_definition(self):
        for name, limits in CONFIG['agents'].items():
            if 'models' in limits:
                self.assertFalse((ROOT / '.claude' / 'agents' / f'{name}.md').exists(), name)
                self.assertTrue(set(limits['models']) <= {'haiku', 'sonnet', 'opus'}, name)

    def test_read_only_tier_has_no_write_tools(self):
        for name, limits in self.project_tiers().items():
            if limits.get('read_only'):
                tools = {t.strip() for t in self.frontmatter(name)[0]['tools'].split(',')}
                self.assertFalse(tools & (budget.WRITE_TOOLS | {'Bash', 'PowerShell', 'Agent'}), name)

    def test_policy_holds_no_threshold_numbers(self):
        for path in ('docs/model-routing.md', 'docs/hosts/claude.md', 'docs/hosts/codex.md'):
            policy = (ROOT / path).read_text(encoding='utf-8')
            self.assertIsNone(re.search(r'\b\d+\s*(?:%|tool calls|times)', policy),
                              f'{path}: thresholds belong in agent-budgets.json')

if __name__ == '__main__':
    unittest.main()
