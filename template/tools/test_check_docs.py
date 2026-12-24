"""Documentation guard regression tests."""
import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import check_docs as docs

class DocsRegressionTest(unittest.TestCase):
    def test_link_destination(self):
        self.assertEqual(docs.link_destination("docs/sub/a.md", "../b.md"), "docs/b.md")
        self.assertIsNone(docs.link_destination("docs/a.md", "http://example.com"))

    def test_headings_parsing(self):
        sample = "# Title\n\n## Current State\n\nFact.\n\n## Records\n\n### 2026-09-28 Title\n\nLog.\n"
        state, entries, _ = docs.parse_document("test.md", sample)
        self.assertEqual(state, "Fact.")
        self.assertEqual(len(entries), 1)

class RequiredReadingTest(unittest.TestCase):
    FULL = {name: "a" * limit for name, limit in docs.LIMITS.items()}
    PLAN = "# P\n\n## Current State\n\nStatus: x\n\n## Records\n\n### 2026-09-28 Log\n\n" + "- done\n" * 2000

    def test_active_plan_records_are_not_required_reading(self):
        texts = {**self.FULL, docs.ACTIVE_DIR + "p.md": self.PLAN}
        self.assertEqual(docs.required_reading(texts), sum(docs.LIMITS.values()) + self.PLAN.index("## Records"))
        self.assertLessEqual(docs.required_reading(texts), docs.REQUIRED_LIMIT)

    def test_active_plan_current_state_still_counts(self):
        plan = self.PLAN.replace("Status: x", "Status: " + "x" * 4000)
        texts = {**self.FULL, docs.ACTIVE_DIR + "p.md": plan}
        self.assertGreater(docs.required_reading(texts), docs.REQUIRED_LIMIT)

    def test_plan_without_records_heading_counts_whole(self):
        plan = "# P\n\nall of it\n"
        self.assertEqual(docs.required_reading({docs.ACTIVE_DIR + "p.md": plan}), len(plan))

    def test_records_heading_inside_code_does_not_cut(self):
        plan = "# P\n\n## Current State\n\n```\n## Records\n```\n\n" + "x" * 50 + "\n\n## Records\n"
        self.assertEqual(docs.required_reading({docs.ACTIVE_DIR + "p.md": plan}), plan.rindex("## Records"))

    def test_other_documents_do_not_count(self):
        self.assertEqual(docs.required_reading({"docs/exec-plans/roadmap.md": "x" * 9000}), 0)

