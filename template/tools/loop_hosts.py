"""Resolve loop roles from the driver's trusted definitions and launch fresh host CLIs."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib

from doc_review import headless_env
from loop_records import LoopError, atomic_write, json_bytes
from loop_sandbox import WORKSPACE_FLAGS

ROOT = Path(__file__).resolve().parents[1]
WORKER_SCHEMA = Path(__file__).with_name('loop_result.schema.json')
ADVISORS = ('loop-planner', 'loop-reviewer')
MAPPINGS = {
    'claude': {'implementer-spec': 'implementer-sonnet', 'implementer-core': 'implementer-opus'},
    'codex': {'implementer-spec': 'implementer-sol', 'implementer-core': 'implementer-astra'},
}
READ_TOOLS = ('Read', 'Grep', 'Glob')
WORK_TOOLS = (*READ_TOOLS, 'Edit', 'Write', 'Bash')


class HostUnavailable(LoopError):
    pass


@dataclass(frozen=True)
class Role:
    model: str
    effort: str
    instructions: str
    tool_budget: int
    read_only: bool
    tools: tuple
    max_turns: int | None


def resolve_role(host, role, root=ROOT):
    try:
        mapping = MAPPINGS[host]
        name = role if role in ADVISORS else mapping[role]
        directory = root / ('.' + host)
        config = json.loads((directory / 'agent-budgets.json').read_bytes())
        entry = config['agents'][name]
        read_only = role in ADVISORS or entry.get('read_only', False)
        base = directory / 'agents' / name
        if host == 'claude':
            header, fields, body = base.with_suffix('.md').read_text(encoding='utf-8').split('---', 2)
            if header.strip():
                raise ValueError('expected frontmatter')
            meta = dict(line.split(':', 1) for line in fields.strip().splitlines())
            meta = {key: value.strip() for key, value in meta.items()}
            turns = int(meta['maxTurns'])
            tools = tuple(t.strip() for t in meta['tools'].split(',')) if 'tools' in meta else WORK_TOOLS
            if read_only:
                tools = tuple(t for t in tools if t in READ_TOOLS)
            effort = meta['effort']
        else:
            meta = tomllib.loads(base.with_suffix('.toml').read_text(encoding='utf-8'))
            effort, body = meta['model_reasoning_effort'], meta['developer_instructions']
            turns, tools = None, ()
        if meta['name'] != name or not all(isinstance(s, str) and s.strip() for s in (meta['model'], effort, body)):
            raise ValueError('incomplete role definition')
        budget = entry['tool_calls']
        if type(budget) is not int or budget <= 0:
            raise ValueError('invalid tool budget')
        thresholds = {key: config[key] for key in ('warn_at', 'repeat_limit', 'same_file_edits', 'read_streak')}
        instructions = (body.strip() + f'\n\nLoop launch ({name}). Stop tooling at {budget} tool calls or a stuck '
                        f'threshold. Step budget settings: {json.dumps(thresholds)}.')
        if host == 'codex':
            instructions += '\nNever read credential stores, private keys or .env files.'
        if role not in ADVISORS:
            instructions += ('\nFor this loop launch, replace the interactive text report with the worker JSON '
                             'result. Copy the task id. A blocked result needs a gate, evidence and a question. '
                             'For a partial result, wait can only name a registered command. Otherwise use null. '
                             'Put your current read of the problem in hypothesis. List each approach this attempt '
                             'disproved in ruled_out, one line each with its evidence. Never retry an approach the '
                             'slice lists as ruled out without new evidence. Never commit or delegate. '
                             'If a limit or check cannot be met without dropping required content or weakening it, '
                             'do not work around it: return blocked with gate weaken_acceptance, the limit, the '
                             'measured value and the remedies tried in evidence, and the decision needed in question.')
        return Role(meta['model'], effort, instructions, budget, read_only, tools, turns)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise HostUnavailable(f'host unavailable: {host}/{role}: {error}') from error


def object_schema(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


STRING = {'type': 'string'}
# Ledger command ids are arbitrary keys. Transport its JSON as a string through
# strict structured-output hosts, then validate the decoded ledger in the driver.
ADVISORY_SCHEMAS = {
    'loop-planner': object_schema({'candidate': STRING, 'rationale': STRING}),
    'loop-reviewer': object_schema({'verdict': {'type': 'string', 'enum': ['pass', 'fail']},
                                    'issues': {'type': 'array', 'items': object_schema(
                                        {'task': STRING, 'problem': STRING, 'fix': STRING})}}),
}


def last_object(text):
    """Take the last complete top-level JSON object from a possibly fenced text reply."""
    decoder = json.JSONDecoder()
    result, pos = None, 0
    while (start := text.find('{', pos)) != -1:
        try:
            result, pos = decoder.raw_decode(text, start)
        except ValueError:
            return None  # Never salvage an inner object from a broken envelope.
    return result


def executable_for(host):
    path = shutil.which(host)
    if path and os.name == 'nt' and Path(path).suffix.lower() in ('.bat', '.cmd'):
        # Invoke the target of an official npm shim directly. cmd.exe would
        # reinterpret the JSON schema and multiline system instructions.
        package = '@anthropic-ai/claude-code' if host == 'claude' else '@openai/codex'
        directory = Path(path).parent / 'node_modules' / package
        path = shutil.which(host + '.exe')
        if not path and (directory / 'package.json').is_file():
            try:
                binaries = json.loads((directory / 'package.json').read_bytes())['bin']
                entry = directory / (binaries[host] if isinstance(binaries, dict) else binaries)
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise HostUnavailable(f'host unavailable: invalid {host} installation: {error}') from error
            if entry.is_file():
                if entry.suffix.lower() == '.exe':
                    return [str(entry)]
                node = shutil.which('node.exe')
                if node and entry.suffix.lower() in ('.js', '.cjs', '.mjs'):
                    return [node, str(entry)]
    if not path:
        raise HostUnavailable(f'host unavailable: {host} executable missing')
    return [path]


def codex_events(stdout):
    items, errors = set(), []
    turns, stream = 0, False
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or not isinstance(event.get('type'), str):
            continue
        stream = True
        kind, item = event.get('type'), event.get('item') or {}
        if kind == 'turn.completed':
            turns += 1
            errors.clear()  # A transient reconnect can emit an error before the turn succeeds.
        elif kind in ('error', 'turn.failed'):
            errors.append(str(event.get('message') or event.get('error') or kind))
        elif (kind in ('item.started', 'item.completed') and isinstance(item, dict)
              and item.get('type') in ('command_execution', 'file_change', 'mcp_tool_call', 'web_search',
                                       'collab_tool_call', 'dynamic_tool_call') and isinstance(item.get('id'), str)):
            items.add(item['id'])
    return (turns, len(items), errors) if stream else (None, None, errors)


def claude_path(path):
    """File permission rules use // from the filesystem root and /c/ on Windows."""
    name = path.as_posix()
    if re.match(r'^[A-Za-z]:/', name):
        name = name[0].lower() + name[2:]
    return '//' + name.lstrip('/')


