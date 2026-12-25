"""Starts, stops and restarts Docker apps, and runs the buttons an app brings in its repo's .nook/apps.yml."""
import json
import re
import shutil
import subprocess
import threading
import time
import uuid

import yaml

from . import config, db, deploy, gitops, monitor, programs
from .proc import Cancelled, Log, TimedOut, stream

FILE = ".nook/apps.yml"
LIMIT = 900        # the longest a button may run, in seconds
_lock = threading.Lock()
_busy = {}         # key -> {"text", "cancel"}
_last = {}         # key -> how the last action ended
_files = {}        # repo name -> (commit, parsed, error)
_files_at = {"at": 0, "data": []}


class ControlError(Exception):
    pass


# ---------- .nook/apps.yml ----------

def parse(source):
    """{app name: {"start": command or None, "stop": command or None, "buttons": [{"name", "run", "confirm"}],
    "program": None, or what programs.parse gives}}"""
    def need(ok, msg):
        if not ok:
            raise ControlError(msg)

    def command(v, where):
        need(isinstance(v, str) and v.strip(), f"{where} must be a command.")
        return v
    try:
        doc = yaml.safe_load(source)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        raise ControlError(f"This isn't valid YAML{f' (line {mark.line + 1})' if mark else ''}.")
    need(isinstance(doc, dict) and set(doc) == {"apps"} and isinstance(doc["apps"], dict), "The file must have one top-level key, “apps”, with your apps in it.")
    out = {}
    for name, a in doc["apps"].items():
        name = str(name)
        need(isinstance(a, dict), f"“{name}” must have start, stop or buttons in it.")
        if a.keys() & programs.FIELDS.keys():
            out[name] = {"start": None, "stop": None, "buttons": [], "program": programs.parse(name, a, need)}
            continue
        need(not set(a) - {"start", "stop", "buttons"}, f"“{name}” can have start, stop and buttons, not “{next(iter(set(a) - {'start', 'stop', 'buttons'}), '')}”.")
        need(("start" in a) == ("stop" in a), f"“{name}” needs both start and stop, or neither.")
        buttons = a.get("buttons") or []
        need(isinstance(buttons, list) and len(buttons) <= 12, f"The buttons of “{name}” must be a list of at most 12.")
        found = []
        for b in buttons:
            need(isinstance(b, dict) and not set(b) - {"name", "run", "confirm"}, f"A button of “{name}” can have name, run and confirm only.")
            label = b.get("name")
            need(isinstance(label, str) and 0 < len(label.strip()) <= 40, f"Each button of “{name}” needs a name of at most 40 characters.")
            need(label.strip() not in [x["name"] for x in found], f"“{name}” has two buttons called “{label}”.")
            need(b.get("confirm") is None or isinstance(b["confirm"], str) and len(b["confirm"]) <= 400, f"The confirm text of “{label}” must be at most 400 characters.")
            found.append({"name": label.strip(), "run": command(b.get("run"), f"“run” of the button “{label}”"), "confirm": b.get("confirm")})
        out[name] = {"start": command(a["start"], f"“start” of “{name}”") if "start" in a else None,
                     "stop": command(a["stop"], f"“stop” of “{name}”") if "stop" in a else None, "buttons": found, "program": None}
    return out


def read(repo):
    """(commit, apps, error) from the repo's default branch."""
    sha = gitops.try_resolve(repo["name"], "HEAD")
    if not sha:
        return None, {}, None
    old = _files.get(repo["name"])
    if old and old[0] == sha:
        return old
    apps, error = {}, None
    try:
        if "apps.yml" in gitops.files(repo["name"], sha, ".nook"):
            apps = parse(gitops.blob(repo["name"], sha, FILE).decode("utf-8", "replace"))
    except (ControlError, gitops.GitError) as e:
        error = str(e)
    _files[repo["name"]] = (sha, apps, error)
    return _files[repo["name"]]


def offers(fresh=False):
    """[(repo row, commit, apps)] for every repo that has the file."""
    if fresh or time.time() - _files_at["at"] > 3:
        data = []
        for r in db.q("SELECT id,name,allow_buttons FROM repos WHERE status='ready' ORDER BY name"):
            sha, apps, _ = read(r)
            if apps:
                data.append((r, sha, apps))
        _files_at.update(at=time.time(), data=data)
    return _files_at["data"]


def for_app(v, fresh=False):
    """What repos offer for one app: [(repo row, commit, entry)]. Nook's own apps only listen to their own repo."""
    return [(r, sha, apps[v["name"]]) for r, sha, apps in offers(fresh) if v["name"] in apps and (v["kind"] != "nook" or v["repo"] == r["name"])]


