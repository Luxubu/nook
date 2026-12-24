"""Full backups: everything Nook stores and your app databases, in one encrypted file, in a folder you choose."""
import base64
import errno
import json
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import archive, config, databases, db, deploy, gitops, monitor, runner
from .archive import ArchiveError
from .databases import DatabaseError

EVERY = {1: "day", 7: "week"}
LATE = 7 * 86400          # remind after this long without a backup
RETRY = 3600
READY = config.DATA / "restore"           # a whole restore, waiting for Nook to restart
MARK = config.DATA / "restored.json"      # what the last whole restore did
PARTS = ("nook.db", "repos", "logs", "apps", "trash")

_stop, _wake, _lock = threading.Event(), threading.Event(), threading.Lock()
_job = {"kind": None}      # what is happening now, or happened last
_open = {}                 # token -> (path, key, contents, until)
_seen = {"away": True}
restart = None             # set by __main__: ends the server, which then starts again


class BackupError(Exception):
    pass


# ---------- settings ----------

def settings():
    return {"folder": None, "auto": True, "every": 1, "keep": 10, "skip": [], "use": [], "key": None, "salt": None, **monitor.setting("full", {})}


def change(**fields):
    monitor.set_setting("full", {**settings(), **fields})


def tidy(text):
    text = (text or "").strip()
    p = Path(text).expanduser()
    if not text or not p.is_absolute():
        raise BackupError("Enter the full path of a folder, such as /Volumes/My Drive/Nook.")
    return p


def drive(path):
    """The drive a folder is on, if it is one that can be unplugged."""
    parts = Path(path).parts
    return Path(*parts[:3]) if len(parts) > 2 and parts[1] == "Volumes" else None


def away(folder):
    d = drive(folder)
    return bool(d) and not os.path.ismount(d)


def same_disk(folder):
    p = Path(folder)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return os.stat(p).st_dev == os.stat(config.DATA).st_dev
    except OSError:
        return False


def explain(e):
    if isinstance(e, PermissionError) or getattr(e, "errno", None) == errno.EPERM:
        return "macOS doesn't let Nook write there. Allow it for Python in System Settings > Privacy & Security > Files and Folders, or choose another folder."
    if getattr(e, "errno", None) == errno.ENOSPC:
        return "There isn't enough space for the backup."
    if getattr(e, "errno", None) == errno.EROFS:
        return "That drive can only be read. It may need to be formatted for Mac first."
    if isinstance(e, OSError) and e.errno in (errno.ENXIO, errno.EIO, errno.ENOENT):
        return "The drive was unplugged, or its files can't be reached."
    return str(e)


def set_folder(text):
    p = tidy(text)
    if away(p):
        raise BackupError(f"The drive “{drive(p).name}” isn't connected.")
    if p.resolve() == config.DATA or config.DATA in p.resolve().parents:
        raise BackupError("Choose a folder outside Nook's own, or the backups would be lost with it.")
    try:
        p.mkdir(parents=True, exist_ok=True)
        test = p / f".nook-{secrets.token_hex(4)}"
        test.write_bytes(b"")
        test.unlink()
    except OSError as e:
        raise BackupError(explain(e))
    change(folder=str(p))


def set_password(password):
    if not isinstance(password, str) or len(password) < 10:
        raise BackupError("Use at least 10 characters. A few random words work well.")
    if len(password) > 500:
        raise BackupError("That password is too long.")
    salt = secrets.token_bytes(16)
    # The password itself is never kept: only the key made from it, which opens nothing but these backups.
    change(key=base64.b64encode(archive.derive(password, salt)).decode(), salt=salt.hex())


def choose(name, on):
    s = settings()
    skip, use = set(s["skip"]) - {name}, set(s["use"]) - {name}
    (use if on else skip).add(name)
    change(skip=sorted(skip), use=sorted(use))


# ---------- what there is ----------

