"""Claude Code hooks that watch subagent step budgets (owner: docs/model-routing.md).

  python tools/agent_budget.py pre    PreToolUse, every tool
  python tools/agent_budget.py post   PostToolUse, every tool

Dispatch from the main session is never blocked. For a subagent listed in .claude/agent-budgets.json (payload has
agent_id) the hooks count tool calls, warn near the budget, refuse nested delegation and stop only a runaway, at
`hard_stop` times the budget. Every subagent gets a warning when it repeats one call with nothing changed in between.
Exit 2 blocks the call (pre) or shows the message to the agent (post).
"""
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / '.claude' / 'agent-budgets.json'
DISPATCH_TOOLS = {'Agent', 'Task'}
WRITE_TOOLS = {'Edit', 'Write', 'MultiEdit', 'NotebookEdit'}
READ_TOOLS = {'Read', 'Grep', 'Glob', 'LS', 'WebFetch', 'WebSearch'}
REPORT = 'Stop now and end with the report format from your instructions.'

def load_config(path=CONFIG):
    return json.loads(Path(path).read_text(encoding='utf-8'))

def state_path(session, agent):
    base = Path(os.environ.get('AGENT_BUDGET_STATE') or Path(tempfile.gettempdir(), 'claude-agent-budget'))
    safe = lambda value: re.sub(r'[^\w.-]', '_', str(value))[:80] or 'unknown'
    return base / safe(session) / f'{safe(agent)}.json'

def load_state(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'calls': 0, 'seen': {}, 'repeats': 0, 'read_streak': 0, 'warned': []}

def save_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state), encoding='utf-8')
    os.replace(temporary, path)

def budget_of(agent, config):
    """Tool-call budget of a listed agent; None for any other agent type, which runs without one."""
    return config['agents'].get(agent, {}).get('tool_calls')

def pre_step(state, agent, tool_name, tool_input, config):
    """Count one subagent tool call. Return a blocking message, or None to allow it."""
    budget = budget_of(agent, config)
    if budget and tool_name in DISPATCH_TOOLS:
        return 'this role does not delegate; report back and let the session model dispatch.'
    state['calls'] += 1
    key = hashlib.sha256(f'{tool_name}\0{json.dumps(tool_input, sort_keys=True)}'.encode('utf-8')).hexdigest()
    if tool_name not in READ_TOOLS and key not in state['seen']:
        state['seen'] = {}  # an edit or another command may have changed something, so a rerun is new information
    state['seen'][key] = state['repeats'] = state['seen'].get(key, 0) + 1
    if tool_name in WRITE_TOOLS:
        state['read_streak'] = 0
    elif tool_name in READ_TOOLS:
        state['read_streak'] += 1
    limit = budget and int(budget * config.get('hard_stop', 2))
    if limit and state['calls'] > limit:
        return f'{limit} tool calls used, far beyond the budget of {budget}. {REPORT}'
    return None

def post_step(state, agent, config):
    """Return warnings to show the subagent after a call, or an empty list."""
    messages, budget = [], budget_of(agent, config)
    if budget and state['calls'] >= config.get('warn_at', 0.8) * budget and 'budget' not in state['warned']:
        state['warned'].append('budget')
        messages.append(f'{state["calls"]}/{budget} tool calls used. Finish if you are close; otherwise report what is left.')
    if state['repeats'] == config.get('repeat_limit', 3):
        messages.append(f'the same call ran {state["repeats"]} times with no change in between. '
                        'Unless you are waiting for something, change the approach or report.')
    read_only = config['agents'].get(agent, {}).get('read_only', False)
    if (budget and not read_only and state['read_streak'] >= config.get('read_streak', 15)
            and 'streak' not in state['warned']):
        state['warned'].append('streak')
        messages.append(f'{state["read_streak"]} read-only calls in a row without an edit. '
                        'Act on what you know, or report what blocks you.')
    return messages

def handle(mode, payload, config):
    """Return (exit_code, message) for one hook payload."""
    tool_name = payload.get('tool_name') or ''
    tool_input = payload.get('tool_input') or {}
    agent_id = payload.get('agent_id')
    if not agent_id:
        return 0, ''
    agent = payload.get('agent_type') or 'unknown'
    path = state_path(payload.get('session_id') or 'session', agent_id)
    state = load_state(path)
    if mode == 'pre':
        message = pre_step(state, agent, tool_name, tool_input, config)
        save_state(path, state)
        return (2, f'Blocked by tools/agent_budget.py: {message}') if message else (0, '')
    messages = post_step(state, agent, config)
    save_state(path, state)
    return (2, 'agent_budget: ' + ' '.join(messages)) if messages else (0, '')

def main(argv):
    mode = argv[1] if len(argv) > 1 else ''
    if mode not in ('pre', 'post'):
        print('usage: agent_budget.py pre|post', file=sys.stderr)
        return 1
    try:
        payload = json.load(sys.stdin)
        config = load_config()
    except (OSError, ValueError) as error:
        print(f'agent_budget: skipped ({error})', file=sys.stderr)
        return 0
    code, message = handle(mode, payload, config)
    if message:
        print(message, file=sys.stderr)
    return code

if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
