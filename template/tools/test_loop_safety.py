"""Loop admission, host settings, guard denials and staged scan. No model calls."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import agent_guard
import loop
import loop_hosts as hosts
from loop_records import LoopError
from loop_sandbox import CodexSandboxRunner
from loop_secrets import staged_findings
from test_loop import command, result, work


class SandboxTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.phase = self.root / 'phase with spaces'
        self.phase.mkdir()
        (self.phase / 'AGENTS.md').write_text('protected')
        fake = self.root / 'codex.py'
        fake.write_text("import subprocess, sys\nsys.exit(subprocess.call(sys.argv[sys.argv.index('--')+1:]))")
        with patch.object(hosts, 'executable_for', return_value=[sys.executable, str(fake)]):
            self.runner = CodexSandboxRunner(self.phase)

    def test_missing_cli(self):
        with patch.object(hosts, 'executable_for', side_effect=hosts.HostUnavailable('codex missing')), \
                self.assertRaisesRegex(LoopError, 'isolation unavailable.*codex missing'):
            CodexSandboxRunner(self.phase)

    def test_command_transport_and_timeout(self):
        self.runner.protection = 'contained'
        script = self.phase / 'print args.py'
        script.write_text("import os, sys\nprint(sys.argv[1], os.path.basename(os.getcwd()))\n"
                          "print('error output', file=sys.stderr)\nsys.exit(7)")
        value = 'two words & (parentheses)'
        # Quote this value explicitly since cmd.exe, as well as Python, parses it.
        code, output = self.runner.run(command(sys.executable, str(script), value), self.phase, 5)
        self.assertEqual(code, 7)
        self.assertIn(value + ' ' + self.phase.name, output)
        self.assertIn('error output', output)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.runner.run(command(sys.executable, '-c', 'import time; time.sleep(0.15)'), self.phase, .02)
        with self.assertRaisesRegex(ValueError, 'admission'):
            self.runner.run('echo wrong directory', self.root, 5)
        with patch.object(self.runner, 'invoke', return_value=subprocess.CompletedProcess([], 0, 'shell banner', '')), \
                self.assertRaisesRegex(hosts.HostUnavailable, 'isolation unavailable'):
            self.runner.run('echo command', self.phase, 5)

    def admission(self, output):
        with patch('phase.git', return_value=f'{self.root}/admin\n{self.root}/common'), \
                patch('loop_sandbox.socket.socket'), patch.object(self.runner, 'invoke', side_effect=output):
            return self.runner.self_test()

    def test_self_test_requires_each_boundary_in_parent_and_child(self):
        expected = dict.fromkeys(('gitfile', 'admin', 'common', 'records', 'home', 'loopback', 'network'), 'denied')
        expected.update(workspace='writable', protected='denied')
        def finished(parent, child):
            return subprocess.CompletedProcess([], 0, json.dumps([parent, child]), '')

        for access, mode in [('denied', 'enforced'), ('writable', 'contained')]:
            both = expected | {'protected': access}
            self.assertTrue(self.admission([finished(both, both)]))
            self.assertEqual(self.runner.protection, mode)
        for key in expected:
            for process in ('parent', 'child'):
                bad = expected | {key: 'surprise'}
                with self.subTest(key=key, process=process):
                    pair = (bad, expected) if process == 'parent' else (expected, bad)
                    self.assertFalse(self.admission([finished(*pair)]))
                    self.assertIsNone(self.runner.protection)
        for run in (subprocess.CompletedProcess([], 1, '', 'sandbox unavailable'),
                    subprocess.CompletedProcess([], 0, 'not JSON', ''), subprocess.TimeoutExpired('codex', 30)):
            self.assertFalse(self.admission([run]))
        profile_error = 'the following required arguments were not provided: --permission-profile <NAME>'
        self.assertTrue(self.admission([subprocess.CompletedProcess([], 2, '', profile_error), finished(expected, expected)]))
        self.assertEqual(self.runner.cd_args, [])

    def test_protected_probe_uses_ledger_patterns(self):
        self.runner.ledger_path = self.root / 'tasks.json'
        self.runner.ledger_path.write_text('{"protected":["custom/*.lock"]}')
        protected = self.phase / 'custom' / 'plan.lock'
        protected.parent.mkdir()
        protected.touch()
        with patch('loop_records.git_paths', return_value=['custom/plan.lock']):
            self.assertEqual(self.runner.protected_file(), protected)
            protected.unlink()
            self.assertIsNone(self.runner.protected_file())


class WorkerTest(unittest.TestCase):
    def test_claude_settings_and_denial_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            phase, evidence = root / 'phase with spaces', root / 'evidence'
            evidence.mkdir()
            host = hosts.HostAdapter('claude')
            host.prepare_worker(phase, evidence, root, ['tools/**', 'docs/*.md', 'AGENTS.md'])
            policy = json.loads(host.worker_settings.read_bytes())
            self.assertEqual(host.worker_settings.parent, evidence)
            self.assertEqual(policy['sandbox'], {'enabled': True, 'failIfUnavailable': True,
                             'allowUnsandboxedCommands': False, 'network': {'allowedDomains': []}})
            self.assertIs(policy['permissions']['blockWritesOutsideWorkingDirectories'], True)
            deny = policy['permissions']['deny']
            for name in ('WebFetch', 'WebSearch', 'mcp__*', f'Read({hosts.claude_path(root)}/**)'):
                self.assertIn(name, deny)
            for glob in json.loads(host.worker_env['HARNESS_LOOP_PROTECTED']):
                for tool in ('Edit', 'Write'):
                    self.assertIn(f'{tool}({hosts.claude_path(phase)}/{glob})', deny)
            self.assertIn('agent_guard.py', policy['hooks']['PreToolUse'][0]['hooks'][0]['command'])
            self.assertEqual(host.worker_env['HARNESS_LOOP'], '1')
            self.assertEqual(host.worker_env['HARNESS_LOOP_DENIALS'], str(evidence / 'denials.jsonl'))
            custom = root / 'overrides.json'
            custom.write_text('{"disableAllHooks":true}')
            with self.assertRaises(hosts.HostUnavailable):
                hosts.HostAdapter('claude', custom).prepare_worker(phase, evidence, root, [])

    def test_fake_claude_startup_refusal_and_version_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            fake = root / 'fake_claude.py'
            fake.write_text("import sys\nfrom pathlib import Path\n"
                            "if sys.argv[1:] == ['--version']:\n"
                            "    print(Path(__file__).with_suffix('.version').read_text()); sys.exit(0)\n"
                            "print('Error: sandbox required but unavailable: Windows sandbox (feature gate off)')\n"
                            "sys.exit(1)\n")
            host = hosts.HostAdapter('claude')
            host.prepare_worker(root, root, root, [])
            with patch.object(hosts, 'executable_for', return_value=[sys.executable, str(fake)]):
                for version in ('2.1.313', 'unknown'):
                    fake.with_suffix('.version').write_text(version)
                    with self.assertRaisesRegex(hosts.HostUnavailable, '2.1.314'):
                        host.prepare()
                fake.with_suffix('.version').write_text('2.1.314 (Claude Code)')
                host.prepare()
                with self.assertRaisesRegex(hosts.HostUnavailable, 'sandbox required but unavailable'):
                    host.launch('implementer-spec', 'sonnet', 'medium', 'fake input', root, 5)

    def test_codex_refuses_unverifiable_mcp_state(self):
        for data in ('unrecognized output', '[{"name":"managed","enabled":true}]'):
            with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, data, '')), \
                    self.assertRaisesRegex(hosts.HostUnavailable, 'MCP isolation'):
                hosts.codex_isolation(['fake'], Path.cwd(), {}, 1)


class GuardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.log = self.root / 'denials.jsonl'
        self.env = {'HARNESS_LOOP': '1', 'HARNESS_LOOP_DENIALS': str(self.log),
                    'HARNESS_LOOP_ROOT': str(self.root), 'HARNESS_LOOP_PROTECTED': '["tools/**", "AGENTS.md"]'}

    def hook(self, tool, value, loop=True, **env):
        field = 'command' if tool in ('Bash', 'PowerShell') else 'file_path'
        payload = {'tool_name': tool, 'cwd': str(self.root), 'tool_input': {field: value}}
        with patch.dict(os.environ, (self.env if loop else {'HARNESS_LOOP': ''}) | env), \
                patch.object(sys, 'stdin', io.StringIO(json.dumps(payload))), contextlib.redirect_stderr(io.StringIO()):
            return agent_guard.main()

    def test_credentials_shell_and_read_only_in_loop(self):
        paths = ['~/.ssh/id_example', '.env', 'src/.env.dev', '~/.codex/auth.json',
                 '~/.claude/.credentials.json', '~/.aws/credentials', '.netrc', r'C:\a\.ssh\example']
        for path in paths:
            for tool, value in [('Bash', 'cat "' + path + '"'), ('PowerShell', 'Get-Content "' + path + '"'), ('Read', path)]:
                with self.subTest(tool=tool, path=path):
                    self.assertEqual(self.hook(tool, value, False), 0)
                    self.assertEqual(self.hook(tool, value), 2)
        self.assertEqual(len(self.log.read_bytes().splitlines()), 3 * len(paths))
        self.assertEqual(self.hook('Read', 'docs/help.md'), 0)

    def test_network_and_allowlist(self):
        for program in ('curl', 'wget', 'Invoke-WebRequest', 'iwr', 'irm', 'nc', 'ssh', 'scp', 'ftp'):
            value = f'{program} outside.example'
            self.assertEqual(self.hook('PowerShell', value, False), 0)
            self.assertEqual(self.hook('PowerShell', value), 2)
        allowed = {'HARNESS_LOOP_ALLOWED_HOSTS': 'internal.example'}
        self.assertEqual(self.hook('Bash', 'curl https://internal.example/path', **allowed), 0)
        for value in ('curl https://outside.example', 'curl https://internal.example https://outside.example',
                      'curl https://internal.example && wget https://outside.example'):
            self.assertEqual(self.hook('Bash', value, **allowed), 2)

    def test_protected_writes_git_rules_and_records(self):
        for tool in ('Edit', 'Write'):
            path = str(self.root / 'tools' / 'guard.py')
            self.assertEqual(self.hook(tool, path, False), 0)
            self.assertEqual(self.hook(tool, path), 2)
            self.assertEqual(self.hook(tool, 'src/module.py'), 0)
            self.assertEqual(self.hook(tool, 'src/../AGENTS.md'), 2)
        with patch.object(agent_guard.guard, 'current_branch', return_value='main'), \
                patch.object(agent_guard.guard, 'protected_branches', return_value=('main',)), \
                patch.object(agent_guard.guard, 'runs_branch', return_value='runs'):
            for loop in (True, False):
                self.assertEqual(self.hook('Bash', 'git commit --no-verify', loop), 2)
                self.assertEqual(self.hook('Bash', 'git status', loop), 0)
        records = list(map(json.loads, self.log.read_bytes().splitlines()))
        self.assertEqual(len(records), 5)
        self.assertEqual(records[0], {'tool': 'Edit', 'target': 'tools/guard.py', 'reason': 'protected path'})
        self.assertTrue(all(set(row) == {'tool', 'target', 'reason'} for row in records))


class SecretTest(unittest.TestCase):
    def test_driver_blocks_at_external_decision_without_committing_the_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = object.__new__(loop.Driver)
            driver.directory = Path(tmp)
            driver.phase = driver.directory / 'phase'
            evidence = driver.directory / 'attempt'
            evidence.mkdir()
            driver.progress = {'one': {'attempts': 1, 'blocks': []}}
            driver.budget, driver.ledger = {'slice_chars': 4000}, {'commands': {}}
            driver.save, driver.close_attempt, driver.state = Mock(), Mock(), {}
            record = {'base': 'base', 'evidence': 'attempt', 'task': 'one', 'commands': [], 'files_changed': ['file'],
                      'attempt_id': 'a1'}
            hit = {'path': 'file', 'line': 1, 'pattern': 'private key'}
            with patch.object(loop, 'git') as stage, patch.object(loop, 'staged_findings', return_value=[hit]), \
                    patch.object(subprocess, 'run') as commit, patch.object(loop, 'rollback') as rollback:
                reason = driver.commit(record)
                driver.finish(work(), record, result(), reason)
                stage.assert_called_once_with('add', '-A', cwd=driver.phase)
                commit.assert_not_called()
                rollback.assert_called_once_with(driver.phase, 'base', evidence, None, save_contents=False)
            self.assertEqual(json.loads((evidence / 'secret-scan.json').read_bytes()), [hit])
            self.assertEqual((driver.progress['one']['status'], record['gate']), ('blocked', 'external_decision'))

    def test_only_added_staged_lines_and_no_values_in_findings(self):
        header = b'diff --git a/settings b/settings\n--- a/settings\n+++ b/settings\n@@ -5 +5,3 @@\n'
        removed = b'-password=' + b'X' * 20 + b'\n'
        with patch('loop_secrets.git', return_value=header + removed + b'+ordinary setting\n') as git:
            self.assertEqual(staged_findings('.'), [])
            self.assertIn('--cached', git.call_args.args)
        sample = header + removed + b'+password="A long example password"\n+-----BEGIN OPENSSH PRIVATE KEY-----\n+ghp_' + b'x' * 32
        with patch('loop_secrets.git', return_value=sample):
            self.assertEqual(staged_findings('.'), [{'path': 'settings', 'line': n, 'pattern': label} for n, label in
                             enumerate(('password assignment', 'private key', 'API key'), 5)])


if __name__ == '__main__':
    unittest.main()