class PlanningRulesTest(unittest.TestCase):
    ROADMAP = "# Roadmap\n\n## Current State\n\nCurrent Phase: 2\n\n- Phase 2: active, [plan](active/p2.md)\n\n## Records\n"
    PLAN = "# P2\n\n## Current State\n\nStatus: x\nNext Step: y\nBlockers: none\nRoadmap: Phase 2\n\n## Records\n"

    def texts(self, **extra):
        texts = {docs.ROADMAP: self.ROADMAP, docs.ACTIVE_DIR + "p2.md": self.PLAN}
        texts.update(extra)
        return texts

    def test_valid_plan_passes(self):
        self.assertEqual(docs.check_planning(self.texts()), [])

    def test_no_active_plan_is_allowed(self):
        self.assertEqual(docs.check_planning({docs.ROADMAP: "# R\n\n## Current State\n\nCurrent Phase: 1\n\n- Phase 1\n\n## Records\n"}), [])

    def test_missing_roadmap(self):
        errors = docs.check_planning({docs.ACTIVE_DIR + "p2.md": self.PLAN})
        self.assertIn("roadmap missing", errors[0])

    def test_two_active_plans(self):
        errors = docs.check_planning(self.texts(**{docs.ACTIVE_DIR + "p3.md": self.PLAN}))
        self.assertTrue(any("at most one active plan" in e for e in errors))

    def test_missing_roadmap_line(self):
        plan = self.PLAN.replace("Roadmap: Phase 2\n", "")
        errors = docs.check_planning(self.texts(**{docs.ACTIVE_DIR + "p2.md": plan}))
        self.assertTrue(any('Roadmap: Phase <N>' in e for e in errors))

    def test_phase_not_in_roadmap(self):
        plan = self.PLAN.replace("Phase 2", "Phase 7")
        errors = docs.check_planning(self.texts(**{docs.ACTIVE_DIR + "p2.md": plan}))
        self.assertTrue(any("Phase 7 is not listed" in e for e in errors))

    def test_roadmap_must_link_active_plan(self):
        roadmap = self.ROADMAP.replace("[plan](active/p2.md)", "plan")
        errors = docs.check_planning(self.texts(**{docs.ROADMAP: roadmap}))
        self.assertTrue(any("must link to the active plan" in e for e in errors))

    def test_nested_files_count_as_active_plans(self):
        self.assertEqual(docs.active_plans({docs.ACTIVE_DIR + "sub/x.md": "", docs.ACTIVE_DIR + "a.md": ""}),
                         [docs.ACTIVE_DIR + "a.md", docs.ACTIVE_DIR + "sub/x.md"])

    def test_nested_plans_cannot_bypass_limit(self):
        texts = {docs.ROADMAP: self.ROADMAP, docs.ACTIVE_DIR + "a/p.md": self.PLAN, docs.ACTIVE_DIR + "b/p.md": self.PLAN}
        errors = docs.check_planning(texts)
        self.assertTrue(any("at most one active plan" in e for e in errors))

    def test_phase_only_in_records_fails(self):
        roadmap = ("# Roadmap\n\n## Current State\n\n- Phase 1: done\n\n## Records\n\n"
                   "### 2026-09-28 Old\n\n- Phase 2: active, [plan](active/p2.md)\n")
        errors = docs.check_planning(self.texts(**{docs.ROADMAP: roadmap}))
        self.assertTrue(any("must link to the active plan" in e for e in errors))
        self.assertTrue(any("Phase 2 is not listed" in e for e in errors))

    def test_roadmap_line_only_in_plan_records_fails(self):
        plan = self.PLAN.replace("Roadmap: Phase 2\n", "") + "\n### 2026-09-28 Old\n\nRoadmap: Phase 2\n"
        errors = docs.check_planning(self.texts(**{docs.ACTIVE_DIR + "p2.md": plan}))
        self.assertTrue(any('Roadmap: Phase <N>' in e for e in errors))

    def test_phase_line_must_link_plan(self):
        roadmap = self.ROADMAP.replace("- Phase 2: active, [plan](active/p2.md)",
                                       "- Phase 1: done, [plan](active/p2.md)\n- Phase 2: active")
        errors = docs.check_planning(self.texts(**{docs.ROADMAP: roadmap}))
        self.assertTrue(any("Phase 2 line must link" in e for e in errors))

    def test_completed_phase_cannot_hold_active_plan(self):
        roadmap = self.ROADMAP.replace("Current Phase: 2", "Current Phase: 3").replace(
            "Phase 2: active", "Phase 2: complete")
        errors = docs.check_planning(self.texts(**{docs.ROADMAP: roadmap}))
        self.assertTrue(any("not the roadmap Current Phase 3" in e for e in errors))

    def test_missing_current_phase_marker(self):
        roadmap = self.ROADMAP.replace("Current Phase: 2\n\n", "")
        errors = docs.check_planning(self.texts(**{docs.ROADMAP: roadmap}))
        self.assertTrue(any('Current Phase: <N>' in e for e in errors))

    def test_phase_marker_is_checked_without_an_active_plan(self):
        marker = "Current Phase: 2\n"
        self.assertEqual(docs.check_planning({docs.ROADMAP: self.ROADMAP}), [])
        for text in ("", "Current Phase: upcoming\n", marker * 2):
            with self.subTest(marker=text):
                errors = docs.check_planning({docs.ROADMAP: self.ROADMAP.replace(marker, text)})
                self.assertTrue(any('Current Phase: <N>' in e for e in errors))
        fenced = "```text\n" + marker + "```\n"
        self.assertEqual(docs.current_phase(self.ROADMAP.replace(marker, marker + fenced)), 2)
        self.assertIsNone(docs.current_phase(self.ROADMAP.replace(marker, fenced)))
        in_records = self.ROADMAP.replace(marker, "") + "\n### 2026-01-01 Old\n\nCurrent Phase: 2\n"
        self.assertIsNone(docs.current_phase(in_records))

    def test_malformed_roadmap_fails_closed(self):
        roadmap = self.ROADMAP + "loose text without a record heading\n"
        errors = docs.check_planning(self.texts(**{docs.ROADMAP: roadmap}))
        self.assertTrue(any("must link to the active plan" in e for e in errors))

