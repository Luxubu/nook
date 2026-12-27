"""Turns pushes, schedules and button clicks into runs, and runs their jobs."""
import json
import os
import shutil
import sys
import threading
import time

from . import backup, code, config, db, deploy, gitops, workflow
from .cache import Cache
from .proc import Cancelled, Log, TimedOut, stream

_slots = threading.BoundedSemaphore(config.PARALLEL_JOBS)
_parsed = Cache(300)
_active = {}            # run id -> cancel event
_create = threading.Lock()
_stop, wake = threading.Event(), threading.Event()
JOB = f"{config.PREFIX}-job-"
DONE = ("success", "failed", "cancelled", "skipped")


def workflows(repo, ref):
    """[(file name, parsed workflow or None, error or None, source text)]"""
    sha = gitops.resolve(repo["name"], ref)
    return _parsed.get((gitops.identity_of(repo["name"]), sha), lambda: _workflows(repo, sha))


def _workflows(repo, ref):
    out = []
    for f in gitops.files(repo["name"], ref, workflow.FOLDER):
        if f.endswith((".yml", ".yaml")):
            src = gitops.blob(repo["name"], ref, f"{workflow.FOLDER}/{f}").decode("utf-8", "replace")
            try:
                out.append((f, workflow.parse(src), None, src))
            except workflow.WorkflowError as e:
                out.append((f, None, str(e), src))
    return out


def create_run(repo, file, wf, event, branch, sha, error=None):
    info = gitops.log(repo["name"], sha, count=1)[0]
    now = time.time()
    with _create, db.transaction():
        n = db.one("SELECT COALESCE(MAX(number),0)+1 n FROM runs WHERE repo_id=?", repo["id"])["n"]
        rid = db.ex("INSERT INTO runs(repo_id,number,file,name,event,branch,sha,message,status,error,created,finished) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    repo["id"], n, file, wf["name"] if wf else file, event, branch, sha, info["subject"],
                    "failed" if error else "queued", error, now, now if error else None)
        for key, job in (wf["jobs"] if wf else {}).items():
            spec = {**job, "env": {**wf["env"], **job["env"]}}
            jid = db.ex("INSERT INTO jobs(run_id,key,name,needs,spec,status) VALUES(?,?,?,?,?,'queued')",
                        rid, key, job["name"], json.dumps(job["needs"]), json.dumps(spec))
            names = ["Set up"] + [s["name"] for s in job["steps"]] + (["Deploy"] if job["deploy"] else [])
            for i, name in enumerate(names):
                db.ex("INSERT INTO steps(job_id,idx,name,status) VALUES(?,?,?,'queued')", jid, i, name)
    if not error:
        _active[rid] = threading.Event()
        threading.Thread(target=_run, args=(rid,), daemon=True).start()
    return rid


def on_push(repo, branch, old, sha):
    ids, changed = [], ()
    for file, wf, err, _ in workflows(repo, sha):
        if err:
            ids.append(create_run(repo, file, None, "push", branch, sha, f"{workflow.FOLDER}/{file}: {err}"))
        elif workflow.matches_push(wf, branch):
            if (wf["on"]["push"]["paths"] or wf["on"]["push"]["paths-ignore"]) and changed == ():
                changed = gitops.changed_files(repo["name"], branch, old, sha)
            if workflow.matches_paths(wf, changed):
                ids.append(create_run(repo, file, wf, "push", branch, sha))
    return ids


def start_manual(repo, file, branch, sha=None, event="manual"):
    sha = sha or gitops.resolve(repo["name"], f"refs/heads/{branch}")
    for f, wf, err, _ in workflows(repo, sha):
        if f == file:
            if err:
                raise workflow.WorkflowError(err)
            return create_run(repo, f, wf, event, branch, sha)
    raise workflow.WorkflowError(f"There is no pipeline called “{file}” on {branch}.")


def cancel(run_id):
    if run_id in _active:
        _active[run_id].set()
        return True
    return False