# ---------- doing one thing at a time per app ----------

def busy(key):
    b = _busy.get(key)
    return b["text"] if b else None


def last(key):
    return _last.get(key)


def output(key):
    r = _last.get(key)
    try:
        return r and r["log"] and (config.LOGS / "buttons" / r["log"]).read_text("utf-8", "replace")[-200_000:]
    except OSError:
        return None


def begin(key, text, done, work, off=None):
    """Run work(cancel) in the background. It returns None, or a remark to show; it raises ControlError if it fails."""
    cancel = threading.Event()
    with _lock:
        if key in _busy:
            raise ControlError("Something is being done with this app already. Try again in a moment.")
        _busy[key] = {"text": text, "cancel": cancel}
        _last.pop(key, None)

    def go():
        ok, words, log = False, "", None
        try:
            ok, words, log = True, *(work(cancel) or (None, None))
        except ControlError as e:
            words, log = str(e), getattr(e, "log", None)
        except Exception as e:
            words = f"Something went wrong inside Nook: {e!r}"
        if ok and off is not None:
            db.ex("UPDATE watch SET off=? WHERE key=?", int(off), key)
        _last[key] = {"ok": ok, "text": f"{done}. {words}" if ok and words else f"{done}." if ok else words, "at": time.time(), "log": log}
        _busy.pop(key, None)
        monitor.settled(key)
    threading.Thread(target=go, daemon=True).start()


# ---------- Docker apps ----------

def group(key):
    kind, _, name = key.partition(":")
    found = monitor.containers()
    if found is None:
        raise ControlError("Docker isn't running. Open Docker Desktop, then try again.")
    got = [c for c in found if (c["project"] == name if kind == "compose" else not c["project"] and c["name"] == name)]
    if not got:
        raise ControlError("That app is no longer there.")
    return got


def in_order(cs):
    """What others need comes first."""
    left, out = sorted(cs, key=lambda c: c["name"]), []
    while left:
        names = {c["service"] for c in left}
        ready = [c for c in left if not any(d in names and d != c["service"] for d, _ in c["needs"])] or left   # a circle: any order
        out += ready
        left = [c for c in left if c not in ready]
    return out


def docker(*args, timeout=150):
    code, out = deploy.docker(*args, timeout=timeout)
    if code:
        lines = [x for x in out.splitlines() if x.strip()]
        raise ControlError(re.sub(r"^Error response from daemon: ", "", lines[-1] if lines else "Docker could not do that.")[:500])
    return out


def is_on(c):
    return c["state"]["Status"] in ("running", "restarting", "paused")


def wanted(key, cs):
    """The containers that Start should start, and whether Nook knows, or is guessing "all"."""
    row = db.one("SELECT parts FROM watch WHERE key=?", key)
    names = set(json.loads(row["parts"])) if row and row["parts"] else set()
    known = [c for c in cs if c["name"] in names]
    return (known, True) if known else (cs, len(cs) == 1)


def _stop(key, cs, crashed):
    """Returns what Start should bring back: what was on, and what should have been but had crashed."""
    on = [c for c in cs if is_on(c)]
    known, sure = wanted(key, cs)
    back = [c for c in cs if c in on or crashed and sure and c in known]
    if on:
        db.ex("UPDATE watch SET parts=? WHERE key=?", json.dumps([c["name"] for c in back]), key)
    for c in reversed(in_order(on)):
        docker("stop", c["name"])
    return back


def _start(cs, cancel, stopped=False):
    need_health = {d for c in cs for d, how in c["needs"] if how == "service_healthy"}
    for c in in_order(cs):
        docker("unpause" if c["state"]["Status"] == "paused" and not stopped else "start", c["name"])
        end = time.time() + 120
        while c["service"] in need_health and docker("inspect", "-f", "{{if .State.Health}}{{.State.Health.Status}}{{else}}healthy{{end}}", c["name"]) != "healthy":
            if cancel.is_set() or time.time() > end:
                raise ControlError(f"{c['service']} started but isn't ready, so what depends on it was not started. See its logs.")
            time.sleep(0.5)
    cancel.wait(2)
    for c in cs:
        status = docker("inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", c["name"]).split()
        if status[0] != "running" and status != ["exited", "0"]:   # some only prepare things, and are done
            raise ControlError(f"{c['service'] or c['name']} stopped right after it started. See its logs.")


