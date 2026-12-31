"""The web server: pages, JSON API and git over HTTP."""
import asyncio
import contextlib
import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from starlette.routing import Route

from . import attention, backup, callers, cloudflare, code, config, control, db, deploy, folders, fullbackup, gitops, keychain, links, monitor, phone, programs, render, results, runner, templates, tunnel, workflow

HOSTS = {f"localhost:{config.PORT}", f"127.0.0.1:{config.PORT}"}
ORIGINS = {f"http://{h}" for h in HOSTS}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' https: data:; font-src 'self'; "
       "connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class ApiError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


# ---------- protection against other websites and containers ----------

class Guard:
    """Nook has no login because only this Mac can reach it. These checks stop web pages open in
    your browser, and code running in containers, from using that to control it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["server"][1] == config.PHONE:
            return await phone.answer(self.app, scope, receive, self.safe(send))
        h = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
        problem = None
        if h.get("host") not in HOSTS:
            problem = f"Open Nook at http://localhost:{config.PORT}."
        elif h.get("origin") and h["origin"] not in ORIGINS:
            problem = "Requests from other websites are blocked."
        elif scope["method"] not in ("GET", "HEAD"):
            if h.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
                problem = "Requests from other websites are blocked."
            elif scope["path"].startswith("/api/") and h.get("x-nook") != "1":
                problem = "This request is missing the X-Nook header."
        # Containers may read (git clone works) but not change anything.
        if not problem and (scope["method"] not in ("GET", "HEAD") and not scope["path"].endswith("/git-upload-pack")
                            or b"service=git-receive-pack" in scope["query_string"] or re.fullmatch(r"/api/(watch/log|watch/output|apps/\d+/log|repos/[^/]+/folders|full|attention|cloudflare|links|phone)", scope["path"])):
            inside = await run_in_threadpool(callers.from_container, scope["client"][1])
            if inside:
                problem = "Containers can't do that in Nook."
            elif inside is None:
                problem = "Nook couldn't tell which program asked for this, so it was blocked."
        if problem:
            return await PlainTextResponse(problem + "\n", 403)(scope, receive, send)
        await self.app(scope, receive, self.safe(send))

    @staticmethod
    def safe(send):
        async def send2(msg):
            if msg["type"] == "http.response.start":
                have = {k.lower() for k, _ in msg["headers"]}
                for k, v in ((b"content-security-policy", CSP.encode()), (b"x-content-type-options", b"nosniff"),
                             (b"referrer-policy", b"no-referrer"), (b"cross-origin-resource-policy", b"same-origin")):
                    if k not in have:
                        msg["headers"].append((k, v))
            await send(msg)
        return send2


# ---------- helpers ----------

ROUTES = []


def api(path, *methods):
    def wrap(fn):
        async def handler(request):
            data = {}
            if request.method in ("POST", "PUT", "PATCH"):
                try:
                    body = await request.body()
                except ClientDisconnect:      # the browser left the page halfway: nobody is waiting for an answer
                    return Response(status_code=400)
                try:
                    data = json.loads(body) if body else {}
                except ValueError:
                    data = None
                if not isinstance(data, dict):
                    return JSONResponse({"error": "That request isn't valid."}, 400)
            args = {**request.path_params, "query": dict(request.query_params), "data": data}
            try:
                out = await run_in_threadpool(lambda: fn(**{k: v for k, v in args.items() if k in fn.__code__.co_varnames[:fn.__code__.co_argcount]}))
            except ApiError as e:
                return JSONResponse({"error": str(e)}, e.status)
            except (gitops.GitError, workflow.WorkflowError, deploy.DeployError, control.ControlError, fullbackup.BackupError, fullbackup.ArchiveError, fullbackup.DatabaseError, cloudflare.CloudflareError, keychain.KeychainError, links.LinkError, tunnel.TunnelError) as e:
                return JSONResponse({"error": str(e)}, 400)
            except Exception as e:  # a fault in Nook: say what it was, and keep the rest in the log
                traceback.print_exc()
                return JSONResponse({"error": f"Something went wrong in Nook: {str(e) or type(e).__name__}"}, 500)
            return out if isinstance(out, Response) else JSONResponse(out if out is not None else {"ok": True})
        ROUTES.append(Route("/api" + path, handler, methods=list(methods) or ["GET"], name=fn.__name__))
        return fn
    return wrap


def get_repo(name, ready=True):
    repo = db.one("SELECT * FROM repos WHERE name=?", name)
    if not repo:
        raise ApiError(f"There is no repo called “{name}”.", 404)
    if ready and repo["status"] != "ready":
        raise ApiError("This repo is still being imported." if repo["status"] == "importing" else "The import didn't work.", 409)
    return repo


def get_row(table, id_, what):
    row = db.one(f"SELECT * FROM {table} WHERE id=?", id_)
    if not row:
        raise ApiError(f"That {what} no longer exists.", 404)
    return row


RUN = "SELECT u.id,u.number,u.file,u.name,u.event,u.branch,u.sha,u.message,u.status,u.error,u.created,u.started,u.finished,r.name repo FROM runs u JOIN repos r ON r.id=u.repo_id"
APP = ("SELECT a.id,a.name,a.type,a.port,a.status,a.desired,a.note,a.updated,a.release_id,r.name repo,"
       "l.number,l.sha,l.message,l.branch,l.created released,l.run_id FROM apps a JOIN repos r ON r.id=a.repo_id LEFT JOIN releases l ON l.id=a.release_id")


def with_jobs(runs):
    for r in runs:
        r["jobs"] = db.q("SELECT id,key,name,status,started,finished FROM jobs WHERE run_id=? ORDER BY id", r["id"])
    return runs


def latest(repo):
    """How every pipeline last went on the default branch, and one word for all of them."""
    ids, there = attention.pipelines(repo)
    runs = with_jobs([r for i in ids if (r := db.one(RUN + " WHERE u.id=?", i))])
    return {"runs": runs, "tests": attention.state(runs), "pipelines": there}


def text_field(data, key, what, limit=200, required=True):
    v = data.get(key, "")
    if not isinstance(v, str) or (required and not v.strip()):
        raise ApiError(f"Enter {what}.")
    if len(v) > limit:
        raise ApiError(f"That is too long for {what}.")
    return v.strip()


# ---------- overview and repos ----------

@api("/overview")
def overview():
    repos = db.q("SELECT id,name,description,status,error,updated FROM repos ORDER BY updated DESC")
    seen = {w["key"]: w["state"] for w in db.q("SELECT key,state FROM watch WHERE key LIKE 'app:%'")}
    for r in repos:
        r.update(latest(r) if r["status"] == "ready" else {"runs": [], "tests": None, "pipelines": 0})
        r["apps"] = db.q(APP + " WHERE a.repo_id=? ORDER BY a.name", r["id"])
        for a in r["apps"]:
            a["seen"] = seen.get(f"app:{a['id']}")
        if r["status"] == "ready":
            sha = gitops.try_resolve(r["name"], "HEAD")
            r["commit"] = gitops.log(r["name"], sha, count=1)[0] if sha else None
    return {"repos": repos, "runs": db.q(RUN + " ORDER BY u.id DESC LIMIT 8"), "apps": db.q(APP + " ORDER BY a.name")}


@api("/attention")
def what_needs_you():
    return attention.info()


_docker = {"at": 0, "ok": True}


def docker_on(now=False):
    """Whether Docker is running. Asked more often while it isn't, so pages soon see it start."""
    if now or time.time() - _docker["at"] > (10 if _docker["ok"] else 2):
        _docker.update(at=time.time(), ok=deploy.docker("version", "-f", "{{.Server.Version}}", timeout=8)[0] == 0)
    return _docker["ok"]


