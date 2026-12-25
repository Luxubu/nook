"""Programs on this Mac that repos list in .nook/apps.yml: ones macOS keeps running, and ones you open when you need them.

The ones macOS runs are only looked at. Nook never starts or stops them, and reads none of what they
write: only when they last wrote it.
"""
import json
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

from . import config, control, db, deploy, folders, gitops, monitor
from .proc import kill_group

READY = 120          # seconds a program may take to answer on its port
LAUNCHD = f"gui/{os.getuid()}"
_good = {}           # repo name -> its programs, from the last file that could be read
_procs = {}          # key -> Popen, for those this Nook started
_lock = threading.Lock()


# ---------- .nook/apps.yml ----------

FIELDS = {"background": {"active", "within"}, "program": {"port"}, "open": set()}


def parse(name, a, need):
    """One entry that is a program. need(ok, message) raises if it isn't right."""
    kind = next(k for k in FIELDS if k in a)
    extra = set(a) - {kind, "about", "folder"} - FIELDS[kind]
    need(not extra, f"“{name}” has “{kind}”, so it can't have “{next(iter(extra), '')}”.")
    need(len(name) <= 80, "The name of a program can have at most 80 characters.")
    value, about = a[kind], a.get("about")
    need(isinstance(value, str) and value.strip(), f"“{kind}” of “{name}” must be some text.")
    need(about is None or isinstance(about, str) and len(about) <= 300, f"The about text of “{name}” must be at most 300 characters.")
    out = {"kind": kind, "about": about and about.strip(), "folder": _path(a.get("folder"), f"“folder” of “{name}”", need)}
    if kind == "background":
        need(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", value), f"“background” of “{name}” must be the label that macOS runs it under.")
        active, within = a.get("active"), a.get("within")
        need((active is None) == (within is None), f"“{name}” needs both active and within, or neither.")
        need(active is None or isinstance(active, str) and active.startswith(("/", "~/")), f"“active” of “{name}” must be a full path, such as ~/Library/Logs/my.log.")
        need(within is None or type(within) is int and 2 <= within <= 10080, f"“within” of “{name}” must be a number of minutes, 2 or more.")
        out.update(label=value, active=active, within=within)
    elif kind == "program":
        port = a.get("port")
        need(port is None or type(port) is int and 1 <= port <= 65535, f"“port” of “{name}” must be a port number.")
        out.update(run=value, port=port)
    else:
        path = _path(value, f"“open” of “{name}”", need)
        need(path and path.endswith((".xcodeproj", ".xcworkspace")), f"“open” of “{name}” must be an Xcode project in this repo.")
        out.update(path=path)
    return out


def _path(p, where, need):
    if p is None:
        return ""
    try:
        need(isinstance(p, str) and not p.startswith("/"), f"{where} must be a path inside the repo.")
        return gitops.clean_path(p)
    except gitops.GitError:
        need(False, f"{where} must be a path inside the repo.")


def listed(kinds):
    """[(key, repo row, commit, name, entry)]. A push that breaks the file must not make a watched program disappear."""
    out = []
    for r in db.q("SELECT id,name,allow_buttons FROM repos WHERE status='ready' ORDER BY name"):
        sha, apps, error = control.read(r)
        if not error:
            _good[r["name"]] = (sha, {n: a["program"] for n, a in apps.items() if a["program"]})
        sha, mine = _good.get(r["name"], (sha, {}))
        out += [(f"{'background' if p['kind'] == 'background' else 'program'}:{r['name']}:{n}", r, sha, n, p) for n, p in mine.items() if p["kind"] in kinds]
    return out


# ---------- run by macOS ----------

def look(p, since):
    """How a background program is doing. Quiet time counts from `since` at the earliest: while the Mac slept, nothing could be done."""
    out = {"state": "up", "note": None, "at": None, "seen": None, "absent": False}
    try:
        got = subprocess.run(["/bin/launchctl", "print", f"{LAUNCHD}/{p['label']}"], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return {**out, "state": "unknown", "note": "macOS didn't say how it is doing."}
    if got.returncode == 113:
        return {**out, "state": "down", "note": "macOS isn't set to run it: it was turned off or removed.", "absent": True}
    if got.returncode:
        return {**out, "state": "unknown", "note": "macOS didn't say how it is doing."}
    said = dict(m.groups() for m in re.finditer(r"^\t(state|pid|last exit code) = (.*)$", got.stdout.decode("utf-8", "replace"), re.M))
    if said.get("state") != "running":
        code = re.match(r"-?\d+", said.get("last exit code", ""))
        return {**out, "state": "down", "note": f"It stopped with error code {code[0]}." if code and code[0] != "0" else "It stopped."}
    out["at"] = _started(said.get("pid"))
    if p["active"]:
        try:
            out["seen"] = os.stat(os.path.expanduser(p["active"])).st_mtime
        except FileNotFoundError:
            pass
        except OSError:
            return {**out, "note": "Nook isn't allowed to see when it was last active, only that it is running."}
        if time.time() - max(out["seen"] or 0, since) > p["within"] * 60:
            when = time.strftime("since %H:%M on %-d %B", time.localtime(out["seen"])) if out["seen"] else "that Nook can see"
            return {**out, "state": "down", "note": f"It is running, but has done nothing {when}."}
    return out


def _started(pid):
    text = pid and subprocess.run(["/bin/ps", "-o", "lstart=", "-p", pid], capture_output=True, env={"LC_ALL": "C"}).stdout.decode().strip()
    try:
        return time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y")) if text else None
    except ValueError:
        return None


# ---------- opened when needed ----------

def _mine(key):
    """The process group Nook started for this program, if it still runs. It is remembered, in case Nook is force-quit."""
    p = _procs.get(key)
    if p:
        if p.poll() is None:
            return p.pid
        with _lock:
            _procs.pop(key, None)
        _forget(key)
        return None
    old = monitor.setting("programs", {}).get(key)
    return old["pid"] if old and old["start"] and deploy._pid_start(old["pid"]) == old["start"] else None


def _remember(key, pid):
    monitor.set_setting("programs", {**monitor.setting("programs", {}), key: {"pid": pid, "start": deploy._pid_start(pid), "at": time.time()}})


def _forget(key):
    kept = monitor.setting("programs", {})
    if kept.pop(key, None):
        monitor.set_setting("programs", kept)


def overview():
    out, kept = [], monitor.setting("programs", {})
    for key, r, sha, name, p in listed(("program", "open")):
        item = {"key": key, "kind": p["kind"], "name": name, "repo": r["name"], "sha": sha, "about": p["about"], "folder": p["folder"], "path": p.get("path"),
                "port": p.get("port"), "state": "stopped", "since": None, "locked": p["kind"] == "program" and not r["allow_buttons"], "busy": control.busy(key), "result": None}
        if p["kind"] == "program":
            if _mine(key):
                item.update(state="up", since=kept.get(key, {}).get("at"))
            elif p["port"] and not item["busy"] and deploy.port_busy(p["port"]):
                item["state"] = "elsewhere"
        last = control.last(key)
        if last and not (last["ok"] and item["state"] != "up"):   # "Started." is old news once it has ended
            item["result"] = {"ok": last["ok"], "text": last["text"], "at": last["at"], "output": bool(last["log"])}
        out.append(item)
    return out


def _place(repo, inside):
    """A path in the folder where the repo is worked on: what a program needs may be installed there, and isn't in git."""
    mine = [f for f in folders.info(db.one("SELECT * FROM repos WHERE id=?", repo["id"]))["folders"] if f["direct"]]
    if not mine:
        raise control.ControlError(f"There is no folder for {repo['name']} on this Mac. Clone it first: its page in Nook has the command.")
    top = Path(mine[0]["path"]).resolve()
    path = (top / inside).resolve()
    if path != top and top not in path.parents:
        raise control.ControlError("That path leads out of the repo's folder.")
    if not path.exists():
        raise control.ControlError(f"There is no {inside} in {mine[0]['shown']}. Pull the newest version there, then try again.")
    return path


def do(key, action, sha):
    found = next((x for x in listed(("program", "open")) if x[0] == key), None)
    if not found:
        raise control.ControlError("That program is no longer listed.")
    _, repo, now, _, p = found
    if p["kind"] == "open" and action == "open":
        return folders._run_open([str(_place(repo, p["path"]))])
    if p["kind"] != "program" or action not in ("start", "stop"):
        raise control.ControlError("That can't be done with this program.")
    if action == "stop":
        return control.begin(key, "Stopping…", "Stopped", lambda cancel: _stop(key))
    if not repo["allow_buttons"]:
        raise control.ControlError(control.NOT_ALLOWED)
    if now != sha:   # what was on screen may not be what would run
        raise control.ControlError("This program has just been changed by a push. Look at it again, then try once more.")
    if _mine(key):
        raise control.ControlError("It is running already.")
    if p["port"] and deploy.port_busy(p["port"]):
        raise control.ControlError(f"Port {p['port']} is being used by another program on this Mac.")
    folder = _place(repo, p["folder"])
    control.begin(key, "Starting…", "Started", lambda cancel: (None, _start(key, p, folder, cancel)))


def _start(key, p, folder, cancel):
    name = f"{re.sub(r'[^A-Za-z0-9_.-]', '_', key)}.log"
    path = config.LOGS / "buttons" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        proc = subprocess.Popen(["/bin/bash", "-c", p["run"]], cwd=folder, env={**deploy.mac_env(), "NOOK": "true", "PYTHONUNBUFFERED": "1"},
                                stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)
    with _lock:
        _procs[key] = proc
    _remember(key, proc.pid)
    began, problem = time.time(), None
    while not problem:
        if cancel.is_set():
            problem = "It was stopped because Nook closed."
        elif proc.poll() is not None:
            said = [x for x in path.read_text("utf-8", "replace").splitlines() if x.strip()]
            problem = said[-1][:400] if said else f"It ended right away, with code {proc.returncode}."
        elif deploy.port_busy(p["port"]) if p["port"] else time.time() - began > 2:
            return name
        elif time.time() - began > READY:
            problem = f"It didn't answer on port {p['port']} within {READY // 60} minutes, so it was stopped."
        else:
            time.sleep(0.25)
    _stop(key)
    e = control.ControlError(problem)
    e.log = name
    raise e


def _stop(key):
    pid = _mine(key)
    with _lock:
        proc = _procs.pop(key, None)
    if proc:
        kill_group(proc, 10)
    elif pid:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, sig)
            except (ProcessLookupError, PermissionError):
                break
            end = time.time() + 10
            while time.time() < end and deploy._pid_start(pid):
                time.sleep(0.2)
    _forget(key)


def shutdown():
    """What Nook started stops with it, like the apps it runs."""
    for key in list(_procs):
        _stop(key)