def _run(run_id):
    cancel_ = _active[run_id]
    run = db.one("SELECT * FROM runs WHERE id=?", run_id)
    try:
        db.update("runs", run_id, status="running", started=time.time())
        jobs = {j["key"]: j for j in db.q("SELECT * FROM jobs WHERE run_id=? ORDER BY id", run_id)}
        results, threads = {}, {}
        changed = threading.Condition()

        def work(job):
            res = "failed"
            try:
                with changed:
                    ok = all(results[n] == "success" for n in json.loads(job["needs"]))
                res = _job(run, job, ok, cancel_)
            except Exception as e:
                print(f"run {run_id} job {job['key']}: {e!r}", file=sys.stderr)
                db.update("jobs", job["id"], status="failed", finished=time.time())
            finally:
                with changed:
                    results[job["key"]] = res
                    changed.notify_all()

        with changed:
            while len(results) < len(jobs):
                for key, job in jobs.items():
                    if key not in threads and all(n in results for n in json.loads(job["needs"])):
                        threads[key] = threading.Thread(target=work, args=(job,), daemon=True)
                        threads[key].start()
                changed.wait()
        vals = set(results.values())
        status = "cancelled" if cancel_.is_set() and vals & {"cancelled"} else "failed" if "failed" in vals else \
                 "success" if "success" in vals else "skipped"
        db.update("runs", run_id, status=status, finished=time.time())
    except Exception as e:
        print(f"run {run_id}: {e!r}", file=sys.stderr)
        db.update("runs", run_id, status="failed", error=str(e), finished=time.time())
    finally:
        _active.pop(run_id, None)


def step_log(run_id, step_id):
    return config.LOGS / str(run_id) / f"{step_id}.log"


def _finish_job(job, status):
    db.ex("UPDATE steps SET status=? WHERE job_id=? AND status='queued'", "cancelled" if status == "cancelled" else "skipped", job["id"])
    db.update("jobs", job["id"], status=status, finished=time.time())
    return status


def _job(run, job, needs_ok, cancel_):
    spec = json.loads(job["spec"])
    repo = db.one("SELECT * FROM repos WHERE id=?", run["repo_id"])
    if cancel_.is_set():
        return _finish_job(job, "cancelled")
    nook = {"sha": run["sha"], "branch": run["branch"], "repo": repo["name"], "run": str(run["number"]), "event": run["event"]}
    if not workflow.check(spec["cond"], needs_ok, {"nook": nook}):
        return _finish_job(job, "skipped")
    while not _slots.acquire(timeout=0.3):
        if cancel_.is_set():
            return _finish_job(job, "cancelled")
    try:
        return _execute(run, job, spec, repo, nook, cancel_)
    finally:
        _slots.release()