@api("/docker/open", "POST")
def open_docker():
    try:
        folders._run_open(["-a", "Docker"])
    except folders.FolderError:
        raise ApiError("Nook couldn't open Docker Desktop. If it isn't installed, get it from docker.com. If you use another Docker app, start that one.")


@api("/status")
def status():
    return {"docker": docker_on(), "free_gb": round(shutil.disk_usage(config.DATA).free / 1e9), "down": monitor.down(), "backup": fullbackup.trouble(), "data": str(config.DATA)}


@api("/repos", "POST")
def create_repo(data):
    name = text_field(data, "name", "a name", 64)
    if not gitops.valid_name(name):
        raise ApiError("Names can use letters, numbers, dots, dashes and underscores, and must start with a letter or number.")
    start = data.get("start", "empty")
    url = gitops.check_import_url(data.get("url")) if start == "import" else None
    if gitops.path(name).exists() or db.one("SELECT id FROM repos WHERE name=?", name):
        raise ApiError(f"You already have a repo called “{name}”.", 409)
    if start == "example" and not docker_on(now=True):
        raise ApiError("The example needs Docker, which isn't running. Open Docker, then try again.", 409)
    now = time.time()
    rid = db.ex("INSERT INTO repos(name,description,status,created,updated) VALUES(?,?,?,?,?)", name,
                text_field(data, "description", "a description", 300, False), "importing" if url else "ready", now, now)
    repo = db.one("SELECT * FROM repos WHERE id=?", rid)
    try:
        if url:
            threading.Thread(target=_import, args=(rid, name, url), daemon=True).start()
        else:
            gitops.create(name)
            if start == "example":
                files = {k: v.encode() for k, v in templates.example(name, deploy.free_port()).items()}
                old, new = gitops.write_files(name, "main", files, "Add the example site")
                runner.pushed(repo, "main", old, new)
    except Exception:
        db.ex("DELETE FROM repos WHERE id=?", rid)
        shutil.rmtree(gitops.path(name), ignore_errors=True)
        raise
    return {"name": name}


def _import(rid, name, url):
    try:
        gitops.import_from(name, url)
        db.update("repos", rid, status="ready", error=None, updated=time.time())
    except Exception as e:
        db.update("repos", rid, status="failed", error=str(e))