def worker_settings(cwd, evidence, records, protected, settings=None):
    policy = json.loads((ROOT / '.claude/loop-settings.json').read_bytes())
    # Accept the loop template and additional denies. Arbitrary settings can
    # change the hook environment, working directories or the sandbox itself.
    custom = json.loads(settings.read_bytes()) if settings else {}
    if not isinstance(custom, dict) or custom.keys() - policy.keys():
        raise HostUnavailable('host unavailable: unsupported Claude loop settings')
    for field, options in custom.items():
        if not isinstance(options, dict) or any(value != policy[field].get(key)
                for key, value in options.items() if (field, key) != ('permissions', 'deny')):
            raise HostUnavailable(f'host unavailable: incompatible loop settings in {field}')
    extra = custom.get('permissions', {}).get('deny', [])
    if not isinstance(extra, list) or not all(isinstance(rule, str) for rule in extra):
        raise HostUnavailable('host unavailable: invalid Claude deny rules')
    deny = list(dict.fromkeys(extra + policy['permissions']['deny']))
    deny.extend([f'Read({claude_path(records)})', f'Read({claude_path(records)}/**)'])
    for pattern in protected:
        target = claude_path(cwd) + '/' + pattern
        deny.extend([f'Edit({target})', f'Write({target})'])
    policy['permissions']['deny'] = deny
    # A contained worktree may still hold an edited guard at hook time.
    python = shlex.quote(Path(sys.executable).as_posix())
    guard = shlex.quote((ROOT / 'tools/agent_guard.py').as_posix())
    policy['hooks'] = {'PreToolUse': [{'matcher': 'Bash|PowerShell|Read|Edit|Write', 'hooks': [
        {'type': 'command', 'shell': 'bash', 'command': f'{python} -E -s {guard}', 'timeout': 30}]}]}
    dest = evidence / 'loop-settings.json'
    atomic_write(dest, json_bytes(policy))
    return dest


