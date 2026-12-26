"""Tells requests from containers apart from those of programs on this Mac.

On a Mac, containers run in a virtual machine, and a program of the Docker app passes their
connections on. So who owns a connection says where it came from, whichever Docker app it is.
"""
import ctypes
import os
import subprocess
import sys
import time

from . import deploy

# How the programs that pass connections on are called, or the app they are in. In lower case.
KNOWN = ("docker.app", "com.docker", "vpnkit", "orbstack", "colima", "limactl", "podman", "gvproxy", "vfkit", "krunkit",
         "rancher desktop", "qemu-system", "com.apple.virtualization")
_engine = {"at": 0, "homes": frozenset()}


def _lsof(what):
    """[(pid, name)] of the open files that match."""
    try:
        out = subprocess.run(["/usr/sbin/lsof", "-nP", "-Fpn", what], capture_output=True, timeout=10).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return []
    found, pid = [], None
    for line in out.splitlines():
        if line[:1] == "p":
            pid = int(line[1:])
        elif line[:1] == "n":
            found.append((pid, line[1:]))
    return found


def _path(pid):
    """The program's file, from macOS itself: a program can change the name that ps shows."""
    buf = ctypes.create_string_buffer(4096)
    return os.fsdecode(buf.value) if ctypes.CDLL(None).proc_pidpath(pid, buf, len(buf)) > 0 else None


def _home(path):
    """The app that a program is part of, or the program itself."""
    head, app, _ = path.partition(".app/")
    return head + ".app" if app else path


def _known(path):
    parts = path.lower().split("/")
    return any(p.startswith(KNOWN) for p in parts if p.endswith(".app") or p is parts[-1])


def engine():
    """What answers on the Docker socket in use. This finds Docker apps that KNOWN doesn't have."""
    if time.time() - _engine["at"] > 60:
        code, out = deploy.docker("context", "inspect", "-f", "{{.Endpoints.docker.Host}}", timeout=5)
        sock = out.removeprefix("unix://") if code == 0 and out.startswith("unix://") else None
        paths = [_path(pid) for pid in {pid for pid, _ in _lsof(os.path.realpath(sock))}] if sock else []
        _engine.update(at=time.time(), homes=frozenset(_home(p) for p in paths if p))
    return _engine["homes"]


def from_container(port):
    """Whether a container opened the connection from this port. None if there is no telling."""
    if sys.platform != "darwin":     # only Nook's own browser tests run elsewhere
        return False
    paths = [_path(pid) for pid in {pid for pid, name in _lsof(f"-iTCP@127.0.0.1:{port}") if name.startswith(f"127.0.0.1:{port}->")}]
    if any(p and (_known(p) or _home(p) in engine()) for p in paths):
        return True
    return False if paths and all(paths) else None