@api("/repos/{name}")
def repo_info(name):
    repo = get_repo(name, ready=False)
    out = {k: repo[k] for k in ("name", "description", "status", "error", "created")}
    out["allow_mac"] = bool(repo["allow_mac"])
    out["allow_buttons"] = bool(repo["allow_buttons"])
    out["clone_url"] = f"http://localhost:{config.PORT}/{repo['name']}.git"
    if repo["status"] == "ready":
        refs = gitops.branches(repo["name"])
        branch = gitops.head(repo["name"])  # read once: a push may change it at any moment
        sha = gitops.try_resolve(repo["name"], f"refs/heads/{branch}")
        out.update(refs, backup=backup.info(repo), default_branch=branch, empty=not refs["branches"],
                   commits=gitops.count_commits(repo["name"], sha) if sha else 0,
                   apps=db.q(APP + " WHERE a.repo_id=? ORDER BY a.name", repo["id"]),
                   **latest(repo))
    return out


@api("/repos/{name}", "PATCH")
def edit_repo(name, data):
    repo = get_repo(name)
    if "description" in data:
        db.update("repos", repo["id"], description=text_field(data, "description", "a description", 300, False))
    if "allow_mac" in data:
        db.update("repos", repo["id"], allow_mac=int(data["allow_mac"] is True))
    if "allow_buttons" in data:
        db.update("repos", repo["id"], allow_buttons=int(data["allow_buttons"] is True))
        control.offers(True)
    if "default_branch" in data:
        gitops.set_head(repo["name"], text_field(data, "default_branch", "a branch"))
        backup.changed()


@api("/repos/{name}", "DELETE")
def delete_repo(name):
    repo = get_repo(name, ready=False)
    if repo["status"] == "importing":
        raise ApiError("Wait for the import to finish first.", 409)
    runs = db.q("SELECT id FROM runs WHERE repo_id=?", repo["id"])
    for r in runs:
        runner.cancel(r["id"])
    end = time.time() + 20
    while any(r["id"] in runner._active for r in runs):
        if time.time() > end:
            raise ApiError("A pipeline is still stopping. Try again in a moment.", 409)
        time.sleep(0.1)
    for a in db.q("SELECT id FROM apps WHERE repo_id=?", repo["id"]):
        links.app_leaves(a["id"])
        deploy.delete_app(a["id"])
    gitops.to_trash(repo["name"])
    db.ex("DELETE FROM repos WHERE id=?", repo["id"])
    for r in runs:
        shutil.rmtree(config.LOGS / str(r["id"]), ignore_errors=True)


@api("/repos/{name}/branch", "DELETE")
def delete_branch(name, query):
    gitops.delete_branch(get_repo(name)["name"], query.get("name", ""))


# ---------- reviewing and merging branches ----------

def newest_runs(repo, sha):
    """The last run of each pipeline for a commit."""
    seen = {}
    for r in db.q(RUN + " WHERE u.repo_id=? AND u.sha=? ORDER BY u.id DESC LIMIT 50", repo["id"], sha):
        seen.setdefault(r["file"], r)
    return list(seen.values())


def verdict(runs):
    states = {r["status"] for r in runs}
    return "failed" if states & {"failed", "cancelled"} else "running" if states & {"queued", "running"} else "success" if "success" in states else None


@api("/repos/{name}/branches")
def list_branches(name):
    repo = get_repo(name)
    into = gitops.head(repo["name"])
    base = gitops.try_resolve(repo["name"], f"refs/heads/{into}")
    rows = [b for b in gitops.branches(repo["name"])["branches"] if b["name"] != into] if base else []
    with ThreadPoolExecutor(6) as pool:    # only the first time: the answers are kept
        far = list(pool.map(lambda b: gitops.distance(repo["name"], base, b["sha"]), rows))
    for b, (ahead, behind) in zip(rows, far):
        b.update(ahead=ahead, behind=behind, tests=verdict(newest_runs(repo, b["sha"])))
    return {"into": into, "items": rows}


@api("/repos/{name}/review")
def review(name, query):
    repo, branch = get_repo(name), query.get("branch", "")
    r, into = repo["name"], gitops.head(repo["name"])
    if branch == into:
        raise ApiError(f"{into} is the branch that others are merged into.")
    sha = gitops.try_resolve(r, f"refs/heads/{branch}")
    if not sha:
        raise ApiError(f"There is no branch called “{branch}”. It may have been merged and deleted.", 404)
    into_sha = gitops.resolve(r, f"refs/heads/{into}")
    base, conflicts = gitops.merge_base(r, into_sha, sha), []
    ahead, behind = gitops.distance(r, into_sha, sha)
    if base is None:
        state = "unrelated"
    elif not ahead:
        state = "merged"
    else:
        merged = True
        if base != into_sha:
            merged, conflicts = gitops.try_merge(r, into_sha, sha)
        state = "ready" if merged else "conflicts"
    commits = gitops.commits_between(r, into_sha, sha, 100) if ahead else []
    marks = {x["sha"]: x for x in db.q("SELECT sha,status,id FROM runs WHERE repo_id=? ORDER BY id", repo["id"])} if commits else {}
    for c in commits:
        m = marks.get(c["sha"])
        c["run"] = {"id": m["id"], "status": m["status"]} if m else None
    runs = newest_runs(repo, sha)
    # What a push starts depends on the pipeline files in it: the branch's own now, and both sides' together after a merge.
    on = lambda at, name: [wf for _, wf, err, _ in runner.workflows(repo, at) if not err and workflow.matches_push(wf, name)]
    expected = bool(on(sha, branch))
    both = sha if base == into_sha else gitops.preview(r, into_sha, sha, merged) if state == "ready" else None
    after = on(both, into) if both else []
    starts = [wf["name"] for wf in after]
    deploys = [j["deploy"]["name"] or repo["name"] for wf in after for j in wf["jobs"].values() if j["deploy"]]
    together = bool(both and base != into_sha and on(both, branch))
    return {"branch": branch, "sha": sha, "into": into, "into_sha": into_sha, "base": base, "ahead": ahead, "behind": behind, "state": state,
            "conflicts": conflicts[:50], "commits": commits, "runs": runs, "tests": verdict(runs), "expected": expected, "together": together, "starts": starts, "deploys": deploys}