def drives():
    out = []
    try:
        for d in sorted(os.scandir("/Volumes"), key=lambda d: d.name.lower()):
            if d.is_symlink() or d.name.startswith((".", "com.apple.TimeMachine")) or not os.path.ismount(d.path):
                continue
            out.append({"name": d.name, "path": d.path, "free": shutil.disk_usage(d.path).free, "writable": os.access(d.path, os.W_OK)})
    except OSError:
        pass
    return out


def chosen(c, s):
    return c["postgres"] and c["name"] not in s["skip"] and (c["running"] or c["name"] in s["use"])


_kept = {"at": 0, "data": None}


def found(fresh=False):
    if fresh or time.time() - _kept["at"] > 15:
        s = settings()
        try:
            cs = databases.find()
            data = [{"name": c["name"], "image": c["image"], "running": c["running"], "postgres": c["postgres"], "on": chosen(c, s)} for c in cs.values()]
            for gone in set(s["use"]) - set(cs):
                data.append({"name": gone, "image": None, "running": False, "postgres": True, "on": True})
            data = sorted(data, key=lambda c: (not c["on"], not c["running"], c["name"]))
        except DatabaseError:
            data = None
        _kept.update(at=time.time(), data=data)
    return _kept["data"]


def files(folder):
    out = []
    if folder and not away(folder):
        try:
            for f in os.scandir(folder):
                if f.name.endswith(".nookbackup") and not f.name.startswith(".") and f.is_file():
                    st = f.stat()
                    out.append({"path": f.path, "name": f.name, "size": st.st_size, "at": st.st_mtime})
        except OSError:
            pass
    return out


def info():
    s = settings()
    rows = db.q("SELECT id,at,file,size,status,error,detail FROM full_backups ORDER BY id DESC LIMIT 50")
    by_file = {r["file"]: r for r in rows}
    there = files(s["folder"])
    for f in there:
        r = by_file.get(f["path"])
        f.update(at=r["at"] if r else f["at"], status=r["status"] if r else None, detail=json.loads(r["detail"]) if r else None)
    last = next((r for r in rows if r["status"] != "running"), None)
    good = db.one("SELECT max(at) at FROM full_backups WHERE status IN ('ok','partial')")["at"]
    job = {k: v for k, v in _job.items()}
    return {
        "folder": s["folder"], "auto": s["auto"], "every": s["every"], "keep": s["keep"], "password": bool(s["key"]),
        "away": bool(s["folder"]) and away(s["folder"]), "drive": drive(s["folder"]).name if s["folder"] and drive(s["folder"]) else None,
        "same_disk": bool(s["folder"]) and not away(s["folder"]) and same_disk(s["folder"]),
        "drives": drives(), "files": sorted(there, key=lambda f: -f["at"]), "databases": found(),
        "repos": db.one("SELECT count(*) n FROM repos WHERE status='ready'")["n"],
        "last": {"at": last["at"], "status": last["status"], "error": last["error"], "detail": json.loads(last["detail"])} if last else None,
        "good": good, "late": bool(good) and time.time() - good > LATE,
        "job": job if job["kind"] else None,
        "restored": json.loads(MARK.read_text()) if MARK.exists() else None,
    }


def trouble():
    """A few words for the menu, if a backup needs attention."""
    s = settings()
    if not s["folder"] or not s["key"] or _job.get("busy"):
        return None
    last = db.one("SELECT status FROM full_backups ORDER BY id DESC LIMIT 1")
    if last and last["status"] in ("failed", "partial"):
        return "The last backup failed" if last["status"] == "failed" else "The last backup is missing something"
    good = db.one("SELECT max(at) at FROM full_backups WHERE status IN ('ok','partial')")["at"]
    return "The last backup is old" if good and time.time() - good > LATE else None


# ---------- one thing at a time ----------

