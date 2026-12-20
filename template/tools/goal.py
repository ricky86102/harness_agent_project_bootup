"""Print the text that starts an unattended run of the active plan, built from its Current State.

  python tools/goal.py [--host claude] [--turns N]   a Claude Code /goal condition
  python tools/goal.py --host codex [--hours N]      an objective for Codex, sent as a normal message

The plan marks commands with `Acceptance: `<command>`` lines and may set `Attempt Budget: <N>` (default 3).
The /goal evaluator only reads the transcript, so the condition names commands whose passing output proves completion.
"""
import argparse
import math
import re
import sys
from pathlib import Path

import check_docs as docs

DEFAULT_BUDGET = 3
DEFAULT_TURNS = 30
VERIFY = 'python tools/verify.py'
HOSTS = ('claude', 'codex')
CODEX_START = 'turn on Persistent mode, then send the line below unchanged as a normal message; see docs/hosts/codex.md'
NO_BLOCKERS = {'', 'none', 'no', '-', 'n/a'}


class GoalError(Exception):
    pass


def field(state, name):
    match = re.search(rf'^\s*(?:[-*]\s*)?{name}:\s*(.*?)\s*$', state, re.M | re.I)
    return match[1] if match else None


def acceptance_commands(state):
    """Commands the plan marks as `Acceptance: `<command>`` lines outside code fences, one per line, in order.

    A line without backticks is a manual criterion. Anything else is ambiguous and refused, never guessed or skipped.
    """
    commands = []
    for _, line in docs.prose_lines(state):
        match = re.match(r'\s*(?:[-*]\s*)?Acceptance:(.*)$', line, re.I)
        if not match or '`' not in match[1]:
            continue
        command = re.fullmatch(r'\s*`\s*([^`\s][^`]*)`[^`]*', match[1])
        if not command:
            raise GoalError('put exactly one command in backticks, directly after "Acceptance:", on each such line; '
                            f'found {line.strip()!r}')
        commands.append(command[1].strip())
    return commands


def manual_criteria(state):
    """Acceptance lines without a command; someone has to judge them."""
    lines = (re.match(r'\s*(?:[-*]\s*)?Acceptance:(.*)$', line, re.I) for _, line in docs.prose_lines(state))
    return [match[1].strip() for match in lines if match and '`' not in match[1] and match[1].strip()]


def check_limits(host, turns, hours):
    if host == 'codex' and turns is not None:
        raise GoalError('--turns is for Claude Code; one Codex turn can last for hours, use --hours')
    if host == 'claude' and hours is not None:
        raise GoalError('--hours is for Codex; use --turns')
    if turns is not None and turns < 1:
        raise GoalError('--turns must be positive')
    if hours is not None and not (math.isfinite(hours) and hours > 0):
        raise GoalError('--hours must be a positive number')


def build(texts, has_ledger=False, turns=None, host='claude', hours=None):
    """Return the host's start line, or raise GoalError when the plan is not ready for an unattended run."""
    check_limits(host, turns, hours)
    errors = docs.check_planning(texts)
    if errors:
        raise GoalError('; '.join(errors))
    plans = docs.active_plans(texts)
    if not plans:
        raise GoalError('no active plan; write one under docs/exec-plans/active/ first')
    if has_ledger:
        raise GoalError('the active plan has a loop ledger; use tools/loop.py, not /goal')
    plan = plans[0]
    state = docs.current_state(plan, texts[plan])
    status, blockers = field(state, 'Status') or '', field(state, 'Blockers')
    if re.search(r'awaiting user|paused', status, re.I):
        raise GoalError(f'plan status is {status!r}; resolve it with the user first')
    if blockers is None or blockers.strip(' .').lower() not in NO_BLOCKERS:
        raise GoalError(f'plan blockers must be none, found {blockers!r}')
    commands = acceptance_commands(state)
    if not commands:
        raise GoalError(f'{plan}: add at least one "Acceptance: `<command>`" line to Current State')
    if VERIFY not in commands:
        commands.append(VERIFY)
    budget = field(state, 'Attempt Budget')
    if budget is not None and not re.fullmatch(r'[1-9]\d*', budget):
        raise GoalError(f'Attempt Budget must be a positive integer, found {budget!r}')
    budget = int(budget or DEFAULT_BUDGET)
    phase = re.search(r'^Roadmap:\s*Phase\s+(\w+)', state, re.M)[1]
    listed = ', '.join(f'`{cmd}`' for cmd in commands)
    if host == 'codex':
        limit = f', or {hours:g} hours have passed since the run started' if hours is not None else ''
        return (f'Complete Phase {phase} plan {plan}: {listed} each exit 0 on the final code. '
                f'Follow docs/autonomous-mode.md: pre-register each approach in the plan and end every attempt with the '
                f'LOOP heartbeat. End the run at its finish line; never run `phase.py finish` without the user. '
                f'Stop as failed when {budget} distinct approaches have failed, a hard gate in AGENTS.md needs the user{limit}.')
    return (f'/goal Phase {phase} plan {plan} is complete: the transcript shows {listed} each exiting 0 '
            f'on the final code. Follow docs/autonomous-mode.md: pre-register each approach in the plan '
            f'and end every turn with the LOOP heartbeat. Stop as failed when {budget} distinct approaches '
            f'have failed, a hard gate in AGENTS.md needs the user, or after {turns or DEFAULT_TURNS} turns.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--host', choices=HOSTS, default='claude', help='host that runs the plan')
    parser.add_argument('--turns', type=int, help=f'Claude Code turn limit, default {DEFAULT_TURNS}')
    parser.add_argument('--hours', type=float, help='Codex time limit, none by default')
    args = parser.parse_args(argv)
    root = docs.ROOT
    try:
        check_limits(args.host, args.turns, args.hours)
        texts = docs.Snapshot(root).texts
        has_ledger = any((root / docs.ACTIVE_DIR).rglob('tasks.json'))
        line = build(texts, has_ledger, args.turns, args.host, args.hours)
        if args.host == 'codex':
            print(f'[goal] {CODEX_START}', file=sys.stderr)
        print(line)
    except (GoalError, ValueError) as error:
        print(f'[goal] {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