@api("/repos/{name}/changes")
def changes(name, query):
    repo = get_repo(name)["name"]
    a, b = (query.get(k, "") for k in ("from", "to"))
    if not gitops.HEX.fullmatch(a) or not gitops.HEX.fullmatch(b):
        raise ApiError("That request isn't valid.")
    return ready_json(code.changes(repo, gitops.resolve(repo, a), gitops.resolve(repo, b)))


@api("/repos/{name}/merge", "POST")
def merge(name, data):
    repo = get_repo(name)
    source, into = text_field(data, "branch", "a branch"), text_field(data, "into", "a branch")
    sha, into_sha = data.get("sha"), data.get("into_sha")
    if not all(isinstance(x, str) and gitops.HEX.fullmatch(x) for x in (sha, into_sha)) or source == into:
        raise ApiError("That request isn't valid.")
    new = gitops.merge(repo["name"], source, sha, into, into_sha)
    if data.get("delete") is True and source != gitops.head(repo["name"]):
        try:
            gitops.delete_branch(repo["name"], source, sha)
        except gitops.GitError:
            pass    # something was pushed to it just now, so it stays
    return {"sha": new, "runs": runner.pushed(repo, into, into_sha, new)}


# ---------- folders on this Mac ----------

@api("/repos/{name}/folders")
def repo_folders(name):
    return folders.info(get_repo(name))


@api("/folders", "PUT")
def set_folders(data):
    if "roots" in data:
        folders.set_roots(data["roots"])
    if "editor" in data:
        folders.set_editor(data["editor"])


@api("/folders/open", "POST")
def open_folder(data):
    folders.show(data.get("path"), data.get("in"))


# ---------- code ----------

def ready_json(data):
    return Response(data, media_type="application/json")


@api("/repos/{name}/tree")
def tree(name, query):
    repo = get_repo(name)["name"]
    return ready_json(code.tree(repo, gitops.resolve(repo, query.get("ref") or "HEAD"), query.get("path", "")))


@api("/repos/{name}/file")
def file(name, query):
    repo = get_repo(name)["name"]
    return ready_json(code.file(repo, gitops.resolve(repo, query.get("ref") or "HEAD"), query.get("path", "")))


@api("/repos/{name}/raw")
def raw(name, query):
    repo, path = get_repo(name)["name"], query.get("path", "")
    data = gitops.blob(repo, query.get("ref") or "HEAD", path)
    ext = os.path.splitext(path)[1].lower()
    kind = code.IMAGES.get(ext) or ("text/plain; charset=utf-8" if b"\0" not in data[:8000] else "application/octet-stream")
    return Response(data, media_type=kind, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})


@api("/repos/{name}/commits")
def commits(name, query):
    repo = get_repo(name)["name"]
    page = max(1, int(query["page"])) if query.get("page", "").isdigit() else 1
    rows = gitops.log(repo, query.get("ref") or "HEAD", query.get("path"), (page - 1) * 30, 31)
    marks = {r["sha"]: r for r in db.q("SELECT sha,status,id FROM runs WHERE repo_id=(SELECT id FROM repos WHERE name=?) ORDER BY id", repo)}
    for r in rows:
        m = marks.get(r["sha"])
        r["run"] = {"id": m["id"], "status": m["status"]} if m else None
    return {"commits": rows[:30], "more": len(rows) > 30, "page": page}


@api("/repos/{name}/commit/{sha}")
def commit(name, sha):
    repo = get_repo(name)
    sha = gitops.resolve(repo["name"], sha)
    return ready_json(code.commit(repo["name"], sha, db.q(RUN + " WHERE u.repo_id=? AND u.sha=? ORDER BY u.id DESC LIMIT 5", repo["id"], sha)))


