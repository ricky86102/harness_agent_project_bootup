"""Supervise blocking adapter calls and their descendant processes."""
from contextlib import contextmanager
import json
import multiprocessing
import os
from pathlib import Path
import signal
import subprocess
import threading
import time

from loop_hosts import HostUnavailable

SPAWN = multiprocessing.get_context('spawn')


class Stopped(Exception):
    pass


def watch_parent(channel):
    # On POSIX a session survives its parent. EOF also covers abrupt driver exit.
    try:
        channel.recv_bytes()
    except (EOFError, OSError):
        os.killpg(os.getpgrp(), signal.SIGKILL)


def adapter_child(channel, method, args):
    if os.name != 'nt':
        os.setsid()
    # No adapter or descendants may start before containment is ready.
    channel.recv_bytes()
    if os.name != 'nt':
        threading.Thread(target=watch_parent, args=(channel,), daemon=True).start()
    try:
        payload = json.dumps(['result', method(*args)], ensure_ascii=False)
    except HostUnavailable as error:
        payload = json.dumps(['unavailable', str(error)])
    except subprocess.TimeoutExpired:
        payload = json.dumps(['stopped', 'timeout'])
    except Exception as error:
        payload = json.dumps(['error', f'{type(error).__name__}: {error}'])
    channel.send_bytes(payload.encode('utf-8'))
    # Keep the process group leader alive until the driver tears down the whole tree.
    threading.Event().wait()


@contextmanager
def windows_job(process):
    """Attach the waiting child to a kill-on-close Job Object before releasing it."""
    import ctypes as c
    from ctypes import wintypes as w

    class Limits(c.Structure):
        _fields_ = [('process_time', c.c_int64), ('job_time', c.c_int64), ('flags', w.DWORD),
                    ('min_working_set', c.c_size_t), ('max_working_set', c.c_size_t), ('processes', w.DWORD),
                    ('affinity', c.c_size_t), ('priority', w.DWORD), ('scheduling', w.DWORD)]

    class ExtendedLimits(c.Structure):
        _fields_ = [('basic', Limits), ('io_counters', c.c_uint64 * 6), ('memory_limits', c.c_size_t * 4)]

    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [c.c_void_p, w.LPCWSTR]
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise c.WinError(c.get_last_error())
    try:
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits)):
            raise c.WinError(c.get_last_error())
        if not kernel.AssignProcessToJobObject(job, process.sentinel):
            raise c.WinError(c.get_last_error())
        yield
    finally:
        kernel.CloseHandle(job)


@contextmanager
def process_tree(process):
    if os.name == 'nt':
        with windows_job(process):
            yield
    else:
        try:
            yield
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass  # The child has not yet called setsid().


def supervised(method, args, pause, timeout, pulse=None):
    """Run a host or runner call under a deadline, with cancellation independent of the adapter."""
    start = time.monotonic()

    def remaining():
        elapsed = time.monotonic() - start
        if pulse:
            pulse(elapsed)
        if pause.exists():
            raise Stopped('PAUSE')
        if elapsed >= timeout:
            raise Stopped('timeout')
        return timeout - elapsed

    remaining()
    parent, child = SPAWN.Pipe()
    process = SPAWN.Process(target=adapter_child, args=(child, method, args))
    try:
        process.start()
        child.close()
        with process_tree(process):
            remaining()
            parent.send_bytes(b'start')
            while True:
                if parent.poll(min(0.1, remaining())):
                    kind, value = json.loads(parent.recv_bytes())
                    remaining()
                    if kind == 'unavailable':
                        raise HostUnavailable(value)
                    if kind == 'stopped':
                        raise Stopped(value)
                    if kind == 'error':
                        raise Stopped('adapter error: ' + value)
                    return value
    except (EOFError, BrokenPipeError) as error:
        raise Stopped('adapter exited without a result') from error
    finally:
        child.close()
        parent.close()
        if process.pid is not None:
            # Also covers setup failure before the child entered its group/job.
            if process.is_alive():
                process.kill()
            process.join()
            process.close()


class FakeHost:
    """One script entry per launch: optional edits and delay, then a result."""
    def __init__(self, steps):
        self.steps = steps
        self.calls = SPAWN.Value('i', 0)

    def launch(self, role, model, effort, prompt, cwd, timeout):
        with self.calls.get_lock():
            index = self.calls.value
            self.calls.value += 1
        step = self.steps[index]
        for name, content in step.get('edits', {}).items():
            path = Path(cwd, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            if content is None:
                path.unlink()
            else:
                path.write_text(content, encoding='utf-8')
        time.sleep(step.get('delay', 0))
        return step['result']


class TestRunner:
    """Unisolated test double, injectable in tests only. Never selected by the CLI."""
    def self_test(self):
        return True

    def run(self, command, cwd, timeout):
        result = subprocess.run(command, shell=True, cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', timeout=timeout)
        return result.returncode, result.stdout
