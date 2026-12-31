"""Deploys apps to this Mac: Docker containers, static sites and plain processes.

Every deploy is a "release". A release only becomes current after its health check passes;
otherwise the one before it is started again.
"""
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import config, db, gitops, workflow
from .proc import Cancelled, Log, stream

KEEP = 5
_locks, _locks_guard = {}, threading.Lock()
_procs = {}      # app id -> Popen, for static and process apps
_restarts = {}   # app id -> recent restart times
_stop = threading.Event()


class DeployError(Exception):
    pass


def lock(app_id):
    with _locks_guard:
        return _locks.setdefault(app_id, threading.RLock())


def container(app_id):
    return f"{config.PREFIX}-app-{app_id}"


def docker(*args, timeout=60):
    try:
        p = subprocess.run([config.DOCKER, *args], capture_output=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def port_busy(port):
    for host, fam in (("127.0.0.1", socket.AF_INET), ("::1", socket.AF_INET6)):
        try:
            s = socket.socket(fam, socket.SOCK_STREAM)
        except OSError:     # IPv6 can be turned off, and then nothing is listening there
            continue
        with s:
            s.settimeout(0.5)
            if s.connect_ex((host, port)) == 0:
                return True
    return False


def free_port(start=3000):
    used = {a["port"] for a in db.q("SELECT port FROM apps")} | {config.PORT, config.PHONE}
    return next(p for p in range(start, 65000) if p not in used and not port_busy(p))


def secrets_for(repo_id):
    return {s["name"]: s["value"] for s in db.q("SELECT name,value FROM secrets WHERE repo_id=?", repo_id)}


def app_log(app_id):
    return config.APPS / str(app_id) / "app.log"


# ---------- a new release from a job ----------

def deploy(run, repo, spec, workspace, log, cancel, deadline):
    name = spec["name"] or repo["name"]
    port = spec["port"]
    if port in (config.PORT, config.PHONE):
        raise DeployError(f"Port {port} is used by Nook itself. Choose another one.")
    if spec["type"] == "process" and not repo["allow_mac"]:
        raise DeployError(MAC_OFF)
    app = db.one("SELECT * FROM apps WHERE repo_id=? AND name=?", repo["id"], name)
    taken = db.one("SELECT a.name, r.name repo FROM apps a JOIN repos r ON r.id=a.repo_id WHERE a.port=? AND a.id<>?",
                   port, app["id"] if app else 0)
    if taken:
        raise DeployError(f"Port {port} already belongs to the app “{taken['name']}” ({taken['repo']}). Choose another one.")
    if not app:
        id_ = db.ex("INSERT INTO apps(repo_id,name,type,port,status,updated) VALUES(?,?,?,?,'new',?)",
                    repo["id"], name, spec["type"], port, time.time())
        app = db.one("SELECT * FROM apps WHERE id=?", id_)
    with lock(app["id"]):
        app = db.one("SELECT * FROM apps WHERE id=?", app["id"])
        cur = app["release_id"] and db.one("SELECT * FROM releases WHERE id=?", app["release_id"])
        if cur and cur["run_id"] > run["id"]:
            log.line(f"Skipped: run #{cur['number']} is newer and already live.")
            return
        rid = db.ex("INSERT INTO releases(app_id,run_id,number,sha,branch,message,config,status,created) VALUES(?,?,?,?,?,?,?,'building',?)",
                    app["id"], run["id"], run["number"], run["sha"], run["branch"], run["message"], json.dumps(spec), time.time())
        try:
            _build(app, rid, spec, workspace, log, cancel, deadline)
            activate(app["id"], rid, log, cancel)
        except BaseException as e:
            msg = "Cancelled" if isinstance(e, Cancelled) else str(e) or type(e).__name__
            db.update("releases", rid, status="failed", error=msg)
            if not db.one("SELECT release_id FROM apps WHERE id=?", app["id"])["release_id"]:
                db.update("apps", app["id"], status="failed", note=msg, updated=time.time())
            _remove_files(app["id"], rid, spec["type"])
            raise
        _prune(app["id"])


MAC_OFF = "This repo isn't allowed to run commands directly on your Mac. Turn on “Allow Mac jobs” in Settings if you trust its code."


def _inside(root, rel):
    root = Path(root).resolve()
    p = (root / rel).resolve()
    if p != root and root not in p.parents:
        raise DeployError(f"“{rel}” points outside the repo.")
    return p


def _build(app, rid, spec, ws, log, cancel, deadline):
    if spec["type"] == "docker":
        ctx, df = _inside(ws, spec["context"]), _inside(ws, spec["dockerfile"])
        if not df.is_file():
            raise DeployError(f"There is no {spec['dockerfile']} in the repo.")
        log.line("Building the Docker image…")
        code = stream([config.DOCKER, "build", "--progress=plain", "--label", f"nook.app={app['id']}", "-t",
                       f"{container(app['id'])}:{rid}", "-f", str(df), str(ctx)], log, cancel, deadline)
        if code:
            raise DeployError("The Docker image didn't build. The reason is in the log above.")
        return
    src = _inside(ws, spec.get("folder", "."))
    if not src.is_dir():
        raise DeployError(f"There is no folder called “{spec['folder']}”. If a build step makes it, put that step in this same job.")
    if spec["type"] == "static" and not (src / "index.html").is_file():
        raise DeployError(f"There is no index.html in “{spec['folder']}”.")
    dest = config.APPS / str(app["id"]) / "releases" / str(rid)
    log.line("Copying files…")
    skip = shutil.ignore_patterns(".git", ".nook") if spec["type"] == "static" else shutil.ignore_patterns(".git")
    shutil.copytree(src, dest, symlinks=True, ignore=skip)


def _remove_files(app_id, rid, kind):
    if kind == "docker":
        docker("rmi", "-f", f"{container(app_id)}:{rid}")
    shutil.rmtree(config.APPS / str(app_id) / "releases" / str(rid), ignore_errors=True)


def _prune(app_id):
    app = db.one("SELECT * FROM apps WHERE id=?", app_id)
    old = db.q("SELECT * FROM releases WHERE app_id=? AND status='ready' ORDER BY id DESC", app_id)[KEEP:]
    for r in old:
        if r["id"] != app["release_id"]:
            _remove_files(app_id, r["id"], json.loads(r["config"])["type"])
            db.update("releases", r["id"], status="removed")


# ---------- switching, starting and stopping ----------

def activate(app_id, rid, log, cancel=None):
    """Make a release live, or put the previous one back."""
    cancel = cancel or threading.Event()
    with lock(app_id):
        app = db.one("SELECT * FROM apps WHERE id=?", app_id)
        rel = db.one("SELECT * FROM releases WHERE id=? AND app_id=?", rid, app_id)
        prev = app["release_id"]
        was_stopped = app["desired"] == "stopped"
        db.update("apps", app_id, status="deploying", note=None, updated=time.time())
        try:
            _halt(app)
            _launch(app, rel, log)
            _wait_healthy(app, rel, log, cancel)
        except BaseException as e:
            _tail(app, rel, log)
            _halt(app)
            msg = "The deploy was cancelled." if isinstance(e, Cancelled) else str(e)
            if prev and prev != rid and not was_stopped:
                back = db.one("SELECT * FROM releases WHERE id=?", prev)
                log.line(f"Putting back the previous version (run #{back['number']})…")
                try:
                    _launch(app, back, log)
                    _wait_healthy(app, back, log, threading.Event())
                    db.update("apps", app_id, status="running", updated=time.time(),
                              note=f"Run #{rel['number']} didn't go live, so run #{back['number']} is still running. {msg}")
                    log.line("The previous version is running again.")
                except Exception as e2:
                    db.update("apps", app_id, status="crashed", note=f"{msg} The previous version didn't start either: {e2}", updated=time.time())
            else:
                db.update("apps", app_id, status="stopped" if was_stopped and prev else "failed", note=msg, updated=time.time())
            raise
        spec = json.loads(rel["config"])
        db.update("releases", rid, status="ready", error=None)
        db.update("apps", app_id, release_id=rid, type=spec["type"], port=spec["port"], status="running", desired="running",
                  note=None, updated=time.time())
        _restarts.pop(app_id, None)
        log.line(f"Live at http://localhost:{spec['port']}")


def _launch(app, rel, log):
    spec, app_id = json.loads(rel["config"]), app["id"]
    repo = db.one("SELECT * FROM repos WHERE id=?", app["repo_id"])
    for _ in range(20):
        if not port_busy(spec["port"]):
            break
        time.sleep(0.25)
    else:
        raise DeployError(f"Port {spec['port']} is being used by another program on this Mac.")
    env = workflow.fill_env(spec["env"], {"secrets": secrets_for(repo["id"]), "nook": {
        "sha": rel["sha"], "branch": rel["branch"], "repo": repo["name"], "run": str(rel["number"]), "event": "deploy"}})
    log.line(f"Starting on port {spec['port']}…")
    if spec["type"] == "docker":
        cmd = [config.DOCKER, "run", "-d", "--name", container(app_id), "--label", f"nook.app={app_id}",
               "--restart", "unless-stopped", "-p", f"127.0.0.1:{spec['port']}:{spec['container_port']}"]
        if docker("image", "inspect", f"{container(app_id)}:{rel['id']}", timeout=20)[0] and not docker("version", "-f", "{{.Server.Version}}", timeout=15)[0]:
            raise DeployError("This version isn't on this Mac. Run its pipeline to make it again.")
        flags, cenv = docker_env({"PORT": str(spec["container_port"]), **env})
        for vol, where in spec["volumes"]:
            cmd += ["-v", f"{config.PREFIX}-{app_id}-{vol}:{where}"]
        p = subprocess.run(cmd + flags + [f"{container(app_id)}:{rel['id']}"], capture_output=True, env=cenv)
        if p.returncode:
            raise DeployError("The container didn't start: " + p.stderr.decode("utf-8", "replace").strip())
        return
    folder = config.APPS / str(app_id) / "releases" / str(rel["id"])
    if not folder.is_dir():
        raise DeployError("The files for this version are gone. Run the pipeline again.")
    if spec["type"] == "static":
        cmd = [sys.executable, str(Path(__file__).with_name("static_server.py")), str(folder), str(spec["port"])]
        penv = {"PATH": os.environ["PATH"], "PYTHONUNBUFFERED": "1"}
    else:
        if not repo["allow_mac"]:
            raise DeployError(MAC_OFF)
        cmd = ["/bin/bash", "-c", spec["run"]]
        penv = {**mac_env(), "PORT": str(spec["port"]), "HOST": "127.0.0.1", "PYTHONUNBUFFERED": "1", **env}
    path = app_log(app_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "wb" if path.exists() and path.stat().st_size > 5_000_000 else "ab"
    with open(path, mode) as f:
        f.write(f"--- run #{rel['number']} started {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n".encode())
        f.flush()
        p = subprocess.Popen(cmd, cwd=folder, env=penv, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)
    _procs[app_id] = p
    db.update("apps", app_id, pid=p.pid, pid_start=_pid_start(p.pid))


def mac_env():
    drop = ("NOOK_", "GIT_", "PYTHON", "VIRTUAL_ENV", "CLAUDE", "ANTHROPIC")
    return {k: v for k, v in os.environ.items() if not k.startswith(drop)}


def docker_env(env):
    """Pass values through the environment, not the command line, so other programs can't list them."""
    flags, cenv = [], dict(os.environ)
    for k, v in env.items():
        if k in ("PATH", "HOME", "TMPDIR") or k.startswith("DOCKER_"):
            flags += ["-e", f"{k}={v}"]
        else:
            flags += ["-e", k]
            cenv[k] = v
    return flags, cenv


def _alive(app, spec):
    if spec["type"] == "docker":
        code, out = docker("inspect", "-f", "{{.State.Status}} {{.RestartCount}}", container(app["id"]), timeout=15)
        return code == 0 and out == "running 0"
    p = _procs.get(app["id"])
    return bool(p) and p.poll() is None


def _wait_healthy(app, rel, log, cancel):
    spec = json.loads(rel["config"])
    end, last = time.time() + spec["health_timeout"], "no answer"
    log.line(f"Checking http://localhost:{spec['port']}{spec['health']}")
    while time.time() < end:
        if cancel.is_set():
            raise Cancelled()
        if not _alive(app, spec):
            raise DeployError("The app stopped right after it started.")
        try:
            c = http.client.HTTPConnection("127.0.0.1", spec["port"], timeout=5)
            c.request("GET", spec["health"], headers={"Host": f"localhost:{spec['port']}"})
            status = c.getresponse().status
            c.close()
            if status < 400:
                log.line(f"Healthy (answered {status}).")
                return
            last = f"it answered {status}"
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(0.5)
    raise DeployError(f"The health check on {spec['health']} didn't pass within {spec['health_timeout']} seconds ({last}).")


def _tail(app, rel, log):
    out = read_log(app, json.loads(rel["config"])["type"], 40)
    if out.strip():
        log.line("Last lines from the app:")
        log.line("\n".join("  " + x for x in out.splitlines()))


def read_log(app, kind=None, lines=400):
    if (kind or app["type"]) == "docker":
        code, out = docker("logs", "--tail", str(lines), container(app["id"]))
        return out if code == 0 else ""
    try:
        with open(app_log(app["id"]), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 200_000))
            return "\n".join(f.read().decode("utf-8", "replace").splitlines()[-lines:])
    except OSError:
        return ""


def _pid_start(pid):
    return subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True).stdout.decode().strip()


