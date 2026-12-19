"""Print the Claude Code /goal condition for the active plan, built from its Current State.

  python tools/goal.py [--turns N]

The plan marks commands with `Acceptance: `<command>`` lines and may set `Attempt Budget: <N>` (default 3).
The /goal evaluator only reads the transcript, so the condition names commands whose passing output proves completion.
"""
import argparse
import re
import sys
from pathlib import Path

import check_docs as docs

DEFAULT_BUDGET = 3
DEFAULT_TURNS = 30
VERIFY = 'python tools/verify.py'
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


def build(texts, has_ledger=False, turns=DEFAULT_TURNS):
    """Return the /goal line, or raise GoalError when the plan is not ready for an unattended run."""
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
    return (f'/goal Phase {phase} plan {plan} is complete: the transcript shows {listed} each exiting 0 '
            f'on the final code. Follow docs/autonomous-mode.md: pre-register each approach in the plan '
            f'and end every turn with the LOOP heartbeat. Stop as failed when {budget} distinct approaches '
            f'have failed, a hard gate in AGENTS.md needs the user, or after {turns} turns.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--turns', type=int, default=DEFAULT_TURNS, help='turn limit written into the condition')
    args = parser.parse_args(argv)
    root = docs.ROOT
    try:
        if args.turns < 1:
            raise GoalError('--turns must be positive')
        texts = docs.Snapshot(root).texts
        has_ledger = any((root / docs.ACTIVE_DIR).rglob('tasks.json'))
        print(build(texts, has_ledger, args.turns))
    except (GoalError, ValueError) as error:
        print(f'[goal] {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