def codex_isolation(executable, cwd, env, timeout):
    flags = [*WORKSPACE_FLAGS, '-c', 'web_search="disabled"', '-c', 'features.apps=false',
             '-c', 'features.plugins=false', '-c', 'features.goals=false', '-c', 'mcp_servers={}']

    def enabled_servers():
        listing = subprocess.run([*executable, 'mcp', 'list', '--json', *flags], cwd=cwd, env=env,
                                 capture_output=True, encoding='utf-8', errors='replace', timeout=timeout, check=True)
        servers = json.loads(listing.stdout)
        if not isinstance(servers, list) or any(type(s['enabled']) is not bool for s in servers):
            raise ValueError('invalid MCP server list')
        return [s['name'] for s in servers if s['enabled']]

    # An empty TOML table can still inherit servers from other config layers.
    try:
        active = enabled_servers()
        for name in active:
            if not isinstance(name, str) or not re.fullmatch(r'[\w-]+', name):
                raise ValueError('unsupported MCP server id')
            flags.extend(['-c', f'mcp_servers.{name}.enabled=false'])
        if active and enabled_servers():
            raise ValueError('MCP servers are still enabled')
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        raise HostUnavailable('host unavailable: cannot confirm MCP isolation') from error
    return flags


class HostAdapter:
    def __init__(self, host, settings=None):
        if host not in MAPPINGS:
            raise HostUnavailable(f'host unavailable: {host}')
        self.host = host
        self.settings = Path(settings).resolve() if settings else None
        self.worker_settings = None
        self.worker_env = {}

    def prepare(self):
        if self.host == 'claude':
            try:
                version = subprocess.run([*executable_for('claude'), '--version'], capture_output=True,
                                         text=True, timeout=10, check=True).stdout
                match = re.match(r'(\d+)\.(\d+)\.(\d+)\b', version.strip())
                if not match or tuple(map(int, match.groups())) < (2, 1, 314):
                    raise ValueError(version.strip())
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                raise HostUnavailable(f'host unavailable: Claude Code 2.1.314+ required: {error}') from error

    def prepare_worker(self, cwd, evidence, records, protected):
        if self.host == 'claude':
            self.worker_settings = worker_settings(cwd, evidence, records, protected, self.settings)
            self.worker_env = {'HARNESS_LOOP': '1', 'HARNESS_LOOP_ROOT': str(cwd),
                               'HARNESS_LOOP_PROTECTED': json.dumps(protected),
                               'HARNESS_LOOP_DENIALS': str(evidence / 'denials.jsonl')}

    def launch(self, role, model, effort, prompt, cwd, timeout):
        definition = resolve_role(self.host, role)
        if (model, effort) != (definition.model, definition.effort):
            raise HostUnavailable(f'host unavailable: {role} pins {definition.model}/{definition.effort}')
        executable = executable_for(self.host)
        env = headless_env(os.environ) | self.worker_env
        with tempfile.TemporaryDirectory(prefix='loop-host-') as tmp:
            output = Path(tmp) / 'last-message.json'
            schema = WORKER_SCHEMA
            if role in ADVISORY_SCHEMAS:
                schema = Path(tmp) / 'schema.json'
                schema.write_text(json.dumps(ADVISORY_SCHEMAS[role]), encoding='utf-8')
            if self.host == 'claude':
                if not definition.read_only and self.worker_settings is None:
                    raise HostUnavailable('host unavailable: Claude workers require loop settings')
                tools = ','.join(definition.tools)
                cmd = [*executable, '-p', '--output-format', 'json', '--model', model, '--effort', effort,
                       '--max-turns', str(definition.max_turns), '--settings', str(self.worker_settings or self.settings or '{}'),
                       '--permission-mode', 'dontAsk', '--tools', tools, '--allowedTools', tools,
                       '--strict-mcp-config', '--no-session-persistence', '--json-schema',
                       schema.read_text(encoding='utf-8'), '--append-system-prompt', definition.instructions]
                if definition.read_only:
                    cmd.append('--restricted')
                else:
                    cmd.extend(['--setting-sources', ''])
            else:
                mode = 'read-only' if definition.read_only else 'workspace-write'
                cmd = [*executable, '-a', 'never', 'exec', '-C', str(cwd), '--ephemeral', '--json', '--sandbox', mode,
                       *codex_isolation(executable, cwd, env, timeout),
                       '-m', model, '-c', f'model_reasoning_effort={effort}', '-c',
                       'developer_instructions=' + json.dumps(definition.instructions, ensure_ascii=False),
                       '--output-schema', str(schema), '-o', str(output), '-']
            try:
                run = subprocess.run(cmd, input=prompt, cwd=cwd, env=env, capture_output=True,
                                     text=True, encoding='utf-8', errors='replace', timeout=timeout)
            except OSError as error:
                raise HostUnavailable(f'host unavailable: {self.host}: {error}') from error
            return self.normalize(run, output, role, definition.tool_budget)

    def normalize(self, run, output, role, budget):
        result, detail = None, run.stderr
        text, calls, turns = '', None, None
        failed = bool(run.returncode)
        if self.host == 'claude':
            try:
                envelope = json.loads(run.stdout)
            except ValueError:
                envelope = {}
                detail += ' ' + run.stdout
            if isinstance(envelope, dict):
                text = envelope.get('result', '')
                failed |= bool(envelope.get('is_error') or str(envelope.get('subtype', '')).startswith('error'))
                detail += ' ' + str(text) + ' ' + str(envelope.get('errors', ''))
                payload = envelope.get('structured_output')
                if payload is None:
                    payload = text
                result = last_object(payload) if isinstance(payload, str) else payload
                turns = envelope.get('num_turns')
                calls = envelope.get('num_tool_calls', envelope.get('tool_calls'))
                if isinstance(calls, list):
                    calls = len(calls)
        else:
            turns, calls, errors = codex_events(run.stdout)
            failed |= bool(errors)
            detail += ' ' + ' '.join(errors)
            if output.exists():
                text = output.read_text(encoding='utf-8')
                try:
                    result = json.loads(text)
                except ValueError:
                    pass
        if failed:
            # Ordinary nonzero exits invalidate the claim. Startup/model refusals
            # stop the run immediately instead of spending retries on the same host.
            detail = detail.strip() or run.stdout.strip()
            if re.search(r'(?:model.{0,160}(?:unavailable|not[ _](?:found|available|supported|exist)|'
                         r'not have access|unknown|invalid)|(?:unknown|invalid|unsupported|unavailable) model|'
                         r'sandbox.{0,100}(?:not active|unavailable)|failIfUnavailable)', detail, re.I | re.S):
                raise HostUnavailable(f'host unavailable: {self.host}: {detail[-500:]}')
            result = None
        fields = ADVISORY_SCHEMAS[role]['required'] if role in ADVISORS else (
            'task', 'status', 'summary', 'gate', 'wait', 'evidence', 'question', 'hypothesis', 'ruled_out')
        reply = {k: result[k] for k in fields if k in result} if isinstance(result, dict) else {}
        reply.update(exit_code=run.returncode, turns=turns, tool_calls=calls, tool_budget=budget, result_text=text)
        if failed:
            reply['error'] = detail[-500:]
        return reply