@api("/repos/{name}/files", "POST")
def save_file(name, data):
    repo = get_repo(name)
    path = text_field(data, "path", "a file name", 500)
    content = data.get("content")
    if content is not None and not isinstance(content, str):
        raise ApiError("That request isn't valid.")
    branch = text_field(data, "branch", "a branch")
    old_path = data.get("old_path")
    if data.get("new") and gitops.try_resolve(repo["name"], f"refs/heads/{branch}"):
        folder, _, leaf = gitops.clean_path(path).rpartition("/")
        try:
            exists = any(i["name"] == leaf for i in gitops.tree(repo["name"], f"refs/heads/{branch}", folder))
        except gitops.GitError:
            exists = False
        if exists:
            raise ApiError(f"There is already a file called “{path}”.", 409)
    changes = {}
    if isinstance(old_path, str) and old_path and old_path != path:
        changes[old_path] = None
    changes[path] = None if content is None else content.encode()
    verb = "Delete" if content is None else "Add" if data.get("new") else "Update"
    msg = text_field(data, "message", "a message", 2000, False) or f"{verb} {path}"
    old, new = gitops.write_files(repo["name"], branch, changes, msg, data.get("expect"))
    return {"sha": new, "runs": runner.pushed(repo, branch, old, new)}


# ---------- pipelines and runs ----------

@api("/repos/{name}/pipelines")
def pipelines(name):
    repo = get_repo(name)
    sha = gitops.try_resolve(repo["name"], "HEAD")
    branch = gitops.head(repo["name"])
    items = []
    for f, wf, err, _ in runner.workflows(repo, sha) if sha else []:
        items.append({"file": f, "name": wf["name"] if wf else f, "error": err, "warnings": wf["warnings"] if wf else [],
                      "on": wf["on"] if wf else {}, "jobs": [j["name"] for j in wf["jobs"].values()] if wf else [],
                      "mac": bool(wf) and any(j["runner"] == "mac" or (j["deploy"] or {}).get("type") == "process" for j in wf["jobs"].values())})
    return {"items": items, "branch": branch, "suggestions": templates.suggest(repo["name"], sha, branch, deploy.free_port())}


@api("/validate", "POST")
def validate(data):
    try:
        wf = workflow.parse(str(data.get("text", "")))
        return {"ok": True, "warnings": wf["warnings"], "jobs": [{"key": k, "name": j["name"], "needs": j["needs"]} for k, j in wf["jobs"].items()]}
    except workflow.WorkflowError as e:
        return {"ok": False, "error": str(e)}


@api("/repos/{name}/run", "POST")
def run_now(name, data):
    repo = get_repo(name)
    return {"id": runner.start_manual(repo, text_field(data, "file", "a pipeline"), text_field(data, "branch", "a branch"))}


@api("/runs")
def runs(query):
    where, args = "", []
    if query.get("repo"):
        where, args = " WHERE u.repo_id=?", [get_repo(query["repo"])["id"]]
    page = max(1, int(query["page"])) if query.get("page", "").isdigit() else 1
    rows = with_jobs(db.q(RUN + where + " ORDER BY u.id DESC LIMIT 26 OFFSET ?", *args, (page - 1) * 25))
    return {"runs": rows[:25], "more": len(rows) > 25, "page": page}


@api("/runs/{id:int}")
def run_info(id):
    run = db.one(RUN + " WHERE u.id=?", id)
    if not run:
        raise ApiError("That run no longer exists.", 404)
    run["jobs"] = db.q("SELECT id,key,name,needs,spec,status,started,finished FROM jobs WHERE run_id=? ORDER BY id", id)
    for j in run["jobs"]:
        spec = json.loads(j.pop("spec"))
        j["needs"] = json.loads(j["needs"])
        j["where"] = "This Mac" if spec["runner"] == "mac" else spec["container"] or ""
        j["port"] = spec["deploy"]["port"] if spec["deploy"] else None
        j["steps"] = db.q("SELECT id,name,status,started,finished FROM steps WHERE job_id=? ORDER BY idx", j["id"])
        j["tests"] = results.job(id, j["steps"], spec)
        j["broke"] = results.broke(j["steps"], spec) if j["status"] == "failed" else None
    return run


@api("/runs/{id:int}/cancel", "POST")
def cancel_run(id):
    get_row("runs", id, "run")
    runner.cancel(id)


@api("/runs/{id:int}/rerun", "POST")
def rerun(id):
    run = get_row("runs", id, "run")
    return {"id": runner.start_manual(db.one("SELECT * FROM repos WHERE id=?", run["repo_id"]), run["file"], run["branch"], run["sha"], "rerun")}


@api("/steps/{id:int}/log")
def step_log(id, query):
    step = db.one("SELECT s.id,s.status,j.run_id FROM steps s JOIN jobs j ON j.id=s.job_id WHERE s.id=?", id)
    if not step:
        raise ApiError("That step no longer exists.", 404)
    offset = int(query["offset"]) if query.get("offset", "").isdigit() else 0
    done = step["status"] in runner.DONE
    try:
        with open(runner.step_log(step["run_id"], id), "rb") as f:
            f.seek(offset)
            data = f.read(512 * 1024)
    except OSError:
        data = b""
    full = len(data) == 512 * 1024
    if full or not done:  # don't split a character between two reads
        for back in range(1, min(4, len(data) + 1)):
            if data[-back] >= 0xC0:
                need = 2 if data[-back] < 0xE0 else 3 if data[-back] < 0xF0 else 4
                if need > back:
                    data = data[:-back]
                break
            if data[-back] < 0x80:
                break
    return {"text": data.decode("utf-8", "replace"), "offset": offset + len(data), "done": done and not full}


