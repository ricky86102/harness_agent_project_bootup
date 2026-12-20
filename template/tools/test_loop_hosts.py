"""Role pins, effective CLI arguments and recorded host envelopes. Never launch a model."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import loop_hosts as hosts
from loop import valid_result
from test_loop import result


class AdapterTest(unittest.TestCase):
    PINS = {
        'claude': ('sonnet', 'opus', 'opus', 'sonnet'),
        'codex': ('gpt-6.1-sol', 'gpt-6-astra', 'gpt-6-astra', 'gpt-6.1-sol'),
    }

    def test_every_launch_uses_the_pinned_role_budget_schema_and_permissions(self):
        roles = ('implementer-spec', 'implementer-core', *hosts.ADVISORS)
        phase = Path('phase').resolve()
        for host, models in self.PINS.items():
            for role, model in zip(roles, models):
                with self.subTest(host=host, role=role):
                    definition = hosts.resolve_role(host, role)
                    advisory = role in hosts.ADVISORS
                    effort = 'high' if advisory else 'medium'
                    self.assertEqual((definition.model, definition.effort), (model, effort))
                    settings = hosts.ROOT / '.claude/loop-settings.json'
                    adapter = hosts.HostAdapter(host, settings)

                    def fake(cmd, **kwargs):
                        self.assertEqual(kwargs['cwd'], phase)
                        self.assertEqual(kwargs['timeout'], 45)
                        if cmd[1:3] == ['mcp', 'list']:
                            enabled = 'mcp_servers.example.enabled=false' not in cmd
                            return subprocess.CompletedProcess(cmd, 0, json.dumps([{'name': 'example', 'enabled': enabled}]), '')
                        self.assertEqual(kwargs['input'], 'task slice')
                        self.assertNotIn('resume', cmd)
                        self.assertNotIn('fork', cmd)
                        if host == 'claude':
                            for flag, value in [('--model', model), ('--effort', effort), ('--permission-mode', 'dontAsk'),
                                                ('--settings', str(settings if advisory else adapter.worker_settings)),
                                                ('--max-turns', str(definition.max_turns)),
                                                ('--output-format', 'json')]:
                                self.assertEqual(cmd[cmd.index(flag) + 1], value)
                            self.assertIn('-p', cmd)
                            self.assertIn('--strict-mcp-config', cmd)
                            self.assertIn('--no-session-persistence', cmd)
                            if not advisory:
                                self.assertEqual(kwargs['env']['HARNESS_LOOP'], '1')
                                self.assertEqual(kwargs['env']['HARNESS_LOOP_DENIALS'], str(Path(tmp) / 'denials.jsonl'))
                            for flag in ('--tools', '--allowedTools'):
                                self.assertEqual(set(cmd[cmd.index(flag) + 1].split(',')),
                                                 set(hosts.READ_TOOLS if advisory else hosts.WORK_TOOLS))
                            schema = json.loads(cmd[cmd.index('--json-schema') + 1])
                            instructions = cmd[cmd.index('--append-system-prompt') + 1]
                        else:
                            self.assertEqual(cmd[1:8], ['-a', 'never', 'exec', '-C', str(phase), '--ephemeral', '--json'])
                            self.assertEqual(cmd[cmd.index('--sandbox') + 1], 'read-only' if advisory else 'workspace-write')
                            self.assertEqual(cmd[cmd.index('-m') + 1], model)
                            self.assertIn('model_reasoning_effort=' + effort, cmd)
                            for option in ('sandbox_workspace_write.network_access=false', 'web_search="disabled"',
                                           'features.apps=false', 'features.plugins=false', 'features.goals=false',
                                           'mcp_servers.example.enabled=false'):
                                self.assertIn(option, cmd)
                            schema_path = Path(cmd[cmd.index('--output-schema') + 1])
                            if not advisory:
                                self.assertEqual(schema_path, hosts.WORKER_SCHEMA)
                            schema = json.loads(schema_path.read_bytes())
                            instructions = json.loads(next(arg.split('=', 1)[1] for arg in cmd
                                                           if arg.startswith('developer_instructions=')))
                            self.assertFalse(Path(cmd[cmd.index('-o') + 1]).is_relative_to(phase))
                        self.assertEqual(schema['additionalProperties'], False)
                        keys = {'loop-planner': {'candidate', 'rationale'}, 'loop-reviewer': {'verdict', 'issues'}}
                        self.assertEqual(set(schema['required']), keys.get(role, set(result())))
                        self.assertEqual(instructions, definition.instructions)
                        for key in ('repeat_limit', 'same_file_edits', 'read_streak', 'warn_at'):
                            self.assertIn(key, instructions)
                        self.assertIn(f'{definition.tool_budget} tool calls', instructions)
                        return subprocess.CompletedProcess(cmd, 0, '{}', '')

                    with tempfile.TemporaryDirectory() as tmp, patch.object(hosts, 'executable_for', return_value=['fake']), \
                            patch.object(subprocess, 'run', side_effect=fake) as run:
                        if host == 'claude' and not advisory:
                            adapter.prepare_worker(phase, Path(tmp), Path(tmp).parent, ['tools/**'])
                        adapter.launch(role, model, effort, 'task slice', phase, 45)
                        self.assertEqual(run.call_count, 1 if host == 'claude' else 3)

    def test_role_missing_from_mapping_or_budget_or_requested_model_unavailable(self):
        for engine in self.PINS:
            with self.subTest(host=engine), tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(hosts.HostUnavailable):
                    hosts.resolve_role(engine, 'no-such-role')
                root = Path(tmp)
                directory = root / ('.' + engine)
                shutil.copytree(hosts.ROOT / ('.' + engine) / 'agents', directory / 'agents')
                (directory / 'agent-budgets.json').write_text('{"agents":{}}')
                with self.assertRaises(hosts.HostUnavailable):
                    hosts.resolve_role(engine, 'loop-planner', root)
                with patch.object(subprocess, 'run') as run, self.assertRaises(hosts.HostUnavailable):
                    hosts.HostAdapter(engine).launch('loop-planner', 'other-model', 'high', '', root, 1)
                run.assert_not_called()

    def test_claude_recorded_envelopes(self):
        host = hosts.HostAdapter('claude')
        def normalize(stdout, code=0):
            return host.normalize(subprocess.CompletedProcess([], code, stdout, ''), None, 'implementer-spec', 25)
        text = 'earlier {"hello": 1}\nFinal:\n' + json.dumps(result())
        for payload in [{'result': text, 'num_turns': 3, 'tool_calls': 1},
                        {'result': result(), 'num_turns': 3, 'num_tool_calls': 1},
                        {'result': '', 'structured_output': result(), 'num_turns': 3, 'tool_calls': ['Read']}]:
            reply = normalize(json.dumps(payload))
            self.assertTrue(valid_result(reply, 'one', {}))
            self.assertEqual((reply['exit_code'], reply['turns'], reply['tool_calls'], reply['tool_budget']), (0, 3, 1, 25))
            self.assertEqual(reply['result_text'], payload['result'])
        for stdout, code in [('not json', 0), ('{}', 0), ('{"result":"{bad"}', 0),
                             (json.dumps({'result': text}), 1), (json.dumps({'is_error': True, 'result': text}), 0),
                             (json.dumps({'result': json.dumps(result('other'))}), 0)]:
            self.assertFalse(valid_result(normalize(stdout, code), 'one', {}))
        with self.assertRaisesRegex(hosts.HostUnavailable, 'model'):
            normalize('{"is_error":true,"result":"unknown model opus"}', 1)

    def test_codex_recorded_stream_and_last_message(self):
        host = hosts.HostAdapter('codex')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'reply'
            stdout = '\n'.join(json.dumps(event) for event in [
                {'type': 'error', 'message': 'Reconnecting...'},
                {'type': 'item.started', 'item': {'type': 'command_execution', 'id': 'i1'}},
                {'type': 'item.completed', 'item': {'type': 'command_execution', 'id': 'i1'}},
                {'type': 'item.completed', 'item': {'type': 'file_change', 'id': 'i2'}},
                {'type': 'item.completed', 'item': {'type': 'agent_message', 'id': 'i3', 'text': json.dumps(result())}},
                {'type': 'turn.completed'}])
            def normalize(code=0):
                return host.normalize(subprocess.CompletedProcess([], code, stdout, ''), path, 'implementer-spec', 25)
            self.assertFalse(valid_result(normalize(), 'one', {}))
            for text, code, valid in [('{bad', 0, False), (json.dumps(result('other')), 0, False),
                                      (json.dumps(result()), 1, False), (json.dumps(result()), 0, True)]:
                path.write_text(text)
                reply = normalize(code)
                self.assertEqual(valid_result(reply, 'one', {}), valid)
                self.assertEqual((reply['tool_calls'], reply['turns'], reply['exit_code']), (2, 1, code))
            stdout = '{"type":"turn.failed","error":{"message":"Model not supported for this account"}}'
            with self.assertRaisesRegex(hosts.HostUnavailable, 'Model not supported'):
                normalize(1)


if __name__ == '__main__':
    unittest.main()
