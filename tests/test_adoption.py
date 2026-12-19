"""Installing into a repository with history: previewed, refused before the first write, and able to reach a first phase."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bootstrap_harness as bootstrap  # noqa: E402

REVIEWERS = ('claude', 'codex')
PLAN = ('# Phase {n}\n\n## Current State\n\nStatus: {status}\nNext Step: none\nBlockers: none\nRoadmap: Phase {n}\n\n'
        '- Acceptance: `git --version`\n\n## Records\n')


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*') if p.is_file() and p.name != 'index'}


@unittest.skipUnless(shutil.which('git'), 'git not installed')
class AdoptionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name, 'repo')
        self.root.mkdir()
        # No reviewer CLI on PATH: the document review reports an outage instead of calling a model.
        path = [p for p in os.environ['PATH'].split(os.pathsep) if not any(shutil.which(c, path=p) for c in REVIEWERS)]
        self.env = {**os.environ, 'PATH': os.pathsep.join(path)}
        self.run_ok('git', 'init', '-q', '-b', 'main')
        for key, value in (('user.name', 'test'), ('user.email', 'test@example.com'), ('core.autocrlf', 'false')):
            self.run_ok('git', 'config', key, value)
        shutil.rmtree(self.root / '.git' / 'hooks', ignore_errors=True)
        self.write('app.py', 'x = 1\n')
        self.write('docs/quick-start.md', '# Quick start\n\n## Usage\n\nPlease note that this is product text.\n')
        self.run_ok('git', 'add', '.')
        self.run_ok('git', 'commit', '-qm', 'old history')

    def write(self, name, text, root=None):
        path = (root or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')

    def run_any(self, *args, cwd=None):
        return subprocess.run(args, cwd=cwd or self.root, env=self.env, capture_output=True, text=True,
                              encoding='utf-8', errors='replace')

    def run_ok(self, *args, cwd=None):
        result = self.run_any(*args, cwd=cwd)
        self.assertEqual(result.returncode, 0, f'{args}\n{result.stdout}{result.stderr}')
        return result.stdout + result.stderr

    def install(self, *args):
        return self.run_any(sys.executable, str(ROOT / 'bootstrap_harness.py'), 'Demo', *args)

    def test_preview_writes_nothing(self):
        before = tree(self.root)
        result = self.install('--check')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('keeps its own format (docs/ungoverned.txt): docs/quick-start.md', result.stdout)
        self.assertNotIn('settle before', result.stdout)
        self.assertEqual(tree(self.root), before)

    def test_preview_names_documents_the_harness_cannot_adopt(self):
        self.write('CLAUDE.md', 'My own rules.\n')
        output = self.install('--check').stdout
        self.assertIn('kept, differs from the template: CLAUDE.md', output)
        self.assertIn('settle before the first commit: CLAUDE.md', output)

    def test_existing_hooks_stop_the_installation_before_the_first_write(self):
        self.write('.git/hooks/pre-push', '#!/bin/sh\n')
        (self.root / '.git/hooks/pre-push').chmod(0o755)
        before = tree(self.root)
        result = self.install()
        self.assertEqual(result.returncode, 1)
        self.assertIn('would disable existing hooks', result.stdout)
        self.assertEqual(tree(self.root), before)

    def test_a_file_where_a_folder_belongs_stops_the_installation(self):
        self.write('src', 'not a folder\n')
        (self.root / 'ARCHITECTURE.md').mkdir()
        result = self.install()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('ARCHITECTURE.md is a folder', result.stdout)
        self.assertIn('src is a file', result.stdout)
        self.assertFalse((self.root / 'AGENTS.md').exists())

    def test_adopted_repository_reaches_and_finishes_its_first_phase(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.run_ok('git', 'add', '.')
        self.run_ok('git', 'commit', '-qm', 'phase(1): add the harness')
        self.run_ok(sys.executable, 'tools/phase.py', 'start', 'demo')
        work = self.root.parent / 'repo.worktrees' / 'phase-2-demo'
        self.write('docs/exec-plans/completed/p2.md', PLAN.format(n=2, status='complete'), work)
        roadmap = work / 'docs/exec-plans/roadmap.md'
        self.write('docs/exec-plans/roadmap.md', roadmap.read_text(encoding='utf-8').replace('Current Phase: 2', 'Current Phase: 3'), work)
        self.run_ok('git', 'add', '.', cwd=work)
        self.run_ok('git', 'commit', '-qm', 'handoff', cwd=work)
        self.assertIn('Merged phase/2-demo', self.run_ok(sys.executable, 'tools/phase.py', 'finish', 'first phase'))
        self.assertEqual(self.run_ok('git', 'log', '--format=%s', 'main', '--').splitlines(),
                         ['phase(2): first phase', 'phase(1): add the harness', 'old history'])


class ProtectionTest(unittest.TestCase):
    def test_a_fix_cannot_change_any_shipped_harness_tool_or_rule(self):
        import git_guard
        tools = [n for n in bootstrap.template_files() if n.startswith(('tools/', '.', 'docs/hosts/'))
                 and not n.startswith('tools/test_') and not n.startswith('.git') or n.startswith('.githooks/')]
        self.assertEqual([n for n in tools if not git_guard.fix_protected(n)], [])


class ProfileTest(unittest.TestCase):
    def test_neutral_profile_has_no_ui_and_passes_the_document_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = bootstrap.template_files(profile='neutral')
            self.assertNotIn('src/ui/.gitkeep', files)
            self.assertNotRegex(files['ARCHITECTURE.md'].read_text(encoding='utf-8'), r'animation|src/ui|View')
            self.assertEqual([n for n in bootstrap.preview(root, files, False)[0] if 'settle' in n], [])
            self.assertEqual(set(bootstrap.template_files()) - set(files), {'src/ui/.gitkeep'})


if __name__ == '__main__':
    unittest.main()
