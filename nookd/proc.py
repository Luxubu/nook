"""Runs commands with live logs, hidden secrets, cancel and time limits."""
import codecs
import os
import select
import signal
import subprocess
import threading
import time

MAX_LOG = 10 * 1024 * 1024


class Cancelled(Exception):
    pass


class TimedOut(Exception):
    pass


class Log:
    """Append-only log file that replaces secret values with ***."""

    def __init__(self, path, secrets=()):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(path, "ab")
        self.size = self.f.tell()
        self.lock = threading.Lock()
        found = set()
        for s in secrets:
            for part in [s, *s.splitlines()]:
                if len(part.strip()) >= 3:
                    found.add(part.strip())
        self.secrets = sorted(found, key=len, reverse=True)

    def write(self, text):
        for s in self.secrets:
            text = text.replace(s, "***")
        data = text.encode("utf-8", "replace")
        with self.lock:
            if self.size > MAX_LOG:
                return
            self.size += len(data)
            if self.size > MAX_LOG:
                data += b"\n[Log cut off here: it passed 10 MB.]\n"
            self.f.write(data)
            self.f.flush()

    def line(self, text):
        self.write(text.rstrip("\n") + "\n")

    def close(self):
        self.f.close()

    def may_split_secret(self, text):
        return any(text.endswith(s[:n]) for s in self.secrets for n in range(1, len(s)))


def kill_group(p, grace=5):
    for sig, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, 5)):
        try:
            os.killpg(p.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            p.wait(wait)
            return
        except subprocess.TimeoutExpired:
            continue


def stream(cmd, log, cancel, deadline=None, env=None, cwd=None):
    """Run a command, copy its output to the log as it appears, and return its exit code."""
    if cancel.is_set():
        raise Cancelled()
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         env=env, cwd=cwd, start_new_session=True)
    fd, dec, pending, ended = p.stdout.fileno(), codecs.getincrementaldecoder("utf-8")("replace"), "", None
    try:
        while True:
            if cancel.is_set():
                raise Cancelled()
            if deadline and time.time() > deadline:
                raise TimedOut()
            ready, _, _ = select.select([fd], [], [], 0.25)
            if ready:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                pending += dec.decode(chunk)
                cut = max(pending.rfind("\n"), pending.rfind("\r")) + 1
                if cut:
                    log.write(pending[:cut])
                    pending = pending[cut:]
            elif pending and not log.may_split_secret(pending):
                log.write(pending)
                pending = ""
            # A background child can keep the pipe open after the command itself has ended.
            if not ready and p.poll() is not None:
                ended = ended or time.time()
                if time.time() - ended > 1:
                    break
        while p.poll() is None:
            if cancel.is_set():
                raise Cancelled()
            if deadline and time.time() > deadline:
                raise TimedOut()
            time.sleep(0.05)
        return p.returncode
    except (Cancelled, TimedOut):
        kill_group(p)
        raise
    finally:
        if pending:
            log.write(pending)
        if ended:
            kill_group(p, 1)
        p.stdout.close()