@api("/steps/{id:int}/log.txt")
def step_log_file(id):
    step = db.one("SELECT j.run_id FROM steps s JOIN jobs j ON j.id=s.job_id WHERE s.id=?", id)
    if not step or not runner.step_log(step["run_id"], id).is_file():
        raise ApiError("There is no log for that step.", 404)
    return FileResponse(runner.step_log(step["run_id"], id), media_type="text/plain; charset=utf-8")


# ---------- secrets ----------

@api("/repos/{name}/secrets")
def secrets(name):
    return {"items": db.q("SELECT name,updated FROM secrets WHERE repo_id=? ORDER BY name", get_repo(name)["id"])}


@api("/repos/{name}/secrets", "PUT")
def put_secret(name, data):
    key = text_field(data, "name", "a name", 100)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ApiError("Secret names can use letters, numbers and underscores, and can't start with a number.")
    value = data.get("value")
    if not isinstance(value, str) or not value or len(value) > 64_000:
        raise ApiError("Enter a value.")
    db.ex("INSERT INTO secrets VALUES(?,?,?,?) ON CONFLICT(repo_id,name) DO UPDATE SET value=excluded.value, updated=excluded.updated",
          get_repo(name)["id"], key, value, time.time())


@api("/repos/{name}/secrets/{key}", "DELETE")
def delete_secret(name, key):
    db.ex("DELETE FROM secrets WHERE repo_id=? AND name=?", get_repo(name)["id"], key)


# ---------- backup ----------

@api("/repos/{name}/backup")
def get_backup(name):
    return {"backup": backup.info(get_repo(name))}


@api("/repos/{name}/backup", "PUT")
def put_backup(name, data):
    repo = get_repo(name)
    url = backup.check_url(text_field(data, "url", "an address", 500))
    if data.get("public_ok") is not True and backup.is_public(url):
        raise ApiError("Anyone can see the repo at that address.", 409)
    db.ex("INSERT INTO backups(repo_id,url) VALUES(?,?) ON CONFLICT(repo_id) DO UPDATE SET url=excluded.url, sha=NULL, branch=NULL, saved=NULL", repo["id"], url)
    backup.ask(repo["id"])


@api("/repos/{name}/backup", "PATCH")
def edit_backup(name, data):
    db.ex("UPDATE backups SET auto=? WHERE repo_id=?", int(data.get("auto") is True), get_repo(name)["id"])
    backup.changed()


@api("/repos/{name}/backup", "POST")
def backup_now(name):
    repo = get_repo(name)
    if not db.one("SELECT repo_id FROM backups WHERE repo_id=?", repo["id"]):
        raise ApiError("Backup isn't set up for this repo.", 409)
    backup.ask(repo["id"])


@api("/repos/{name}/backup", "DELETE")
def delete_backup(name):
    db.ex("DELETE FROM backups WHERE repo_id=?", get_repo(name)["id"])


# ---------- full backups ----------

@api("/full")
def get_full():
    return fullbackup.info()


@api("/full", "PATCH")
def edit_full(data):
    if fullbackup._job.get("busy"):
        raise ApiError("Wait until the backup or restore has finished.", 409)
    if "folder" in data:
        fullbackup.set_folder(text_field(data, "folder", "a folder", 1000))
    if "password" in data:
        fullbackup.set_password(data["password"])
    if "auto" in data:
        fullbackup.change(auto=data["auto"] is True)
    if data.get("every") in fullbackup.EVERY:
        fullbackup.change(every=data["every"])
    if type(data.get("keep")) is int and 1 <= data["keep"] <= 1000:
        fullbackup.change(keep=data["keep"])
    if "database" in data:
        fullbackup.choose(text_field(data, "database", "a database"), data.get("on") is True)
        fullbackup.found(True)


@api("/full/run", "POST")
def run_full():
    fullbackup.run()


@api("/full/open", "POST")
def open_full(data):
    return fullbackup.unlock(text_field(data, "file", "the backup's address", 1000), data.get("password"))


@api("/full/restore", "POST")
def restore_full(data):
    token, name = data.get("token"), data.get("name")
    if data.get("what") == "repo":
        fullbackup.restore_repo(token, name)
    elif data.get("what") == "database":
        fullbackup.restore_database(token, name)
    elif data.get("what") == "all":
        fullbackup.restore_all(token, data.get("data") is True)
    else:
        raise ApiError("That request isn't valid.")


@api("/full/show", "POST")
def show_full(data):
    if data.get("file") not in [f["path"] for f in fullbackup.files(fullbackup.settings()["folder"])]:
        raise ApiError("That backup isn't there any more.", 404)
    folders.finder(data["file"])


@api("/full/restored", "DELETE")
def dismiss_restored():
    fullbackup.dismiss()


# ---------- the connection to Cloudflare ----------