def _execute(run, job, spec, repo, nook, cancel_):
    db.update("jobs", job["id"], status="running", started=time.time())
    secrets = deploy.secrets_for(repo["id"])
    deadline = time.time() + spec["timeout"] * 60
    rows = db.q("SELECT * FROM steps WHERE job_id=? ORDER BY idx", job["id"])
    base = config.WORK / f"{run['id']}-{job['id']}"
    ws, scripts = base / "repo", base / "scripts"
    box = f"{JOB}{job['id']}"
    mac = spec["runner"] == "mac"
    ctx = {"nook": nook, "secrets": secrets, "env": {}}
    outcome = {"ok": True, "cancelled": False}

    def step(row, cond, soft, fn):
        """Run one step, record its result, and turn problems into a readable last line."""
        try:
            go = not outcome["cancelled"] and workflow.check(cond, outcome["ok"], ctx)
        except workflow.WorkflowError:
            go = outcome["ok"]  # let the step itself report the problem
        if not go:
            db.update("steps", row["id"], status="cancelled" if outcome["cancelled"] else "skipped")
            return
        db.update("steps", row["id"], status="running", started=time.time())
        log, status = Log(step_log(run["id"], row["id"]), secrets.values()), "failed"
        try:
            code = fn(log)
            if code:
                log.line(f"Stopped with exit code {code}.")
            else:
                status = "success"
        except Cancelled:
            status, outcome["cancelled"] = "cancelled", True
            log.line("Cancelled.")
        except TimedOut:
            outcome["timeout"] = True
            log.line(f"Stopped: the job passed its {spec['timeout']}-minute limit.")
        except (workflow.WorkflowError, deploy.DeployError, gitops.GitError, OSError) as e:
            log.line(str(e))
        except Exception as e:
            log.line(f"Something went wrong inside Nook: {e!r}")
        finally:
            log.close()
        if status == "failed":
            if soft and not outcome.get("timeout"):
                log = None
            else:
                outcome["ok"] = False
        db.update("steps", row["id"], status=status, finished=time.time())

    def setup(log):
        if mac and not repo["allow_mac"]:
            raise workflow.WorkflowError(deploy.MAC_OFF)
        base.mkdir(parents=True)
        scripts.mkdir()
        log.line(f"Checking out {run['sha'][:7]} from {run['branch']}")
        gitops.checkout(repo["name"], run["sha"], ws)
        ctx["env"] = {}
        for k, v in spec["env"].items():
            ctx["env"][k] = workflow.fill(v, ctx)
        if mac:
            log.line("Running directly on this Mac")
        elif spec["steps"]:
            if deploy.docker("version", "-f", "{{.Server.Version}}", timeout=20)[0]:
                raise deploy.DeployError("Docker isn't running. Open Docker Desktop, then run this again.")
            image = spec["container"]
            if deploy.docker("image", "inspect", image)[0]:
                log.line(f"Downloading {image}")
                if stream([config.DOCKER, "pull", image], log, cancel_, deadline):
                    raise deploy.DeployError(f"The image {image} could not be downloaded.")
            code, out = deploy.docker("run", "-d", "--init", "--name", box, "--label", f"nook.job={config.PREFIX}", "-v", f"{ws}:/workspace",
                                      "-v", f"{scripts}:/nook:ro", "-w", "/workspace", "--entrypoint", "tail", image, "-f", "/dev/null")
            if code:
                raise deploy.DeployError(f"The container didn't start: {out}")
            log.line(f"Running in Docker with {image}")
        return 0

    std = {"CI": "true", "NOOK": "true", "NOOK_REPO": repo["name"], "NOOK_BRANCH": run["branch"],
           "NOOK_SHA": run["sha"], "NOOK_RUN": str(run["number"])}

    def command(i, s):
        def go(log):
            if s["run"] is None:
                log.line("The code is already checked out.")
                return 0
            local = {**ctx, "env": {**ctx["env"], **workflow.fill_env(s["env"], ctx)}}
            script = scripts / f"step-{i}.sh"
            script.write_text(workflow.fill(s["run"], local))
            env = {**std, **local["env"]}
            if mac:
                cwd = deploy._inside(ws, s["cwd"] or ".")
                return stream(["/bin/bash", "-eo", "pipefail", str(script)], log, cancel_, deadline, {**deploy.mac_env(), **env}, cwd)
            flags, cenv = deploy.docker_env(env)
            sh = ["bash", "-eo", "pipefail"] if s["shell"] == "bash" else ["sh", "-e"]
            return stream([config.DOCKER, "exec", "-w", f"/workspace/{s['cwd']}", *flags, box, *sh, f"/nook/step-{i}.sh"],
                          log, cancel_, deadline, cenv)
        return go

    def release(log):
        d = dict(spec["deploy"])
        d["env"] = {**spec["env"], **d["env"]}
        workflow.fill_env(d["env"], ctx)  # report missing secrets before building anything
        deploy.deploy(run, repo, d, ws, log, cancel_, deadline)
        return 0

    try:
        step(rows[0], "", False, setup)
        if rows[0]["id"] and not outcome["ok"]:
            pass  # nothing else can run without a workspace
        else:
            for i, s in enumerate(spec["steps"], 1):
                step(rows[i], s["cond"], s["soft"], command(i, s))
            if spec["deploy"]:
                step(rows[-1], "", False, release)
    finally:
        if not mac and spec["steps"]:
            deploy.docker("rm", "-f", box)
        shutil.rmtree(base, ignore_errors=True)
    return _finish_job(job, "cancelled" if outcome["cancelled"] else "success" if outcome["ok"] else "failed")


