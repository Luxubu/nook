"""What needs you, for the top of the home page. Empty means that all is well."""
import time
from concurrent.futures import ThreadPoolExecutor

from . import db, folders, fullbackup, gitops, linkwatch, monitor, runner


def pipelines(repo):
    """The last result of every pipeline on the default branch: ([run id], how many pipelines there are)."""
    name = repo["name"]
    branch = gitops.head(name)
    sha = gitops.try_resolve(name, f"refs/heads/{branch}")
    out, there = [], runner.workflows(repo, sha) if sha else []
    for f, *_ in there:
        # Running an old commit again must not cover up what happened to a newer one.
        last = db.one("SELECT sha FROM runs WHERE repo_id=? AND file=? AND branch=? AND event<>'rerun' ORDER BY id DESC LIMIT 1", repo["id"], f, branch)
        if last:
            out.append(db.one("SELECT id FROM runs WHERE repo_id=? AND file=? AND branch=? AND sha=? ORDER BY id DESC LIMIT 1", repo["id"], f, branch, last["sha"])["id"])
    return out, len(there)


def state(runs):
    """One word for all of a repo's pipelines. A failure shows even while something else runs."""
    states = [r["status"] for r in runs]
    for s in ("failed", "running", "queued", "cancelled"):
        if s in states:
            return s
    return "success" if "success" in states else None


def count(n, one, many=None):
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _apps():
    s = monitor._state
    if s["docker"] is False:
        yield {"key": "docker", "tone": "bad", "text": "Docker isn't running", "note": "Your Docker apps and pipelines need it. Open Docker Desktop.", "to": "/apps", "action": "See apps"}
    for name, note in monitor.down_now():
        yield {"key": "app:" + name, "tone": "bad", "text": f"{name} is down", "note": note, "to": "/apps", "action": "Open"}
    if s["disk"] and s["disk"]["low"]:
        yield {"key": "disk", "tone": "warn", "text": "Your disk is almost full", "note": f"{s['disk']['free_gb']} GB is free.", "to": "/apps", "action": "Open"}


def _repo(repo):
    out = []
    for id_ in pipelines(repo)[0]:
        r = db.one("SELECT id,name,message,status FROM runs WHERE id=?", id_)
        if r and r["status"] == "failed":
            out.append({"key": f"run:{r['id']}", "tone": "bad", "text": f"{r['name']} failed in {repo['name']}", "note": r["message"], "to": f"/run/{r['id']}", "action": "See why"})
    b = db.one("SELECT status,error FROM backups WHERE repo_id=?", repo["id"])
    if b and b["status"] == "failed":
        out.append({"key": f"github:{repo['name']}", "tone": "bad", "text": f"The GitHub backup of {repo['name']} didn't work", "note": (b["error"] or "").split("\n")[0], "to": f"/r/{repo['name']}/settings#backup", "action": "See why"})
    return out


def _backup():
    s, said = fullbackup.settings(), fullbackup.trouble()
    made = db.one("SELECT 1 FROM full_backups WHERE status IN ('ok','partial')")
    item = {"key": "backup", "tone": "warn", "to": "/backup"}
    if not s["folder"] or not s["key"]:
        text = "Full backups aren't set up" if made else "No full backup yet"
        return [{**item, "text": text, "note": "Your secrets, run history and app databases exist only in Nook.", "action": "Set up"}]
    if said:
        return [{**item, "text": said, "note": None, "action": "Open"}]
    if not made and not fullbackup._job.get("busy"):
        return [{**item, "text": "No full backup yet", "note": "It's set up, but none has been made.", "action": "Open"}]
    return []


def _folder(name, f):
    now = folders._look(f["path"])
    if not now or now["repo"] != f["repo"]:
        return None
    s = folders._state(name, now)
    parts = [count(s["ahead"], "commit") + " not pushed"] if s["ahead"] else []
    if s["changed"]:
        parts.append(count(s["changed"], "change") + " not committed")
    if not parts:
        return None
    return {"key": "folder:" + f["path"], "tone": "warn", "text": f"{name} has work you haven't pushed", "note": " · ".join([*([s["branch"]] if s["branch"] else []), *parts]), "folder": f["path"], "shown": s["shown"], "action": "Open folder"}


def items():
    repos = db.q("SELECT id,name FROM repos WHERE status='ready' ORDER BY updated DESC")
    names = {r["name"].lower(): r["name"] for r in repos}
    with ThreadPoolExecutor(8) as pool:
        work = pool.map(lambda f: _folder(names[f["repo"]], f), [f for f in folders.find() if f["repo"] in names])
        return [*_apps(), *linkwatch.attention(), *(x for r in repos for x in _repo(r)), *_backup(), *(x for x in work if x)]


def info():
    began = monitor._state["began"]
    return {"items": items(), "ready": monitor._state["checked"] is not None or bool(began) and time.time() - began > 60}
