"""Planning skills exist for both hosts, route to their owning policies and never copy policy rules."""
import re
import unittest
from pathlib import Path

import check_docs as docs

ROOT = Path(__file__).resolve().parents[1]
HOSTS = ('.claude/skills', '.agents/skills')
SKILLS = {'goal-plan': ('docs/autonomous-mode.md', 'tools/goal.py'), 'loop-plan': ('docs/loop-mode.md', 'tools/loop.py')}


def skill(host, name):
    return (ROOT / host / name / 'SKILL.md').read_text(encoding='utf-8')


class PlanningSkillTest(unittest.TestCase):
    def test_each_host_has_both_skills_with_matching_names(self):
        for host in HOSTS:
            for name in SKILLS:
                with self.subTest(host=host, skill=name):
                    text = skill(host, name)
                    front = re.match(r'---\nname: (\S+)\ndescription: (.+)\n---\n', text)
                    self.assertIsNotNone(front)
                    self.assertEqual(front[1], name)

    def test_skills_link_policies_and_name_existing_tools(self):
        for host in HOSTS:
            for name, (policy, tool) in SKILLS.items():
                with self.subTest(host=host, skill=name):
                    text = skill(host, name)
                    links = {(ROOT / host / name / target).resolve() for target in re.findall(r'\]\(([^)]+)\)', text)}
                    self.assertIn((ROOT / policy).resolve(), links)
                    self.assertIn((ROOT / 'docs/exec-plans/README.md').resolve(), links)
                    self.assertTrue(all(path.exists() for path in links))
                    self.assertIn('python ' + tool, text)
                    for script in re.findall(r'python (tools/\w+\.py)', text):
                        self.assertTrue((ROOT / script).exists(), script)

    def test_user_owns_plan_and_start(self):
        for host in HOSTS:
            for name in SKILLS:
                with self.subTest(host=host, skill=name):
                    text = skill(host, name)
                    self.assertIn('until the user confirms', text)
                    self.assertIn('Never decide', text)
        for host in HOSTS:
            self.assertIn('explicit word', skill(host, 'loop-plan'))

    def test_skills_do_not_copy_policy_rules(self):
        policy = '\n'.join(docs.current_state(name, (ROOT / name).read_text(encoding='utf-8'))
                           for name in ('docs/autonomous-mode.md', 'docs/loop-mode.md', 'docs/exec-plans/README.md'))
        rules = {' '.join(line.split()).lower() for line in policy.splitlines() if len(line.strip()) >= 60}
        for host in HOSTS:
            for name in SKILLS:
                lines = {' '.join(line.split()).lower() for line in skill(host, name).splitlines()}
                self.assertEqual(rules & lines, set(), (host, name))


if __name__ == '__main__':
    unittest.main()