def begin(kind, text, work):
    with _lock:
        if _job.get("busy"):
            raise BackupError("Nook is still busy with another backup or restore.")
        _job.clear()
        _job.update(kind=kind, busy=True, text=text, done=0, total=0, error=None, result=None, began=time.time())

    def go():
        try:
            _job["result"] = work()
        except Exception as e:
            known = isinstance(e, (BackupError, ArchiveError, DatabaseError, gitops.GitError, OSError))
            if not known:
                print(f"{kind}: {e!r}", file=sys.stderr)
            _job["error"] = explain(e) if known else "Something went wrong. The reason is in Nook's own log."
        finally:
            _job["busy"] = False
    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t


def say(text):
    _job["text"] = text


def _tick(n):
    _job["done"] = _job.get("done", 0) + n


# ---------- making one ----------

def _snapshot(to):
    src = sqlite3.connect(config.DB)
    dst = sqlite3.connect(to)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.execute("DELETE FROM full_backups WHERE status='running'")    # this very one
        dst.commit()
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("Nook's own database is damaged, so it couldn't be saved.")
        dst.row_factory = sqlite3.Row
        return ([dict(r) for r in dst.execute("SELECT * FROM repos WHERE status='ready' ORDER BY name")],
                [dict(r) for r in dst.execute("SELECT a.id,a.name,a.type,a.port,r.name repo,l.config FROM apps a JOIN repos r ON r.id=a.repo_id LEFT JOIN releases l ON l.id=a.release_id")])
    finally:
        dst.close()
        src.close()


def _git(folder, *args):
    return subprocess.run([config.GIT, "--git-dir", str(folder), *args], capture_output=True, env=gitops.env())


def _copy_repo(name, to):
    """A copy that stays whole while others push. Its files are shared with the original, so it takes no space."""
    why = ""
    for _ in range(3):
        shutil.rmtree(to, ignore_errors=True)
        p = subprocess.run([config.GIT, "clone", "-q", "--mirror", "--local", "--", str(gitops.path(name)), str(to)], capture_output=True, env=gitops.env())
        if p.returncode == 0:
            _git(to, "remote", "remove", "origin")
            _git(to, "symbolic-ref", "HEAD", f"refs/heads/{gitops.head(name)}")
            p = _git(to, "fsck", "--connectivity-only", "--no-dangling", "--no-progress")
            if p.returncode == 0:
                return
        why = p.stderr.decode("utf-8", "replace").strip()[-300:]
        time.sleep(0.3)
    raise BackupError(why or "git couldn't copy it.")


def _size(folder):
    return sum(f.stat().st_size for f in Path(folder).rglob("*") if f.is_file() and not f.is_symlink())


