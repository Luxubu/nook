"""Finds the folders on this Mac where each repo is worked on. Only looks: nothing in them is ever changed."""
import os
import re
import shlex
import subprocess
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import config, db, gitops, monitor

DEPTH = 5            # how far below a chosen folder a project may be
LONGEST = 4          # seconds to spend looking
FRESH = 10           # seconds before looking again
SKIP = {"node_modules", "target", "venv", "vendor", "dist", "build", "__pycache__", "Library"}
EDITORS = ("Visual Studio Code", "Cursor", "Antigravity", "Windsurf", "Zed", "Sublime Text", "Nova", "IntelliJ IDEA", "PyCharm", "WebStorm", "RustRover", "GoLand")
_lock = threading.Lock()
_seen = {"at": 0, "roots": None, "found": [], "cut": False}


class FolderError(gitops.GitError):
    pass


def git(folder, *args):
    """Read-only git in someone's working folder. Without its file watcher, which is a program the folder can choose."""
    try:
        p = subprocess.run([config.GIT, "-C", folder, "-c", "core.fsmonitor=false", "-c", "core.quotepath=off", *args],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=15, env=gitops.env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout.decode("utf-8", "replace") if not p.returncode else None


def short(path):
    home = str(Path.home())
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def typed(path):
    """The path as you would type it in Terminal."""
    s = short(path)
    return "~/" + shlex.quote(s[2:]) if s.startswith("~/") else shlex.quote(s)


# ---------- settings ----------

def roots():
    return monitor.setting("folders", ["~/workspace"])


def set_roots(given):
    if not isinstance(given, list) or not all(isinstance(x, str) for x in given) or len(given) > 10:
        raise FolderError("Enter up to 10 folders.")
    out, home = [], Path.home().resolve()
    for text in (x.strip() for x in given):
        if not text:
            continue
        p = Path(text).expanduser()
        if not p.is_absolute() or not p.is_dir():
            raise FolderError(f"There is no folder called {text}. Enter it in full, such as ~/workspace.")
        p = p.resolve()
        if p == home or p in home.parents or home / "Library" in (p, *p.parents):
            raise FolderError(f"{text} is too much to look through. Choose the folder that holds your projects.")
        if short(str(p)) not in out:
            out.append(short(str(p)))
    monitor.set_setting("folders", out)
    forget()


def editors():
    return [n for n in EDITORS if _app(n)]


def _app(name):
    return next((str(p) for d in config.PROGRAMS if (p := Path(d).expanduser() / f"{name}.app").is_dir()), None)


def set_editor(name):
    if name not in editors():
        raise FolderError("That editor isn't on this Mac.")
    monitor.set_setting("editor", name)


def editor():
    have, now = editors(), monitor.setting("editor", None)
    return now if now in have else have[0] if len(have) == 1 else None


# ---------- finding ----------

def _projects(tops):
    """Every folder with a .git in it. Links aren't followed, and a project isn't searched for more projects."""
    out, end, cut = [], time.time() + LONGEST, False
    todo = [(str(Path(t).expanduser()), 0) for t in tops]
    while todo:
        if time.time() > end:
            cut = True
            break
        path, depth = todo.pop()
        try:
            if Path(path) == config.DATA:
                continue
            if os.path.lexists(os.path.join(path, ".git")):
                out.append(path)
                continue
            if depth < DEPTH:
                with os.scandir(path) as d:
                    todo += [(e.path, depth + 1) for e in d if not e.name.startswith(".") and e.name not in SKIP and e.is_dir(follow_symlinks=False)]
        except OSError:
            pass   # not allowed to look, or it has just gone
    return sorted(set(out)), cut


def nook_name(url):
    """The repo in this Nook that an address belongs to, or None."""
    try:
        u = urlsplit(url)
        if u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1") and (u.port or 80) == config.PORT:
            return re.sub(r"\.git$", "", unquote(u.path).strip("/")).lower() or None
        if u.scheme in ("", "file"):
            p = Path(unquote(u.path) if u.scheme else url)
            if p.is_absolute() and p.resolve().parent == config.REPOS:
                return re.sub(r"\.git$", "", p.name).lower()
    except ValueError:
        pass
    return None


def place(url):
    """An address without its user name, password and spelling differences: github.com/me/project."""
    m = re.match(r"(?:[^/@]+@)?([^/:]+):(?!//)(.+)", url)
    if m:
        out = f"{m[1]}/{m[2]}"
    elif "://" in url:
        out = re.sub(r"^\w[\w+.-]*://(?:[^/]*@)?", "", url)
    else:
        out = short(url)
    return re.sub(r"\.git$", "", out.rstrip("/"))


def _look(path):
    """Where one project folder sends its code."""
    said = git(path, "remote", "-v")
    if said is None:
        return None
    remotes = {m[1]: m[2] for m in re.finditer(r"^(\S+)\t(.*) \(push\)$", said, re.M)}
    conf = dict(x.split("\n", 1) for x in (git(path, "config", "-z", "--get-regexp", r"^(branch\..*\.(remote|pushremote|merge)|remote\.pushdefault)$") or "").split("\0") if "\n" in x)
    branch = (git(path, "symbolic-ref", "-q", "--short", "HEAD") or "").strip()
    to = (conf.get(f"branch.{branch}.pushremote") or conf.get("remote.pushdefault") or conf.get(f"branch.{branch}.remote")
          or (next(iter(remotes)) if len(remotes) == 1 else "origin"))
    url = remotes.get(to) or (to if "/" in to else None)
    mine = [n for n in remotes if nook_name(remotes[n])]
    link = to if to in mine else next(iter(mine), None)
    merge = conf.get(f"branch.{branch}.merge", "")
    return {"path": path, "repo": nook_name(remotes[link]) if link else None, "remote": link, "direct": bool(link) and link == to,
            "to": place(url) if url and not nook_name(url) else None, "places": [place(u) for u in remotes.values() if not nook_name(u)],
            "upstream": merge[11:] if conf.get(f"branch.{branch}.remote") == link and merge.startswith("refs/heads/") else branch}


def find():
    with _lock:
        tops = roots()
        if _seen["roots"] != tops or time.time() - _seen["at"] > FRESH:
            paths, cut = _projects(tops)
            with ThreadPoolExecutor(8) as pool:
                found = [f for f in pool.map(_look, paths) if f]
            _seen.update(at=time.time(), roots=tops, found=found, cut=cut)
        return [f for f in _seen["found"] if os.path.lexists(os.path.join(f["path"], ".git"))]


def forget():
    with _lock:
        _seen["at"] = 0


# ---------- one repo ----------

def _state(repo, f):
    """What is in a folder but not in Nook, and the other way round."""
    out = {"path": f["path"], "shown": short(f["path"]), "remote": f["remote"], "direct": f["direct"], "to": f["to"],
           "branch": None, "changed": None, "ahead": None, "behind": None, "new_branch": False}
    said = git(f["path"], "status", "--porcelain=v2", "--branch")
    if said is None:
        return out
    lines = said.splitlines()
    head = {k: v for k, v in (x[2:].split(" ", 1) for x in lines if x.startswith("# branch."))}
    out["changed"] = sum(not x.startswith("#") for x in lines)
    sha, branch = head.get("branch.oid", ""), head.get("branch.head", "")
    out["branch"] = None if branch == "(detached)" else branch
    if not gitops.HEX.fullmatch(sha) or not out["branch"]:
        return out
    theirs = gitops.try_resolve(repo, f"refs/heads/{f['upstream'] or branch}")
    if not theirs:
        out["new_branch"] = True
    elif theirs == sha:
        out.update(ahead=0, behind=0)
        return out
    # Nook's copy borrows the folder's commits to compare them, so nothing has to be fetched into the folder.
    objects = (git(f["path"], "rev-parse", "--path-format=absolute", "--git-path", "objects") or "").rstrip("\n")
    try:
        if not theirs:   # what is on no branch in Nook
            out["ahead"] = int(gitops.text(repo, "rev-list", "--count", sha, "--not", "--branches", "--", extra_env={"GIT_ALTERNATE_OBJECT_DIRECTORIES": objects}))
            return out
        behind, ahead = gitops.text(repo, "rev-list", "--left-right", "--count", f"{theirs}...{sha}", "--",
                                    extra_env={"GIT_ALTERNATE_OBJECT_DIRECTORIES": objects}).split()
        out.update(ahead=int(ahead), behind=int(behind))
    except (gitops.GitError, ValueError):
        pass
    return out


def _same_project(repo, f, known):
    """Is this another copy of the repo, one that isn't connected to Nook?"""
    if any(p.lower() in known for p in f["places"]):
        return True
    if not any(p.lower().rsplit("/", 1)[-1] == repo.lower() for p in f["places"]):
        return False
    first = (git(f["path"], "rev-list", "--max-parents=0", "HEAD") or "").split()   # same name: does it also start the same way?
    return any(gitops.try_resolve(repo, x) for x in first)


def info(repo):
    name, found = repo["name"], find()
    # Asked again for these few: you may have just switched branches.
    mine = [now for f in found if f["repo"] == name.lower() and (now := _look(f["path"])) and now["repo"] == f["repo"]]
    backup = db.one("SELECT url FROM backups WHERE repo_id=?", repo["id"])
    known = {p.lower() for f in mine for p in f["places"]} | ({place(backup["url"]).lower()} if backup else set())
    with ThreadPoolExecutor(6) as pool:
        folders = list(pool.map(lambda f: _state(name, f), mine))
        others = [f for f, yes in zip(found, pool.map(lambda f: not f["repo"] and _same_project(name, f, known), found)) if yes]
    folders.sort(key=lambda f: (not f["direct"], f["path"]))
    # A new clone goes next to the others.
    usual = Counter(os.path.dirname(f["path"]) for f in found if f["direct"]).most_common(1)
    top = usual[0][0] if usual else next((str(Path(r).expanduser()) for r in roots()), None)
    return {"folders": folders, "others": [{"path": f["path"], "shown": short(f["path"]), "to": f["to"]} for f in others],
            "place": typed(os.path.join(top, name)) if top else None, "roots": roots(), "cut": _seen["cut"], "editor": editor(), "editors": editors()}


def show(path, where):
    """Open one of the folders found above, in Finder or your editor."""
    if path not in [f["path"] for f in find()]:
        forget()
        raise FolderError("That folder isn't there any more.")
    if where == "finder":
        args = ["-R", path]    # points at it; plain "open" would start a folder that is an app
    elif where == "editor":
        name = editor()
        if not name:
            raise FolderError("Choose your editor first.")
        args = ["-a", _app(name), path]
    else:
        raise FolderError("That request isn't valid.")
    _run_open(args)


def finder(path):
    _run_open(["-R", path])


def _run_open(args):
    if config.OPEN:
        with open(config.OPEN, "a") as f:
            f.write("\t".join(args) + "\n")
        return
    try:
        p = subprocess.run(["/usr/bin/open", *args], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        raise FolderError("macOS didn't open it. Try again.")
    if p.returncode:
        raise FolderError(p.stderr.decode("utf-8", "replace").strip()[:300] or "macOS didn't open it.")