def act(key, action):
    v = monitor.known(key)
    if not v or v["kind"] != "docker":
        raise ControlError("That app is no longer there.")
    own = next(((r, sha, e) for r, sha, e in for_app(v, True) if e["start"] and r["allow_buttons"]), None)
    text, done, off = {"start": ("Starting…", "Started", False), "stop": ("Stopping…", "Stopped", True), "restart": ("Restarting…", "Restarted", False)}[action]

    def work(cancel):
        cs = group(key)
        if own:
            repo, sha, e = own
            return None, run_command(key, repo, sha, "\n".join([e["stop"]] * (action != "start") + [e["start"]] * (action != "stop")), cancel)
        if action == "stop":
            _stop(key, cs, v["state"] == "down")
            return None
        todo = action == "restart" and _stop(key, cs, v["state"] == "down") or wanted(key, cs)[0]
        _start(todo, cancel, action == "restart")
        left = [c["service"] or c["name"] for c in cs if c not in todo and not is_on(c)]
        return (f"{', '.join(left)} was off before, so it was left off." if left else None), None
    begin(key, text, done, work, off)


# ---------- an app's own buttons ----------

NOT_ALLOWED = "This repo's buttons aren't allowed to run on your Mac. Turn on “Allow app buttons” in its Settings if you trust its code."


def run_command(key, repo, sha, command, cancel):
    """Runs on this Mac in a fresh copy of the repo. Returns the log's name."""
    if not db.one("SELECT allow_buttons FROM repos WHERE id=?", repo["id"])["allow_buttons"]:
        raise ControlError(NOT_ALLOWED)
    secrets, name = deploy.secrets_for(repo["id"]), f"{re.sub(r'[^A-Za-z0-9_.-]', '_', key)}.log"
    folder, path = config.WORK / f"button-{uuid.uuid4().hex[:10]}", config.LOGS / "buttons" / name
    path.unlink(missing_ok=True)
    log, problem = Log(path, secrets.values()), None
    try:
        gitops.checkout(repo["name"], sha, folder)
        code = stream(["/bin/bash", "-eo", "pipefail", "-c", command], log, cancel, time.time() + LIMIT,
                      {**deploy.mac_env(), "NOOK": "true", "NOOK_REPO": repo["name"], "NOOK_SHA": sha, "PYTHONUNBUFFERED": "1"}, folder)
        if code:
            said = [x for x in path.read_text("utf-8", "replace").splitlines() if x.strip()]
            problem = said[-1][:400] if said else f"It stopped with error code {code}."
    except Cancelled:
        problem = "It was stopped because Nook closed."
    except TimedOut:
        problem = f"It was stopped after {LIMIT // 60} minutes."
    except gitops.GitError as e:
        problem = str(e)
    finally:
        log.close()
        shutil.rmtree(folder, ignore_errors=True)
    if problem:
        e = ControlError(problem)
        e.log = name
        raise e
    return name


def press(key, repo_name, sha, button):
    v = monitor.known(key)
    if not v:
        raise ControlError("That app is no longer there.")
    for repo, now, entry in for_app(v, True):
        b = next((b for b in entry["buttons"] if b["name"] == button), None)
        if repo["name"] == repo_name and b:
            if now != sha:   # what was on screen may not be what would run
                raise ControlError("This button has just been changed by a push. Look at it again, then try once more.")
            if not repo["allow_buttons"]:
                raise ControlError(NOT_ALLOWED)
            return begin(key, f"{button}…", f"{button}: done", lambda cancel: (None, run_command(key, repo, sha, b["run"], cancel)))
    raise ControlError("That button is no longer there.")


def describe(v):
    """For the Apps page: what can be done with this app."""
    key, mine = v["key"], for_app(v)
    out = {"busy": busy(key), "result": None, "buttons": [], "locked": []}
    if r := last(key):
        out["result"] = {"ok": r["ok"], "text": r["text"], "at": r["at"], "output": bool(r["log"])}
    for repo, sha, e in mine:
        if repo["allow_buttons"]:
            out["buttons"] += [{"name": b["name"], "confirm": b["confirm"], "repo": repo["name"], "sha": sha} for b in e["buttons"]]
        elif e["buttons"] or e["start"]:
            out["locked"].append({"repo": repo["name"], "names": [b["name"] for b in e["buttons"]], "own": bool(e["start"])})
    if v["kind"] == "docker":
        own = any(e["start"] and r["allow_buttons"] for r, _, e in mine)
        row = db.one("SELECT parts FROM watch WHERE key=?", key)
        names = json.loads(row["parts"]) if row and row["parts"] else []
        known = [p["name"] for p in v["parts"] if p["container"] in names]
        # Several containers that Nook has never seen running: ask before starting them all.
        out["ask"] = [p["name"] for p in v["parts"]] if not own and not known and len(v["parts"]) > 1 else None
    return out


def shutdown():
    for b in list(_busy.values()):
        b["cancel"].set()
