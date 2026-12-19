"""Claude Code PreToolUse guard for Git workflow and unattended loop workers.

Reads the hook payload (JSON) on stdin. Exit 2 blocks the command and shows the reason to the agent.
"""
import json
import os
from pathlib import Path
import re
import shlex
import sys
from urllib.parse import urlsplit

import git_guard as guard
from loop_records import matches

GIT = r'\bgit\b[^\n;&|]*'
RULES = (
    (r'--no-verify\b', 'never bypass git hooks (--no-verify).'),
    (GIT + r'\bcommit\b[^\n;&|]*\s-[A-Za-z]*n[A-Za-z]*(?=\s|$)', 'never bypass git hooks (git commit -n).'),
    (r'core\.hooksPath', 'do not change core.hooksPath; run python tools/runs.py setup.'),
    (GIT + r'\bupdate-ref\b', 'do not move branch refs directly.'),
    (GIT + r'\bpush\b[^\n;&|]*(?:\s--force(?:-with-lease)?\b|\s-f\b|\s\+\S)', 'no force push.'),
    (r'--allow-unrelated-histories\b', 'the main and runs branches never merge.'),
    (r'\bharness\.review', 'do not change the document reviewer settings.'),
)
MERGE = re.compile(GIT + r'\bmerge(?![-\w])([^\n;&|]*)')
SWITCH = re.compile(GIT + r'\b(?:switch|checkout)\b([^\n;&|]*)')
CLEAN = re.compile(GIT + r'\bclean\b([^\n;&|]*)')

def blocked_reason(command, branch, protected, runs='runs'):
    """Return why the command is refused, or None."""
    for pattern, reason in RULES:
        if re.search(pattern, command):
            return reason
    for match in CLEAN.finditer(command):
        flags = ''.join(re.findall(r'(?:^|\s)-([A-Za-z]+)', match[1]))
        if flags.count('f') + match[1].count('--force') >= 2:
            return 'git clean with a double force deletes nested worktrees such as runs/.'
    if branch == runs:
        for match in SWITCH.finditer(command):
            if not re.search(r'(?:^|\s)--(?:\s|$)', match[1]):
                return f'the runs worktree stays on {runs}; do phase work with python tools/phase.py start <slug>.'
    if branch in protected:
        for match in MERGE.finditer(command):
            args = match[1]
            if re.search(r'--(?:squash|abort|continue|quit)\b', args):
                continue
            if '--ff-only' in args and not re.search(r'\b(?:phase|fix)/', args):
                continue
            return (f'{branch} accepts only squash merges; run python tools/phase.py finish "<summary>" '
                    '(or git pull --ff-only / --rebase to sync a remote).')
    return None

SENSITIVE = re.compile(
    r'''(?<![\w.-])(\.ssh|\.gnupg|\.env[^/\s"';&|<>]*|\.netrc|_netrc|\.npmrc|\.pypirc|'''
    r'''\.git-credentials|\.codex/auth\.json|\.claude/\.credentials\.json|\.aws/credentials|'''
    r'''\.docker/config\.json|\.kube/config|gcloud/application_default_credentials\.json)(?=$|[/\s"';&|()<>])''', re.I)
NETWORK = re.compile(r'(?<![\w.-])(curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|nc|ssh|scp|ftp)'
                     r'(?:\.exe)?(?![\w.-])', re.I)


def allowed_network(command, match, allowed):
    # Approve only a simple invocation whose destinations can all be identified.
    # Options that change routing, shell expansions and compound commands stay denied.
    if not allowed or re.search(r'''[;&|$<>%\x60(){}\r\n\\]''', command):
        return False
    try:
        words = shlex.split(command)
        if not words or NETWORK.fullmatch(words[0]) is None:
            return False
        kind = match[1].lower()
        hosts = []
        for word in words[1:]:
            if word in ('-s', '-S', '-fsS', '-f', '--silent', '-Uri', '-q'):
                continue
            if word.startswith('-'):
                return False
            if kind == 'nc' and word.isdecimal() and hosts:
                continue
            if '://' in word:
                url = urlsplit(word)
            elif kind in ('ssh', 'scp', 'ftp', 'nc'):
                url = urlsplit('//' + word.split(':', 1)[0])
            else:
                url = urlsplit('//' + word)
            if not url.hostname or url.hostname.lower() not in allowed:
                return False
            hosts.append(url.hostname)
        return bool(hosts)
    except ValueError:
        return False


def loop_denial(tool, fields, cwd):
    command = fields.get('command', '')
    raw = fields.get('file_path', '')
    if tool in ('Read', 'Edit', 'Write') and raw:
        root = Path(os.environ.get('HARNESS_LOOP_ROOT', cwd or '.')).resolve()
        requested = Path(cwd or root) / Path(raw).expanduser()
        for path in (Path(os.path.abspath(requested)), requested.resolve()):
            target = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.as_posix()
            if tool == 'Read':
                sensitive = SENSITIVE.search(path.as_posix().replace('\\', '/'))
                if sensitive:
                    return target, 'credential read'
            else:
                if not path.is_relative_to(root):
                    return target, 'write outside worktree'
                globs = json.loads(os.environ['HARNESS_LOOP_PROTECTED'])
                if any(matches(os.path.normcase(target).replace('\\', '/'),
                               os.path.normcase(g).replace('\\', '/')) for g in globs):
                    return target, 'protected path'
    if command:
        sensitive = SENSITIVE.search(command.replace('\\', '/'))
        if sensitive:
            return sensitive[1], 'credential read'
        network = NETWORK.search(command)
        if network:
            allowed = {s.strip().lower() for s in os.environ.get('HARNESS_LOOP_ALLOWED_HOSTS', '').split(',') if s.strip()}
            if not allowed_network(command, network, allowed):
                return network[1], 'network destination not allowed'
    return None


def main():
    loop = os.environ.get('HARNESS_LOOP') == '1'
    denial = None
    try:
        payload = json.load(sys.stdin)
        fields = payload.get('tool_input') or {}
        command = fields.get('command') or ''
        tool = payload.get('tool_name') or 'Bash'
        cwd = payload.get('cwd') or None
    except (AttributeError, ValueError):
        if not loop:
            return 0
        tool, command, denial = 'guard', '', ('guard', 'malformed hook payload')
    if loop and not denial:
        try:
            denial = loop_denial(tool, fields, cwd)
        except (KeyError, TypeError, ValueError, RuntimeError, OSError) as error:
            denial = ('guard', f'cannot check loop policy: {type(error).__name__}')
    if not denial and 'git' in command:
        try:
            reason = blocked_reason(command, guard.current_branch(cwd), guard.protected_branches(cwd),
                                    guard.runs_branch(cwd))
        except OSError:
            reason = 'cannot check Git policy' if loop else None
        if reason:
            denial = ('git', reason)
    if denial:
        target, reason = denial
        if loop:
            try:
                with Path(os.environ['HARNESS_LOOP_DENIALS']).open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps({'tool': tool, 'target': target, 'reason': reason}) + '\n')
            except (KeyError, OSError) as error:
                print(f'Cannot record loop denial: {error}', file=sys.stderr)
        print(f'Blocked by tools/agent_guard.py: {reason} See docs/work-modes.md.', file=sys.stderr)
        return 2
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
