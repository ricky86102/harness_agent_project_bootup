"""Skills exist for both hosts; planning skills route to their owning policies and never copy policy rules."""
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

    def test_doc_review_leaves_outcomes_to_the_policy(self):
        for host in HOSTS:
            with self.subTest(host=host):
                text = skill(host, 'doc-review')
                self.assertIn('python tools/doc_review.py', text)
                self.assertIn('../../../docs/documentation-policy.md', text)
                self.assertNotRegex(text, r'rerun until')
        policy = docs.current_state('docs/documentation-policy.md',
                                    (ROOT / 'docs/documentation-policy.md').read_text(encoding='utf-8'))
        source = (ROOT / 'tools/doc_review.py').read_text(encoding='utf-8')
        for outcome in ('pass', 'already approved', 'no document changes', 'reviewer unavailable'):
            self.assertIn(f'`{outcome}`', policy)
            self.assertIn(outcome, source)

    def test_handoff_is_the_same_for_both_hosts_and_grants_nothing(self):
        texts = [skill(host, 'handoff') for host in HOSTS]
        self.assertEqual(texts[0], texts[1])
        for part in ('name: handoff', 'git status --short --branch', 'grants no approval', 'Pick Up'):
            self.assertIn(part, texts[0])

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