@api("/cloudflare")
def cloudflare_info():
    return cloudflare.info()


@api("/cloudflare", "PUT")
def connect_cloudflare(data):
    return cloudflare.connect(text_field(data, "key", "the key", 500), text_field(data, "zone", "a domain", required=False) or None)


@api("/cloudflare/check", "POST")
def check_cloudflare():
    return cloudflare.check()


@api("/cloudflare", "DELETE")
def disconnect_cloudflare():
    links.leave()
    cloudflare.disconnect()


# ---------- public links ----------

@api("/links")
def all_links():
    return links.info()


@api("/links", "POST")
def share_app(data):
    if type(data.get("app")) is not int:
        raise ApiError("That request isn't valid.")
    return links.share(data["app"], text_field(data, "name", "a name for the address", 63), data.get("emails"), data.get("hours", 24))


@api("/links/{id:int}", "PATCH")
def change_link(id, data):
    if "hours" in data:
        links.keep_on(id, data["hours"])
    if "emails" in data or "hours" not in data:
        links.let_in(id, data.get("emails"))


@api("/links/{id:int}", "DELETE")
def turn_off_link(id):
    return links.turn_off(id)


@api("/links/{id:int}/forget", "POST")
def forget_link(id):
    links.forget(id)


# ---------- apps ----------

@api("/apps")
def apps(query):
    if query.get("repo"):
        rows = db.q(APP + " WHERE a.repo_id=? ORDER BY a.name", get_repo(query["repo"])["id"])
    else:
        rows = db.q(APP + " ORDER BY r.name, a.name")
    for a in rows:
        a["releases"] = db.q("SELECT id,run_id,number,sha,message,status,error,created FROM releases WHERE app_id=? ORDER BY id DESC LIMIT 10", a["id"])
    return {"apps": rows}


@api("/apps/{id:int}/{action}", "POST")
def app_action(id, action, data):
    app = get_row("apps", id, "app")
    if action == "stop":
        return deploy.stop_app(id)
    if app["status"] == "deploying":
        raise ApiError("This app is already being updated. Try again in a moment.", 409)
    if action == "start":
        rid = app["release_id"]
    elif action == "rollback":
        rid = data.get("release")
        if not db.one("SELECT id FROM releases WHERE id=? AND app_id=? AND status='ready'", rid, id):
            raise ApiError("That version is no longer available.", 404)
    else:
        raise ApiError("Unknown action.", 404)
    if not rid:
        raise ApiError("This app has no working version yet. Run its pipeline first.", 409)
    deploy.switch(id, rid)


@api("/apps/{id:int}/log")
def app_logs(id):
    return {"text": deploy.read_log(get_row("apps", id, "app"))}


@api("/apps/{id:int}", "DELETE")
def remove_app(id):
    get_row("apps", id, "app")
    links.app_leaves(id)
    deploy.delete_app(id)


# ---------- watching ----------

def web_address(data, key, required=True):
    url = text_field(data, key, "a web address", 500, required)
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    try:
        u = urlsplit(url)
        ok = u.scheme in ("http", "https") and u.hostname and not u.username and not u.password and (u.port or 1) and not re.search(r"\s", url)
    except ValueError:
        ok = False
    if not ok:
        raise ApiError("Enter a web address such as https://example.com, without a user name or password.")
    return url


@api("/watch")
def watch():
    return monitor.overview()


@api("/watch", "PATCH")
def edit_watch(data):
    key = text_field(data, "key", "an app", 300)
    if not db.one("SELECT key FROM watch WHERE key=?", key):
        raise ApiError("That app is no longer there.", 404)
    for f in ("alert", "hidden"):
        if f in data:
            db.ex(f"UPDATE watch SET {f}=? WHERE key=?", int(data[f] is True), key)
    if "title" in data:
        db.ex("UPDATE watch SET title=? WHERE key=?", text_field(data, "title", "a name", 80, False) or None, key)
    if "link" in data:
        db.ex("UPDATE watch SET link=? WHERE key=?", web_address(data, "link", False), key)


@api("/watch/alerts", "PUT")
def set_alerts(data):
    monitor.set_setting("alerts", data.get("on") is True)


@api("/watch/test", "POST")
def test_alert():
    if not monitor.notify("Nook", "Notifications work. You'll hear from Nook when an app goes down."):
        raise ApiError("macOS didn't accept the notification.")


@api("/watch/log")
def watch_log(query):
    text = monitor.log(query.get("key", ""), query.get("container", ""))
    if text is None:
        raise ApiError("That container is no longer there.", 404)
    return {"text": text}


@api("/watch/do", "POST")
def watch_do(data):
    key, action = text_field(data, "key", "an app", 300), data.get("action")
    if key.startswith("program:"):
        return programs.do(key, action, data.get("sha"))
    if action in ("start", "stop", "restart"):
        return control.act(key, action)
    control.press(key, text_field(data, "repo", "a repo"), text_field(data, "sha", "a commit"), text_field(data, "button", "a button"))


@api("/watch/output")
def watch_output(query):
    return {"text": control.output(query.get("key", "")) or ""}