def make(folder, key, salt, s):
    """Write one backup into the folder and read it all back. Returns (path, size, contents)."""
    folder, stage = Path(folder), config.WORK / f"backup-{secrets.token_hex(4)}"
    stage.mkdir()
    problems, final = [], folder / f"Nook {time.strftime('%Y-%m-%d %H-%M-%S')}.nookbackup"
    part = folder / f".{final.name}.part"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(".Nook *.nookbackup.part"):    # Nook was closed halfway through this one
            old.unlink()
        say("Saving Nook's settings, secrets and run history…")
        repos, apps = _snapshot(stage / "nook.db")
        (stage / "repos").mkdir()
        listed = []
        for r in repos:
            say(f"Copying {r['name']}…")
            to = stage / "repos" / f"{r['name']}.git"
            try:
                _copy_repo(r["name"], to)
            except (BackupError, gitops.GitError, OSError) as e:
                if gitops.path(r["name"]).exists():
                    problems.append(f"The repo {r['name']} couldn't be copied: {explain(e)}")
                shutil.rmtree(to, ignore_errors=True)
                continue
            count = lambda kind: len(_git(to, "for-each-ref", "--format=x", f"refs/{kind}").stdout.split())  # noqa: E731
            listed.append({"name": r["name"], "branches": count("heads"), "tags": count("tags"), "size": _size(to)})

        dbs, vols = [], []
        try:
            cs = databases.find()
        except DatabaseError as e:
            cs = {}
            if s["use"] or any(a["type"] == "docker" for a in apps):
                problems.append(f"No app databases were saved. {e}")
        else:
            for name in sorted(set(s["use"]) - set(cs) - set(s["skip"])):
                problems.append(f"The database {name} isn't on this Mac any more. Untick it if you don't need it.")
        for c in cs.values():
            if not chosen(c, s):
                continue
            if not c["running"]:
                problems.append(f"The database {c['name']} wasn't running, so its data isn't in this backup.")
                continue
            say(f"Saving the database {c['name']}…")
            try:
                d = databases.dump(c, stage / "databases" / c["name"])
                dbs.append({**d, "size": _size(stage / "databases" / c["name"])})
                if c["name"] not in s["use"]:    # from now on, say so if it is missing
                    choose(c["name"], True)
            except DatabaseError as e:
                problems.append(f"The database {c['name']}: {e}")
                shutil.rmtree(stage / "databases" / c["name"], ignore_errors=True)
        for a in apps:
            for vol, where in json.loads(a["config"])["volumes"] if a["type"] == "docker" and a["config"] and cs is not None else []:
                say(f"Saving the files of {a['name']}…")
                (stage / "volumes").mkdir(exist_ok=True)
                file = f"{a['id']}-{vol}.tar"
                try:
                    databases.save_volume(deploy.container(a["id"]), where, stage / "volumes" / file)
                    vols.append({"app": a["name"], "repo": a["repo"], "file": file, "volume": f"{a['id']}-{vol}", "where": where})
                except DatabaseError as e:
                    (stage / "volumes" / file).unlink(missing_ok=True)
                    problems.append(f"The files of the app {a['name']}: {e}")

        contents = {"format": 1, "made": time.time(), "mac": socket.gethostname().removesuffix(".local"), "repos": listed, "databases": dbs, "volumes": vols,
                    "apps": [{k: a[k] for k in ("id", "name", "type", "port", "repo")} for a in apps], "problems": problems}
        say("Encrypting…")
        w = archive.Writer(part, key, salt)
        try:
            w.data("contents.json", json.dumps(contents).encode())
            w.add(stage / "nook.db", "nook/nook.db")
            w.tree(stage / "repos", "nook/repos")
            for sub in ("logs", "apps", "trash"):
                w.tree(config.DATA / sub, f"nook/{sub}")
            for sub in ("databases", "volumes"):
                if (stage / sub).exists():
                    w.tree(stage / sub, sub)
        finally:
            w.close()
        size = part.stat().st_size
        say("Checking that it opens…")
        archive.read(part, key)
        os.replace(part, final)
        return final, size, contents
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass


def brief(contents):
    return {"repos": len(contents["repos"]), "databases": [d["name"] for d in contents["databases"]], "volumes": len(contents["volumes"]), "problems": contents["problems"]}


def run(automatic=False):
    s = settings()
    if not s["folder"] or not s["key"]:
        raise BackupError("Choose a folder and a password first.")
    if away(s["folder"]):
        raise BackupError(f"Connect the drive “{drive(s['folder']).name}” first.")

    def work():
        before = db.one("SELECT status,error FROM full_backups ORDER BY id DESC LIMIT 1")
        row = db.ex("INSERT INTO full_backups(at,status,detail) VALUES(?,'running','{}')", time.time())
        try:
            path, size, contents = make(s["folder"], base64.b64decode(s["key"]), bytes.fromhex(s["salt"]), s)
        except Exception as e:
            why = explain(e)
            db.update("full_backups", row, status="failed", error=why)
            if automatic and (not before or (before["status"], before["error"]) != ("failed", why)):
                monitor.tell("The backup didn't work", why)
            raise
        status = "partial" if contents["problems"] else "ok"
        db.update("full_backups", row, status=status, file=str(path), size=size, detail=json.dumps(brief(contents)))
        prune(s["keep"], str(path.parent))
        if automatic:
            if status == "partial":
                monitor.tell("The backup is missing something", contents["problems"][0])
            elif drive(path):
                monitor.tell("Backup finished", f"You can eject “{drive(path).name}” now.")
        return {"file": str(path), "size": size, **brief(contents)}
    return begin("backup", "Starting…", work)