def _halt(app):
    from .proc import kill_group
    p = _procs.pop(app["id"], None)
    if p:
        kill_group(p, 8)
    else:
        row = db.one("SELECT pid,pid_start FROM apps WHERE id=?", app["id"])
        # Left over from a Nook that was force-quit. The start time guards against a reused pid.
        if row and row["pid"] and row["pid_start"] and _pid_start(row["pid"]) == row["pid_start"]:
            try:
                os.killpg(row["pid"], signal.SIGTERM)
                time.sleep(1)
                os.killpg(row["pid"], signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    db.update("apps", app["id"], pid=None, pid_start=None)
    # Always safe: the name is ours, and it covers an app that used to be a Docker app.
    if app["type"] == "docker" or docker("inspect", container(app["id"]), timeout=15)[0] == 0:
        # Ask first, so the app can finish what it is answering; Docker ends it after 10 seconds.
        docker("stop", "-t", "10", container(app["id"]))
        docker("rm", "-f", container(app["id"]))


def switch(app_id, rid):
    """Start a release in the background (used by the Start, Restart and Roll back buttons)."""
    app = db.one("SELECT * FROM apps WHERE id=?", app_id)
    db.update("apps", app_id, status="deploying", note=None, updated=time.time())
    log = Log(config.APPS / str(app_id) / "switch.log", secrets_for(app["repo_id"]).values())

    def go():
        try:
            activate(app_id, rid, log)
        except Exception as e:
            log.line(str(e))
        finally:
            log.close()
    threading.Thread(target=go, daemon=True).start()


def stop_app(app_id):
    with lock(app_id):
        _halt(db.one("SELECT * FROM apps WHERE id=?", app_id))
        db.update("apps", app_id, status="stopped", desired="stopped", note=None, updated=time.time())


def delete_app(app_id):
    with lock(app_id):
        app = db.one("SELECT * FROM apps WHERE id=?", app_id)
        _halt(app)
        for r in db.q("SELECT * FROM releases WHERE app_id=?", app_id):
            if r["status"] != "removed":
                _remove_files(app_id, r["id"], json.loads(r["config"])["type"])
        shutil.rmtree(config.APPS / str(app_id), ignore_errors=True)
        db.ex("DELETE FROM apps WHERE id=?", app_id)


# ---------- keeping apps running ----------

def _revive(app, reason):
    rel = db.one("SELECT * FROM releases WHERE id=?", app["release_id"])
    log = Log(config.APPS / str(app["id"]) / "switch.log", secrets_for(app["repo_id"]).values())
    try:
        log.line(reason)
        _halt(app)
        _launch(app, rel, log)
        db.update("apps", app["id"], status="running", updated=time.time())
    except Exception as e:
        db.update("apps", app["id"], status="crashed", note=str(e), updated=time.time())
    finally:
        log.close()


def supervise():
    tick = 0
    while not _stop.wait(3):
        tick += 1
        for app in db.q("SELECT * FROM apps WHERE release_id IS NOT NULL AND desired='running'"):
            if app["type"] == "docker" and tick % 3:
                continue
            if not lock(app["id"]).acquire(blocking=False):
                continue
            try:
                app = db.one("SELECT * FROM apps WHERE id=?", app["id"])
                if app and app["desired"] == "running" and app["status"] in ("running", "crashed"):
                    _look_after(app)
            except Exception as e:
                print("supervisor:", e, file=sys.stderr)
            finally:
                lock(app["id"]).release()


def _look_after(app):
    if app["type"] == "docker":  # Docker restarts containers itself; just report the state.
        code, out = docker("inspect", "-f", "{{.State.Status}}", container(app["id"]), timeout=15)
        now = "running" if out == "running" else "crashed"
        note = None if now == "running" else "Docker isn't running, or the container has stopped."
        if now != app["status"]:
            db.update("apps", app["id"], status=now, note=note, updated=time.time())
        return
    if _alive(app, {"type": app["type"]}) or app["status"] == "crashed":
        return
    recent = [t for t in _restarts.get(app["id"], []) if t > time.time() - 120]
    if len(recent) >= 4:
        db.update("apps", app["id"], status="crashed", note="It kept stopping, so Nook gave up restarting it. Check the app log.", updated=time.time())
        return
    _restarts[app["id"]] = recent + [time.time()]
    _revive(app, "The app stopped by itself. Starting it again.")


def realign():
    """After a whole restore: the containers here may be of other versions than the restored data says, or of no app at all."""
    apps = {a["id"]: a for a in db.q("SELECT * FROM apps")}
    for name in docker("ps", "-a", "--filter", f"name=^{config.PREFIX}-app-", "--format", "{{.Names}}")[1].split():
        app = apps.get(int(name.rsplit("-", 1)[1])) if name.startswith(f"{config.PREFIX}-app-") and name.rsplit("-", 1)[1].isdigit() else None
        if not app or app["desired"] != "running":
            docker("stop", "-t", "10", name)    # it comes back with "docker start"
        elif docker("inspect", "-f", "{{.Config.Image}}", name)[1] != f"{name}:{app['release_id']}" or \
                docker("inspect", "-f", "{{.State.Status}}", name)[1] != "running":
            docker("rm", "-f", name)    # start() makes it again from the restored version


def start():
    _stop.clear()
    for r in db.q("SELECT * FROM releases WHERE status='building'"):
        db.update("releases", r["id"], status="failed", error="Nook closed during this deploy.")
    for app in db.q("SELECT * FROM apps"):
        if app["status"] == "deploying":
            db.update("apps", app["id"], status="running" if app["release_id"] else "failed")
        if app["release_id"] and app["desired"] == "running" and app["type"] != "docker":
            _revive(app, "Nook started.")
    threading.Thread(target=supervise, daemon=True).start()
    # After a login, Docker opens some minutes after Nook. Its containers come back by themselves.
    end = time.time() + 900
    while docker("version", "-f", "{{.Server.Version}}", timeout=15)[0]:
        if time.time() > end or _stop.wait(5):
            return
    for app in db.q("SELECT * FROM apps WHERE type='docker' AND release_id IS NOT NULL"):
        with lock(app["id"]):
            app = db.one("SELECT * FROM apps WHERE id=?", app["id"])
            if app and app["desired"] == "running" and not docker("ps", "-aq", "--filter", f"name=^{container(app['id'])}$", timeout=15)[1]:
                _revive(app, "Nook started and the container was missing.")


def shutdown():
    """Static and process apps belong to Nook, so they stop with it. Containers keep running."""
    _stop.set()
    from .proc import kill_group
    for app_id, p in list(_procs.items()):
        kill_group(p, 3)
        _procs.pop(app_id, None)
        db.update("apps", app_id, pid=None, pid_start=None)