# ---------- background loops ----------

def read_spool():
    files = sorted((f for f in config.SPOOL.glob("*.push")), key=lambda f: f.stat().st_mtime_ns)
    for f in files:
        try:
            name, *lines = f.read_text().splitlines()
            f.unlink()
            repo = db.one("SELECT * FROM repos WHERE name=? AND status='ready'", name)
            for line in lines if repo else []:
                old, new, ref = line.split(" ", 2)
                if ref.startswith("refs/heads/"):
                    pushed(repo, ref[11:], old, new)
        except Exception as e:
            print(f"push event {f.name}: {e!r}", file=sys.stderr)


def pushed(repo, branch, old, new):
    db.update("repos", repo["id"], updated=time.time())
    if set(new) == {"0"}:
        return []
    # First push used another name than "main": make that the default branch.
    if not gitops.try_resolve(repo["name"], "HEAD"):
        gitops.set_head(repo["name"], branch)
    backup.changed()
    code.warm(repo["name"], new)
    return on_push(repo, branch, old, new)


def _spool_loop():
    while not _stop.is_set():
        wake.wait(0.7)
        wake.clear()
        read_spool()


def run_schedules(minute):
    for repo in db.q("SELECT * FROM repos WHERE status='ready'"):
        sha = gitops.try_resolve(repo["name"], "HEAD")
        if not sha:
            continue
        for file, wf, err, _ in workflows(repo, sha):
            if wf and any(workflow.cron_due(c, minute) for c in wf["on"].get("schedule", [])):
                create_run(repo, file, wf, "schedule", gitops.head(repo["name"]), sha)


def _schedule_loop():
    last = int(time.time() // 60)
    while not _stop.wait(5):
        now = int(time.time() // 60)
        if now != last:
            last = now
            try:
                run_schedules(now * 60)
            except Exception as e:
                print(f"schedule: {e!r}", file=sys.stderr)


def start():
    _stop.clear()
    now = time.time()
    db.ex("UPDATE steps SET status='cancelled', finished=? WHERE status IN ('running','queued')", now)
    db.ex("UPDATE jobs SET status='cancelled', finished=? WHERE status IN ('running','queued')", now)
    db.ex("UPDATE runs SET status='cancelled', finished=?, error='Nook closed while this was running.' WHERE status IN ('running','queued')", now)
    db.ex("UPDATE repos SET status='failed', error='Nook closed during the import.' WHERE status='importing'")
    for d in config.WORK.iterdir():
        shutil.rmtree(d, ignore_errors=True)

    def sweep():
        code, out = deploy.docker("ps", "-aq", "--filter", f"label=nook.job={config.PREFIX}", timeout=20)
        # Only containers whose job isn't running now (a new run may already have started).
        for c in out.split() if code == 0 else []:
            name = deploy.docker("inspect", "-f", "{{.Name}}", c)[1].strip("/")
            job = name.startswith(JOB) and db.one("SELECT status FROM jobs WHERE id=?", int(name[len(JOB):]))
            if not job or job["status"] in DONE:
                deploy.docker("rm", "-f", c)
    threading.Thread(target=sweep, daemon=True).start()
    threading.Thread(target=_spool_loop, daemon=True).start()
    threading.Thread(target=_schedule_loop, daemon=True).start()


def shutdown():
    _stop.set()
    for ev in list(_active.values()):
        ev.set()
    end = time.time() + 10
    while _active and time.time() < end:
        time.sleep(0.1)