@api("/repos/{name}/buttons")
def repo_buttons(name):
    _, apps, error = control.read(get_repo(name))
    return {"apps": apps, "error": error}


@api("/watch/sites", "POST")
def add_site(data):
    url = web_address(data, "url")
    if urlsplit(url).netloc in HOSTS:
        raise ApiError("That is Nook itself. If you can read this, it's running.")
    if db.one("SELECT id FROM sites WHERE url=?", url):
        raise ApiError("Nook already watches that address.", 409)
    db.ex("INSERT INTO sites(name,url,created) VALUES(?,?,?)", text_field(data, "name", "a name", 80, False) or urlsplit(url).netloc, url, time.time())
    monitor.check_soon()


@api("/watch/sites/{id:int}", "DELETE")
def delete_site(id):
    db.ex("DELETE FROM sites WHERE id=?", id)
    db.ex("DELETE FROM watch WHERE key=?", f"site:{id}")
    monitor.check_soon()


# ---------- your phone ----------

@api("/phone")
def phones():
    return phone.info()


@api("/phone/code", "POST")
def phone_code():
    return phone.new_code()


@api("/phone/{id:int}", "DELETE")
def forget_phone(id):
    phone.forget(id)


# ---------- git over HTTP ----------

async def git_http(request):
    name, rest = request.path_params["repo"], request.path_params["rest"]
    repo = db.one("SELECT name FROM repos WHERE name=? AND status='ready'", name)
    if not repo or rest not in ("info/refs", "git-upload-pack", "git-receive-pack"):
        return PlainTextResponse(f"There is no repo called “{name}” here. Create it at http://localhost:{config.PORT}/new first.\n", 404)
    h = request.headers
    env = gitops.env(GIT_PROJECT_ROOT=str(config.REPOS), GIT_HTTP_EXPORT_ALL="1", PATH_INFO=f"/{repo['name']}.git/{rest}",
                     REQUEST_METHOD=request.method, QUERY_STRING=request.url.query, CONTENT_TYPE=h.get("content-type", ""),
                     REMOTE_USER="nook", REMOTE_ADDR="127.0.0.1", GIT_HTTP_MAX_REQUEST_BUFFER="100M")
    if "content-length" in h:
        env["CONTENT_LENGTH"] = h["content-length"]
    if "content-encoding" in h:
        env["HTTP_CONTENT_ENCODING"] = h["content-encoding"]
    if "git-protocol" in h:
        env["GIT_PROTOCOL"] = h["git-protocol"]
    p = await asyncio.create_subprocess_exec(config.GIT, "http-backend", stdin=asyncio.subprocess.PIPE,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env)
    try:
        if request.method == "POST":
            async for chunk in request.stream():
                p.stdin.write(chunk)
                await p.stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass
    except BaseException:
        p.kill()
        raise
    p.stdin.close()
    code, headers = 200, {}
    while line := (await p.stdout.readline()).decode("latin-1").strip():
        k, v = line.split(":", 1)
        if k.lower() == "status":
            code = int(v.split()[0])
        else:
            headers[k] = v.strip()

    async def body():
        try:
            while chunk := await p.stdout.read(65536):
                yield chunk
            await p.wait()
        finally:
            if p.returncode is None:
                p.kill()
            runner.wake.set()
    return StreamingResponse(body(), code, headers)


# ---------- pages ----------

FOREVER = "public, max-age=31536000, immutable"  # these file names change whenever their contents do

async def page(request):
    rel = request.path_params.get("path", "")
    if rel.startswith("static/"):
        f = (config.STATIC / rel[7:]).resolve()
        if config.STATIC in f.parents and f.is_file():
            return FileResponse(f, media_type=mimetypes.guess_type(f.name)[0], headers={"Cache-Control": FOREVER if rel.startswith("static/assets/") else "no-cache"})
        return PlainTextResponse("Not found\n", 404)
    if rel.startswith("api/"):
        return JSONResponse({"error": "Not found"}, 404)
    return FileResponse(config.STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@contextlib.asynccontextmanager
async def lifespan(_app):
    config.ensure_dirs()
    db.init()
    await run_in_threadpool(runner.start)
    await run_in_threadpool(backup.start)
    monitor.start()
    await run_in_threadpool(fullbackup.start)
    await run_in_threadpool(links.start)
    for r in db.q("SELECT name FROM repos WHERE status='ready'"):
        code.warm(r["name"])
    threading.Thread(target=deploy.start, daemon=True).start()
    print(f"Nook is ready: http://localhost:{config.PORT}", file=sys.stderr)
    yield
    await run_in_threadpool(tunnel.shutdown)
    backup.shutdown()
    fullbackup.shutdown()
    monitor.shutdown()
    control.shutdown()
    await run_in_threadpool(programs.shutdown)
    await run_in_threadpool(runner.shutdown)
    await run_in_threadpool(deploy.shutdown)


def build():
    routes = ROUTES + [Route("/{repo}.git/{rest:path}", git_http, methods=["GET", "POST"]), Route("/{path:path}", page)]
    return Guard(Starlette(routes=routes, lifespan=lifespan))


app = build()