def prune(keep, folder):
    """Remove the oldest backups this Nook made here, after a new one was checked. The newest complete one always stays."""
    rows = [r for r in db.q("SELECT id,file,status FROM full_backups WHERE status IN ('ok','partial') ORDER BY id DESC") if os.path.dirname(r["file"]) == folder and os.path.exists(r["file"])]
    whole = next((r["id"] for r in rows if r["status"] == "ok"), None)
    for r in rows[max(1, keep):]:
        if r["id"] == whole:
            continue
        try:
            os.unlink(r["file"])
        except OSError:
            continue
        db.ex("DELETE FROM full_backups WHERE id=?", r["id"])


# ---------- by itself ----------

def look(now=None):
    now, s = now or time.time(), settings()
    if not s["folder"] or not s["key"] or _job.get("busy"):
        return
    gone = away(s["folder"])
    back, _seen["away"] = _seen["away"] and not gone, gone
    good = db.one("SELECT max(at) at FROM full_backups WHERE status IN ('ok','partial')")["at"]
    tried = db.one("SELECT max(at) at FROM full_backups")["at"]
    if s["auto"] and not gone and (not good or now - good > s["every"] * 86400 - 3600) and (back or not tried or now - tried > RETRY):
        return run(automatic=True)
    if good and now - good > LATE and now - monitor.setting("full_told", 0) > 3 * 86400:
        monitor.set_setting("full_told", now)
        monitor.tell("Your last backup is old", f"It was made {round((now - good) / 86400)} days ago." + (f" Connect “{drive(s['folder']).name}” to make a new one." if gone else ""))


def _loop():
    while not _stop.is_set():
        _wake.wait(max(config.CHECK, 1))
        _wake.clear()
        if _stop.is_set():
            return
        try:
            look()
        except BackupError:
            pass
        except Exception as e:
            print(f"full backup: {e!r}", file=sys.stderr)


def start():
    _stop.clear()
    db.ex("UPDATE full_backups SET status='failed', error='Nook closed during this backup.' WHERE status='running'")
    if MARK.exists():
        after_restore(json.loads(MARK.read_text()))
    threading.Thread(target=_loop, daemon=True).start()


def shutdown():
    _stop.set()
    _wake.set()


# ---------- restoring ----------

def unlock(path, password):
    p = tidy(path)
    if not p.is_file():
        raise BackupError("There is no file at that address, or its drive isn't connected.")
    try:
        key = archive.unlock(p, password if isinstance(password, str) else "")
        contents = archive.contents(p, key)
    except OSError as e:
        raise BackupError(explain(e))
    if contents.get("format") != 1:
        raise BackupError("This backup was made by a newer Nook. Update Nook first.")
    for t in [t for t, v in _open.items() if v[3] < time.time()]:
        _open.pop(t, None)
    token = secrets.token_urlsafe(24)
    _open[token] = (p, key, contents, time.time() + 3600)
    here = {r["name"].lower() for r in db.q("SELECT name FROM repos")}
    return {"token": token, "file": p.name, "made": contents["made"], "mac": contents["mac"], "apps": contents["apps"], "problems": contents["problems"], "empty": not here,
            "repos": [{**r, "here": r["name"].lower() in here} for r in contents["repos"]],
            "databases": [{"name": d["name"], "size": d["size"], "databases": [x["name"] for x in d["databases"]]} for d in contents["databases"]],
            "volumes": [{"app": v["app"], "repo": v["repo"]} for v in contents["volumes"]]}


def opened(token):
    o = _open.get(token)
    if not o or o[3] < time.time():
        raise BackupError("Enter the backup's password again.")
    return o[:3]


