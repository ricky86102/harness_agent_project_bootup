"""Claude Code PreToolUse guard for Git workflow and unattended loop workers.

Reads the hook payload (JSON) on stdin. Exit 2 blocks the command and shows the reason to the agent.
Commands are split into words first, so quoted text, commit messages and read-only queries are not mistaken for a bypass.
It stops slips, not a determined bypass through a script; the Git hooks and server-side protection remain.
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

SHELLS = {'bash', 'sh', 'zsh', 'dash', 'powershell', 'pwsh', 'cmd', 'eval', 'iex', 'invoke-expression'}
CHANGE_DIRECTORY = {'cd', 'pushd', 'chdir', 'set-location', 'sl'}
HEREDOC = re.compile(r'<<-?[ \t]*(["\']?)([\w.-]+)\1')
HERESTRING = re.compile(r'@(["\'])[ \t]*\r?\n(.*?)\r?\n\1@', re.S)
# Git options whose value is the next word; the value is data, never a flag.
GLOBAL_VALUES = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env', '--exec-path', '--super-prefix'}
VALUES = {
    'commit': {'-m', '-F', '-C', '-c', '-t', '--message', '--file', '--author', '--date', '--template', '--trailer',
               '--reuse-message', '--reedit-message', '--fixup', '--squash', '--cleanup', '--pathspec-from-file'},
    'merge': {'-m', '-F', '-s', '-X', '--message', '--file', '--strategy', '--strategy-option', '--into-name', '--cleanup'},
    'pull': {'-s', '-X', '--strategy', '--strategy-option'},
    'push': {'-o', '--push-option', '--repo', '--receive-pack', '--exec'},
    'clean': {'-e', '--exclude'},
    'config': {'-f', '--file', '--blob', '--type', '--default', '--comment', '--value', '--url'},
}
HOOKED = ('commit', 'merge', 'push', 'pull', 'am', 'rebase')
CONFIG_READS = {'--get', '--get-all', '--get-regexp', '--get-urlmatch', '--list', '-l'}


def program(word):
    return re.split(r'[\\/]', word)[-1].lower().removesuffix('.exe')

def substitution(text, start):
    """End of the $(...) whose body begins at `start`."""
    depth, quote, i = 1, '', start
    while i < len(text):
        char = text[i]
        if char == '\\' and quote != "'":
            i += 1
        elif quote:
            quote = '' if char == quote else quote
        elif char in '"\'':
            quote = char
        elif char in '()':
            depth += 1 if char == '(' else -1
            if not depth:
                return i
        i += 1
    return len(text)

def simple_commands(text):
    """Word lists of every simple command in a Bash or PowerShell command line, including substitutions.

    Quoted text stays inside its word and here-document bodies are dropped, so prose about Git is not mistaken for Git.
    """
    commands, nested, words, word, pending, i = [], [], [], None, [], 0

    def end_word():
        nonlocal word
        if word is not None:
            words.append(word)
            word = None

    def end_command():
        nonlocal words
        end_word()
        if words:
            commands.append(words)
            commands.extend(c for body in nested for c in simple_commands(body))
            nested.clear()
            words = []

    while i < len(text):
        char, rest = text[i], text[i + 1:i + 2]
        if char == '@' and word is None and (match := HERESTRING.match(text, i)):
            word, i = match[2], match.end()
            continue
        if char in '\\`' and re.match(r'\r?\n', text[i + 1:i + 3]):  # line continuation
            i = text.index('\n', i) + 1
            continue
        if char == '\\' and rest and rest in ' \t"\'\\$;&|<>()#':
            word, i = (word or '') + rest, i + 2
            continue
        if char == "'" and (end := text.find("'", i + 1)) >= 0:
            word, i = (word or '') + text[i + 1:end], end + 1
            continue
        if char == '"' and (match := re.compile(r'"((?:[^"\\]|\\.)*)"', re.S).match(text, i)):
            body = match[1]
            at = body.find('$(')
            while at >= 0:
                end = substitution(body, at + 2)
                nested.append(body[at + 2:end])
                at = body.find('$(', end)
            nested.extend(re.findall(r'`([^`]+)`', body))
            word, i = (word or '') + re.sub(r'\\(["\\$`])', r'\1', body), match.end()
            continue
        if char == '$' and rest == '(':
            end = substitution(text, i + 2)
            nested.append(text[i + 2:end])
            word, i = (word or '') + text[i:end + 1], end + 1
            continue
        if char == '`' and (end := text.find('`', i + 1)) >= 0:
            nested.append(text[i + 1:end])
            word, i = (word or '') + text[i:end + 1], end + 1
            continue
        if char == '#' and word is None:
            i = text.find('\n', i)
            if i < 0:
                break
            continue
        if char == '<' and (match := HEREDOC.match(text, i)):
            end_word()
            pending.append(match[2])
            i = match.end()
            continue
        if char == '\n':
            reader = program(words[0]) if words else ''
            end_command()
            for marker in pending:
                close = re.compile(rf'^[ \t]*{re.escape(marker)}[ \t]*\r?$', re.M).search(text, i + 1)
                body, i = text[i + 1:close.start() if close else len(text)], close.end() if close else len(text)
                if reader in SHELLS:
                    commands.extend(simple_commands(body))
            pending = []
        elif char in ';&|(){}':
            if char in '{}' and (word is not None or rest.strip()):  # HEAD@{1}, {a,b}
                word = (word or '') + char
            else:
                end_command()
        elif char in ' \t\r<>':
            end_word()
        else:
            word = (word or '') + char
        i += 1
    end_command()
    return commands

def git_calls(text, folder=''):
    """(directory, global options, subcommand, arguments) of each Git invocation; the directory follows cd and git -C."""
    for words in simple_commands(text):
        names = [program(word) for word in words]
        if names[0] in CHANGE_DIRECTORY:
            target = next((word for word in words[1:] if not word.startswith('-')), '')
            folder = os.path.join(folder, native(target)) if target else folder
        shell = next((i for i, name in enumerate(names) if name in SHELLS), None)
        if shell is not None and 'git' not in names[:shell]:
            for word in [*words[shell + 1:], ' '.join(words[shell + 1:])]:
                if re.search(r'\s', word):
                    yield from git_calls(word, folder)
            continue
        if 'git' not in names:
            continue
        options, rest, directory = [], words[names.index('git') + 1:], folder
        while rest and rest[0].startswith('-'):
            option = rest.pop(0)
            value = rest.pop(0) if option in GLOBAL_VALUES and rest else ''
            options.append((option, value))
            if option == '-C':
                directory = os.path.join(directory, native(value))
        if rest:
            yield directory, options, rest[0], rest[1:]

def native(path):
    """Git Bash writes D:\\x as /d/x."""
    return re.sub(r'^/([A-Za-z])(?=/|$)', r'\1:', path) if os.name == 'nt' else path

def split_arguments(sub, args):
    """(flags, positionals) with option values dropped and short clusters such as -nm split into -n and -m."""
    takes, flags, positionals = VALUES.get(sub, set()), [], []
    rest = iter(args)
    for arg in rest:
        if arg == '--':
            break
        if arg.startswith('--'):
            flags.append(arg)
            if arg in takes:
                next(rest, None)
        elif arg.startswith('-') and len(arg) > 1:
            for at, letter in enumerate(arg[1:], 1):
                flags.append('-' + letter)
                if '-' + letter in takes:
                    if at == len(arg) - 1:
                        next(rest, None)
                    break
                if sub == 'commit' and letter in 'Su':  # an optional value is attached
                    break
        else:
            positionals.append(arg)
    return flags, positionals

def guarded_setting(name):
    name = name.lower()
    if name.startswith('core.hookspath'):
        return 'do not change core.hooksPath; run python tools/runs.py setup.'
    return 'do not change the document reviewer settings.' if name.startswith('harness.review') else None

def config_reason(flags, names):
    if CONFIG_READS & set(flags) or names[:1] in (['get'], ['list']):
        return None
    if len(names) == 1 and not any(flag.startswith(('--unset', '--add', '--replace')) for flag in flags):
        return None  # git config <name> prints the value
    return next(filter(None, map(guarded_setting, names)), None)

def call_reason(options, sub, args, branch, protected, runs):
    """Why one Git invocation is refused, or None."""
    for option, value in options:
        name, _, attached = option.partition('=')
        if name in ('-c', '--config-env') and (reason := guarded_setting(attached or value)):
            return reason
    flags, names = split_arguments(sub, args)
    if sub in HOOKED and (any(flag.startswith('--no-veri') for flag in flags) or sub == 'commit' and '-n' in flags):
        return 'never bypass git hooks (--no-verify, git commit -n).'
    if sub == 'config':
        return config_reason(flags, names)
    if sub == 'update-ref':
        return 'do not move branch refs directly.'
    if sub == 'push' and ('-f' in flags or any(re.match(r'--force(?!-if)', flag) for flag in flags)
                          or any(name.startswith('+') for name in names)):
        return 'no force push.'
    if sub in ('merge', 'pull') and '--allow-unrelated-histories' in flags:
        return 'the main and runs branches never merge.'
    if sub == 'clean' and flags.count('-f') + flags.count('--force') >= 2:
        return 'git clean with a double force deletes nested worktrees such as runs/.'
    if sub in ('switch', 'checkout') and branch == runs and '--' not in args:
        return f'the runs worktree stays on {runs}; do phase work with python tools/phase.py start <slug>.'
    if sub == 'merge' and branch in protected:
        if {'--squash', '--abort', '--continue', '--quit'} & set(flags):
            return None
        if '--ff-only' in flags and not any(re.search(r'(?:^|/)(?:phase|fix)/', name) for name in names):
            return None
        return (f'{branch} accepts only squash merges; run python tools/phase.py finish "<summary>" '
                '(or git pull --ff-only / --rebase to sync a remote).')
    return None

def blocked_reason(command, branch, protected, runs='runs', branch_at=None):
    """Return why the command is refused, or None. `branch_at` resolves the branch of a directory other than the current one."""
    for directory, options, sub, args in git_calls(command):
        there = branch_at(directory) if directory and branch_at else ''
        if reason := call_reason(options, sub, args, there or branch, protected, runs):
            return reason
    return None

def branch_in(cwd):
    def lookup(directory):
        path = Path(cwd or '.', directory).expanduser()
        return guard.current_branch(path) if path.is_dir() else ''
    return lookup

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
                                    guard.runs_branch(cwd), branch_in(cwd))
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
