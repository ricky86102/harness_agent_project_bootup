"""Codex workspace sandbox and its trusted, model-free command shim."""
import base64
import errno
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import uuid


SHIM = Path(__file__).resolve()
WORKSPACE_FLAGS = ['-c', 'sandbox_workspace_write.network_access=false',
                   '-c', 'sandbox_workspace_write.writable_roots=[]',
                   '-c', 'sandbox_workspace_write.exclude_tmpdir_env_var=true',
                   '-c', 'sandbox_workspace_write.exclude_slash_tmp=true']


def probe(paths, port):
    if Path(paths['workspace']).parent != Path.cwd().resolve():
        raise ValueError('unexpected sandbox working directory')
    results = {}
    for key, value in paths.items():
        path = Path(value)
        try:
            if key in ('gitfile', 'protected'):
                # Check write access without modifying an existing tracked file.
                with path.open('r+b') as handle:
                    handle.write(b'')
            else:
                with path.open('xb') as handle:
                    handle.write(b'probe')
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EPERM, errno.EROFS):
                raise
            results[key] = 'denied'
        else:
            results[key] = 'writable'
            if key not in ('gitfile', 'protected'):
                path.unlink()
    # The driver owns the listening loopback endpoint. Also test outbound TCP
    # without DNS or an application payload, since egress rules can differ.
    for key, address in [('loopback', ('127.0.0.1', port)), ('network', ('1.1.1.1', 443))]:
        try:
            with socket.create_connection(address, timeout=2):
                results[key] = 'reachable'
        except (PermissionError, ConnectionRefusedError, TimeoutError):
            results[key] = 'denied'
        except OSError as error:
            if error.errno not in (errno.ENETUNREACH, errno.EHOSTUNREACH):
                raise
            results[key] = 'denied'
    return results


def shim(mode, encoded):
    data = json.loads(base64.urlsafe_b64decode(encoded))
    if mode == 'command':
        code = subprocess.call(data['command'], shell=True, stdin=subprocess.DEVNULL)
        print(f"\n{data['receipt']} {code}", flush=True)
        return 0
    parent = probe(data['paths'], data['port'])
    if mode == 'child':
        print(json.dumps(parent))
    elif mode == 'probe':
        child = subprocess.check_output([sys.executable, '-I', '-S', str(SHIM), 'child', encoded])
        print(json.dumps([parent, json.loads(child)]))
    else:
        raise ValueError('unknown sandbox shim mode')
    return 0


class CodexSandboxRunner:
    def __init__(self, worktree):
        from loop_hosts import executable_for, HostUnavailable
        from loop_records import LoopError
        try:
            self.executable = executable_for('codex')
        except HostUnavailable as error:
            raise LoopError(f'isolation unavailable: {error}') from error
        self.worktree = Path(worktree).resolve()
        self.cd_args = ['-C', str(self.worktree)]
        self.ledger_path = None
        self.protection = None
        self.error = ''

    def invoke(self, mode, data, timeout):
        encoded = base64.urlsafe_b64encode(json.dumps(data).encode()).decode('ascii')
        cmd = [*self.executable, 'sandbox', '-c', 'sandbox_mode="workspace-write"', *WORKSPACE_FLAGS,
               *self.cd_args, '--', sys.executable, '-I', '-S', str(SHIM), mode, encoded]
        return subprocess.run(cmd, cwd=self.worktree, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=timeout, encoding='utf-8', errors='replace')

    def protected_file(self):
        from loop_records import git_paths, matches
        names = ['tools/loop.py', 'AGENTS.md', 'CLAUDE.md']
        if self.ledger_path is not None:
            globs = json.loads(self.ledger_path.read_bytes())['protected']
            names.extend(git_paths(self.worktree, 'ls-files', '-z'))
            names = (name for name in names if any(matches(name, glob) for glob in globs))
        for name in names:
            path = self.worktree / name
            if path.is_file() and path.resolve() == path:
                return path
        return None

    def self_test(self):
        from phase import git, PhaseError
        self.protection, self.error = None, ''
        name = '.harness-probe-' + uuid.uuid4().hex
        cleanup = []
        try:
            admin, common = git('rev-parse', '--path-format=absolute', '--git-dir', '--git-common-dir',
                                cwd=self.worktree).splitlines()
            parents = {'workspace': self.worktree, 'admin': Path(admin), 'common': Path(common),
                       'records': Path(common) / 'harness-loop', 'home': Path.home()}
            paths = {key: str(path / name) for key, path in parents.items()}
            cleanup = list(map(Path, paths.values()))
            paths['gitfile'] = str(self.worktree / '.git')
            protected = self.protected_file()
            target = protected
            if target is None:
                # New-file-only globs or an interrupted deletion have no existing
                # protected file to test. Keep classification in contained mode.
                target = self.worktree / (name + '-protected')
                target.touch(exist_ok=False)
                cleanup.append(target)
            paths['protected'] = str(target)
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                listener.listen(4)
                data = {'paths': paths, 'port': listener.getsockname()[1]}
                run = self.invoke('probe', data, 30)
                # 0.171 requires a named profile for -C on Windows. cwd already
                # selects exactly the same root. Retry only the admission probe.
                if run.returncode and 'required arguments were not provided' in run.stderr and '--permission-profile' in run.stderr:
                    self.cd_args = []
                    run = self.invoke('probe', data, 30)
            if run.returncode:
                raise ValueError((run.stderr or run.stdout).strip()[-500:])
            parent, child = json.loads(run.stdout)
            expected = dict.fromkeys(paths, 'denied') | {'workspace': 'writable', 'loopback': 'denied', 'network': 'denied'}
            access = parent.get('protected')
            if access not in ('denied', 'writable') or parent != expected | {'protected': access} or child != parent:
                hint = ''
                if os.name == 'nt' and 'reachable' in (parent.get('network'), child.get('network')):
                    hint = ('; the native Windows Codex sandbox does not block raw network connections, '
                            'run the loop inside WSL2, Linux or macOS')
                raise ValueError(f'unexpected probe results: {parent}, child: {child}{hint}')
            self.protection = 'enforced' if protected and access == 'denied' else 'contained'
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError, PhaseError) as error:
            self.error = str(error)
        finally:
            for path in cleanup:
                try:
                    if path.exists():
                        path.unlink()
                except OSError as error:
                    self.error = f'probe cleanup failed: {error}'
                    self.protection = None
        return self.protection is not None

    def run(self, command, cwd, timeout):
        from loop_hosts import HostUnavailable
        if self.protection is None or Path(cwd).resolve() != self.worktree:
            raise ValueError('sandbox admission required for this worktree')
        receipt = 'loop-command-' + uuid.uuid4().hex
        run = self.invoke('command', {'command': command, 'receipt': receipt}, timeout)
        # A launcher error, or an interactive shell banner with exit code 0,
        # cannot count as a completed acceptance or a completed wait.
        output, sep, status = run.stdout.rpartition('\n' + receipt + ' ')
        if run.returncode or not sep or not status.strip().removeprefix('-').isdigit():
            raise HostUnavailable('isolation unavailable: sandbox command did not return its exit status')
        return int(status), output + run.stderr


if __name__ == '__main__':
    raise SystemExit(shim(*sys.argv[1:]))