def _take(path, key, want):
    """Unpack part of a backup into a new folder. The whole file is checked on the way."""
    into = config.WORK / f"restore-{secrets.token_hex(4)}"
    into.mkdir()
    _job.update(done=0, total=0)
    try:
        archive.read(path, key, into, want, _tick)
        return into
    except BaseException:
        shutil.rmtree(into, ignore_errors=True)
        raise


def restore_repo(token, name):
    path, key, contents = opened(token)
    if name not in [r["name"] for r in contents["repos"]] or not gitops.valid_name(name):
        raise BackupError("That repo isn't in this backup.")

    def work():
        say(f"Reading {name}…")
        into = _take(path, key, lambda n: n == "nook/nook.db" or n.startswith(f"nook/repos/{name}.git/"))
        try:
            old = sqlite3.connect(into / "nook/nook.db")
            old.row_factory = sqlite3.Row
            row = old.execute("SELECT * FROM repos WHERE name=?", (name,)).fetchone()
            kept = old.execute("SELECT name,value,updated FROM secrets WHERE repo_id=?", (row["id"],)).fetchall()
            old.close()
            new, n = name, 1
            while gitops.path(new).exists() or db.one("SELECT id FROM repos WHERE name=?", new):
                new = f"{name[:50]}-restored" + (f"-{n}" if n > 1 else "")
                n += 1
            os.rename(into / "nook/repos" / f"{name}.git", gitops.path(new))
            gitops.setup(new)
            now = time.time()
            rid = db.ex("INSERT INTO repos(name,description,status,created,updated) VALUES(?,?,'ready',?,?)", new, row["description"], row["created"], now)
            for k in kept:
                db.ex("INSERT INTO secrets VALUES(?,?,?,?)", rid, k["name"], k["value"], k["updated"])
            return {"repo": new, "secrets": len(kept)}
        finally:
            shutil.rmtree(into, ignore_errors=True)
    begin("restore", "Starting…", work)


def stamp():
    return time.strftime("%Y%m%d_%H%M%S")


def restore_database(token, name):
    path, key, contents = opened(token)
    saved = next((d for d in contents["databases"] if d["name"] == name), None)
    if not saved:
        raise BackupError("That database isn't in this backup.")

    def work():
        say(f"Reading {name}…")
        into = _take(path, key, lambda n: n.startswith(f"databases/{name}/"))
        try:
            say(f"Loading {name}…")
            c, was_off = databases.wake(saved)
            at = stamp()
            pairs = databases.prepare(c, saved, into / "databases" / name, at)
            kept = databases.switch(c, pairs, at)
            if was_off:
                databases.sleep(c)
            return {"database": name, "kept": kept}
        finally:
            shutil.rmtree(into, ignore_errors=True)
            _kept["at"] = 0
    begin("restore", "Starting…", work)


def restore_all(token, with_data):
    """Put all of Nook back, as it was. What is here now is moved aside, not deleted."""
    path, key, contents = opened(token)
    if runner._active:
        raise BackupError("A pipeline is running. Wait for it to finish, or cancel it, first.")
    if db.one("SELECT id FROM repos WHERE status='importing'"):
        raise BackupError("Wait for the import to finish first.")

    def work():
        say("Reading the whole backup and checking it…")
        into = _take(path, key, lambda n: n != "contents.json")
        problems, kept, at = [], [], stamp()
        try:
            aside = config.DATA / f"before-restore-{at}"
            aside.mkdir()
            if with_data:
                loaded = []
                for saved in contents["databases"]:    # load them all first, then switch them all
                    say(f"Loading {saved['name']}…")
                    try:
                        c, was_off = databases.wake(saved)
                        loaded.append((c, was_off, databases.prepare(c, saved, into / "databases" / saved["name"], at)))
                    except DatabaseError as e:
                        problems.append(str(e))
                for v in contents["volumes"]:
                    say(f"Putting back the files of {v['app']}…")
                    try:
                        _put_volume(v, into, aside)
                    except DatabaseError as e:
                        problems.append(f"The files of the app {v['app']}: {e}")
                for c, was_off, pairs in loaded:
                    try:
                        kept += [f"{c['name']}: {n}" for n in databases.switch(c, pairs, at)]
                        if was_off:
                            databases.sleep(c)
                    except DatabaseError as e:
                        problems.append(str(e))
            for r in contents["repos"]:    # the hook has this Mac's paths in it
                _hook(into / "nook/repos" / f"{r['name']}.git")
            say("Restarting Nook…")
            s = settings()
            (into / "nook/plan.json").write_text(json.dumps({
                "from": str(path), "made": contents["made"], "at": time.time(), "aside": str(aside), "problems": problems, "kept": kept,
                "data": with_data, "fresh": True, "full": s if s["key"] else None}))
            shutil.rmtree(READY, ignore_errors=True)
            os.rename(into / "nook", READY)
        finally:
            shutil.rmtree(into, ignore_errors=True)
        restart()
        _stop.wait(30)    # stay "busy" until Nook closes
    begin("restore", "Starting…", work)