class WritingRulesTest(unittest.TestCase):
    def test_terse_document_passes(self):
        self.assertEqual(docs.check_writing({"docs/a.md": "# A\n\n- Run `python x.py`.\n"}), [])

    def test_style_is_advice_and_never_an_error(self):
        with patch.object(docs, "check_writing", return_value=["docs/a.md:3: style"] * 25), \
                patch.object(docs, "Snapshot"), patch.object(docs, "check_docs", return_value=[]), \
                patch("sys.argv", ["check_docs.py"]), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(docs.main(), 0)
        self.assertIn("[warning] docs/a.md:3: style", output.getvalue())
        self.assertIn("5 more style warnings", output.getvalue())

    def test_long_line_is_reported(self):
        errors = docs.check_writing({"docs/a.md": "# A\n\n" + "word " * 50 + "\n"})
        self.assertTrue(any("docs/a.md:3:" in e and "one fact per line" in e for e in errors))

    def test_code_block_is_exempt(self):
        text = "# A\n\n```text\n" + "x" * 300 + "\nPlease note this.\n```\n"
        self.assertEqual(docs.check_writing({"docs/a.md": text}), [])

    def test_filler_is_reported_unless_inline_code(self):
        errors = docs.check_writing({"AGENTS.md": "# A\n\nPlease note that tests run first.\n"})
        self.assertTrue(any('filler phrase' in e for e in errors))
        self.assertEqual(docs.check_writing({"AGENTS.md": "- Avoid `in order to`.\n"}), [])

    def test_repeated_rule_across_documents_is_reported(self):
        rule = "- Phase work happens only in a phase worktree and reaches the main branch through a squash merge.\n"
        errors = docs.check_writing({"AGENTS.md": rule, "docs/work-modes.md": rule})
        self.assertTrue(any("repeats" in e for e in errors))
        self.assertEqual(docs.check_writing({"docs/a.md": rule + rule}), [])

    def test_archive_is_exempt(self):
        self.assertEqual(docs.check_writing({"docs/archive/a.md": "Please note " + "x" * 300}), [])

    def test_state_limit_depends_on_document_role(self):
        snapshot = type("S", (), {"texts": {}, "exists": lambda self, name: True})()
        cases = [(docs.POLICIES[0], 7500, True), (docs.POLICIES[0], 8500, False),
                 (docs.ACTIVE_DIR + "p.md", 2500, True), (docs.ACTIVE_DIR + "p.md", 3500, False),
                 ("docs/other.md", 1900, True), ("docs/other.md", 2500, False)]
        for name, size, ok in cases:
            state = ("- fact\n" * (size // 7 + 1))[:size].rstrip()
            snapshot.texts = {name: "# P\n\n## Current State\n\n" + state + "\n\n## Records\n"}
            errors = [e for e in docs.check_snapshot(snapshot) if e.startswith(name + ": current state")]
            self.assertEqual(not errors, ok, (name, size))

class RoutingRulesTest(unittest.TestCase):
    AGENTS = "".join(f"[p]({p})\n" for p in docs.POLICIES)

    def texts(self, agents=None, skip=None):
        texts = {p: "" for p in docs.POLICIES if p != skip}
        texts["AGENTS.md"] = self.AGENTS if agents is None else agents
        return texts

    def test_all_policies_routed(self):
        self.assertEqual(docs.check_routes(self.texts()), [])

    def test_missing_route(self):
        agents = self.AGENTS.replace("[p](docs/autonomous-mode.md)\n", "")
        errors = docs.check_routes(self.texts(agents=agents))
        self.assertTrue(any("must route to docs/autonomous-mode.md" in e for e in errors))

    def test_missing_policy_file(self):
        errors = docs.check_routes(self.texts(skip="docs/documentation-policy.md"))
        self.assertTrue(any("docs/documentation-policy.md: required policy document missing" in e for e in errors))

    def host_texts(self):
        texts = self.texts()
        hosts = [p for p in docs.POLICIES if p.startswith('docs/hosts/') and p != docs.HOST_INDEX]
        for host in hosts:
            texts['AGENTS.md'] = texts['AGENTS.md'].replace(f'[p]({host})\n', '')
        links = ''.join(f'[host]({Path(host).name})\n' for host in hosts)
        texts[docs.HOST_INDEX] = '# Hosts\n\n## Current State\n\n' + links + '\n## Records\n'
        return texts

    def test_host_index_routes_policies_without_vendor_links_in_agents(self):
        self.assertEqual(docs.check_routes(self.host_texts()), [])

    def test_unreachable_host_index_cannot_supply_routes(self):
        texts = self.host_texts()
        texts['AGENTS.md'] = texts['AGENTS.md'].replace(f'[p]({docs.HOST_INDEX})\n', '')
        self.assertTrue(any('must route to docs/hosts/codex.md' in e for e in docs.check_routes(texts)))

    def test_host_index_records_cannot_supply_current_routes(self):
        texts = self.host_texts()
        texts[docs.HOST_INDEX] = ('# Hosts\n\n## Current State\n\nNo hosts.\n\n## Records\n\n'
                                 '### 2026-11-16 Old hosts\n\n[Codex](codex.md)\n[Claude](claude.md)\n')
        self.assertTrue(any('must route to docs/hosts/codex.md' in e for e in docs.check_routes(texts)))

    def test_malformed_host_index_fails_closed(self):
        texts = self.host_texts()
        texts[docs.HOST_INDEX] = '[Codex](codex.md)\n[Claude](claude.md)\n'
        self.assertTrue(any('must route to docs/hosts/codex.md' in e for e in docs.check_routes(texts)))

    def test_host_index_cannot_replace_non_host_required_reading(self):
        texts = self.host_texts()
        policy = 'docs/documentation-policy.md'
        texts['AGENTS.md'] = texts['AGENTS.md'].replace(f'[p]({policy})\n', '')
        texts[docs.HOST_INDEX] = texts[docs.HOST_INDEX].replace('## Records', '[docs](../documentation-policy.md)\n\n## Records')
        self.assertTrue(any(f'must route to {policy}' in e for e in docs.check_routes(texts)))

class UngovernedTest(unittest.TestCase):
    def test_listed_product_documents_keep_their_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'docs' / 'api').mkdir(parents=True)
            for name in ('docs/guide.md', 'docs/api/a.md', 'docs/other.md'):
                (root / name).write_text('# Guide\n\n## Usage\n', encoding='utf-8')
            (root / docs.UNGOVERNED).write_text('# kept\ndocs/guide.md\ndocs/api/\n', encoding='utf-8')
            subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
            subprocess.run(['git', 'add', '.'], cwd=root, check=True, capture_output=True)
            for staged in (False, True):
                with self.subTest(staged=staged):
                    self.assertEqual([n for n in docs.Snapshot(root, staged).texts], ['docs/other.md'])

    def test_rotation_never_overwrites_an_exempt_archive(self):
        log = ''.join(f'### 2026-01-{day:02} Log\n\n- done\n\n' for day in range(9, 2, -1))
        with tempfile.TemporaryDirectory() as tmp, patch.object(docs, 'check_snapshot', lambda *_, **__: []):
            root = Path(tmp)
            (root / 'docs' / 'archive').mkdir(parents=True)
            text = '# A\n\n## Current State\n\nFact.\n\n## Records\n\n' + log
            for name in ('docs/a.md', 'docs/0-first.md'):
                (root / name).write_text(text, encoding='utf-8')
            (root / 'docs/archive/a.md').write_text('mine', encoding='utf-8')
            (root / docs.UNGOVERNED).write_text('docs/archive/a.md\n', encoding='utf-8')
            self.assertTrue(docs.rotate_logs(root)[0])
            self.assertEqual((root / 'docs/archive/a.md').read_text(encoding='utf-8'), 'mine')
            self.assertEqual((root / 'docs/0-first.md').read_text(encoding='utf-8'), text)

    def test_only_whole_lines_are_comments(self):
        self.assertEqual(docs.ungoverned('\ufeff# note\n\ndocs/api/#12.md\n'), ('docs/api/#12.md',))

    def test_harness_documents_cannot_be_listed(self):
        class Fake:
            texts, exists = {}, staticmethod(lambda name: True)
        for entry, bad in (('docs/', True), ('docs/exec-plans/active/p.md', True), ('docs/work-modes.md', True),
                           ('AGENTS.md', True), ('docs/api/', False)):
            Fake.ungoverned = (entry,)
            with self.subTest(entry=entry):
                self.assertEqual(any(docs.UNGOVERNED in e for e in docs.check_snapshot(Fake())), bad)

if __name__ == '__main__':
    unittest.main()