def _hook(repo):
    (repo / "hooks").mkdir(exist_ok=True)
    f = repo / "hooks/post-receive"
    f.write_text(gitops.hook())
    f.chmod(0o755)


def _put_volume(v, into, aside):
    volume, app_id = f"{config.PREFIX}-{v['volume']}", int(v["volume"].split("-")[0])
    subprocess.run([config.DOCKER, "stop", "-t", "10", deploy.container(app_id)], capture_output=True)
    if databases.volume_exists(volume):
        (aside / "volumes").mkdir(exist_ok=True)
        databases.save_any(volume, v["where"], aside / "volumes" / v["file"])
        subprocess.run([config.DOCKER, "rm", "-f", deploy.container(app_id)], capture_output=True)
        databases.drop_volume(volume)
    databases.load_volume(volume, v["where"], into / "volumes" / v["file"])


def apply():
    """Called before Nook opens its database. Each step can be done again, in case the Mac stops halfway."""
    plan = READY / "plan.json"
    if not plan.exists():
        shutil.rmtree(READY, ignore_errors=True)
        return
    p = json.loads(plan.read_text())
    aside = Path(p["aside"])
    aside.mkdir(exist_ok=True)
    for name in PARTS:
        new, here = READY / name, config.DATA / name
        if not new.exists():
            continue
        if name == "nook.db":    # these two belong to the one that is leaving
            for extra in ("nook.db-wal", "nook.db-shm"):
                if (config.DATA / extra).exists():
                    os.replace(config.DATA / extra, aside / extra)
        if here.exists():
            os.replace(here, aside / name)
        os.replace(new, here)
    # Pushes that were waiting are for the repos that were here.
    if config.SPOOL.exists() and any(config.SPOOL.iterdir()):
        os.replace(config.SPOOL, aside / "spool")
    MARK.write_text(json.dumps(p))
    MARK.chmod(0o600)
    shutil.rmtree(READY, ignore_errors=True)


def after_restore(p):
    """The first start with the restored data."""
    if not p.pop("fresh", False):
        return
    full = p.pop("full", None)
    if full:    # keep today's folder and password
        monitor.set_setting("full", full)
    MARK.write_text(json.dumps(p))
    deploy.realign()


def dismiss():
    MARK.unlink(missing_ok=True)


# ---------- without the web page ----------

def extract(path, into):
    """./nook extract <backup> <folder>: write out everything in a backup, unencrypted."""
    import getpass
    path, into = Path(path), Path(into)
    if into.exists() and any(into.iterdir()):
        sys.exit(f"{into} isn't empty.")
    try:
        key = archive.unlock(path, getpass.getpass("The backup's password: "))
        into.mkdir(parents=True, exist_ok=True)
        into.chmod(0o700)
        print(f"{archive.read(path, key, into)} files are in {into}, and all of them match. They aren't encrypted there.")
    except (ArchiveError, OSError) as e:
        sys.exit(str(e))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("Use ./nook extract <backup file> <new folder>")
    extract(*sys.argv[2:])
