"""Watches every app: the ones Nook deployed, other Docker apps and background programs on this Mac, and web addresses.

It only looks. It never starts, stops or changes anything it watches.
"""
import http.client
import json
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from . import config, db, deploy

SITE_EVERY = max(config.CHECK, 60 if config.CHECK >= 15 else 0)   # seconds between checks of one web address
MIN_UP = 120 if config.CHECK >= 15 else 0      # a container that lived shorter than this was a one-off, not an app
DISK = (20, 10)                                # GB free at which to warn
# Asking these for a web page would only fill their logs with errors.
NOT_WEB = {5432, 3306, 33060, 6379, 27017, 1433, 1521, 9042, 11211, 5672, 9092, 2181, 4222, 25, 22, 53, 389}
DATABASE = re.compile(r"postgres|alloydb|mysql|mariadb|redis|valkey|mongo|memcached|rabbitmq|kafka|cassandra", re.I)

_stop, _wake, _lock = threading.Event(), threading.Event(), threading.Lock()
_now = {}          # key -> what the last look found
_bad = {}          # key -> bad looks in a row
_steady = {}       # key -> (its running containers, since when)
_sites = {}        # site id -> (time, result)
_restarts = {}     # container id -> restart count at the last look
_mute = set()      # (container id, port) that doesn't speak HTTP
_state = {"docker": None, "docker_bad": 0, "docker_told": False, "docker_seen": False, "quiet": 0, "began": 0, "looked": 0, "awake": 0, "checked": None, "disk": None}
_stats = {"at": 0, "busy": False, "data": {}}


from . import control, programs  # noqa: E402  (they use each other)


# ---------- settings and notifications ----------

def setting(name, default):
    row = db.one("SELECT value FROM settings WHERE name=?", name)
    return json.loads(row["value"]) if row else default


def set_setting(name, value):
    db.ex("INSERT INTO settings VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", name, json.dumps(value))


def notify(title, text):
    """A normal macOS notification. True if macOS took it."""
    if config.NOTIFY:
        if config.NOTIFY != "off":
            with open(config.NOTIFY, "a") as f:
                f.write(f"{title}|{text}\n")
        return True
    try:
        return subprocess.run(["/usr/bin/osascript", "-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                               "-e", "end run", title, text], capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def tell(title, text):
    if setting("alerts", True):
        notify(title, text)


# ---------- looking ----------

def _docker(*args, timeout=20):
    """(worked, stdout): without stderr, so warnings never mix with the answer."""
    try:
        p = subprocess.run([config.DOCKER, *args], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode == 0, p.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return False, ""


# Only these fields: the full answer also has each container's passwords.
FIELDS = "\t".join("{{json %s}}" % f for f in (".Id", ".Name", ".State", ".HostConfig.RestartPolicy.Name", ".RestartCount",
                                               ".NetworkSettings.Ports", ".Config.Labels", ".Config.Image"))


def containers():
    """Every container that isn't Nook's own, or None if Docker isn't answering."""
    ok, ids = _docker("ps", "-aq", "--no-trunc")
    if not ok:
        return None
    out = []
    if ids.split():
        for line in _docker("inspect", "-f", FIELDS, *ids.split())[1].splitlines():
            try:
                id_, name, state, policy, restarts, ports, labels, image = map(json.loads, line.split("\t"))
            except ValueError:
                continue
            labels = labels or {}
            if "nook.app" in labels or "nook.job" in labels or labels.get("nook.test") != (config.TEST if "nook.test" in labels else None) or labels.get("com.docker.compose.oneoff") == "True":
                continue
            published = sorted({(int(b["HostPort"]), int(inner.split("/")[0])) for inner, binds in (ports or {}).items() if inner.endswith("/tcp")
                                for b in binds or [] if b.get("HostPort", "").isdigit() and b["HostPort"] != "0"})
            out.append({"id": id_, "name": name.lstrip("/"), "state": state, "policy": policy, "restarts": restarts, "image": image,
                        "ports": published, "project": labels.get("com.docker.compose.project"), "service": labels.get("com.docker.compose.service"),
                        "needs": [tuple(d.split(":")[:2]) for d in labels.get("com.docker.compose.depends_on", "").split(",") if ":" in d]})
    return out


def judge(c):
    """(state, note) of one container."""
    s, status = c["state"], c["state"]["Status"]
    before, _restarts[c["id"]] = _restarts.get(c["id"]), c["restarts"]
    if status in ("exited", "dead", "created"):
        code = s.get("ExitCode", 0)
        if s.get("OOMKilled"):
            return "down", "It ran out of memory."
        # Docker starts these again after a crash, so one that is off was stopped by someone.
        # 137 and 143 are what "docker stop" leaves; 255 is Docker itself closing.
        if status == "created" or c["policy"] in ("always", "unless-stopped") or code in (0, 137, 143, 255):
            return "stopped", None
        return "down", f"It stopped with error code {code}."
    if status == "paused":
        return "stopped", "Paused."
    if status in ("restarting", "removing"):
        return "down", "It keeps stopping, and Docker keeps restarting it."
    if before is not None and c["restarts"] > before:
        return "down", "It stopped by itself and Docker restarted it."
    health = (s.get("Health") or {}).get("Status")
    if health == "unhealthy":
        return "down", "Its own health check is failing."
    return ("updating", "Starting…") if health == "starting" else ("up", None)


def moment(text):
    """Docker's time stamp as seconds, or None for its "never"."""
    try:
        t = datetime.fromisoformat(text[:19] + "+00:00").timestamp()
        return t if t > 0 else None
    except (TypeError, ValueError):
        return None


def ask(port, path="/", timeout=6):
    """(answered as a web server, status or None, reason)"""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request("GET", path, headers={"Host": f"localhost:{port}", "User-Agent": "Nook"})
        return True, c.getresponse().status, None
    except http.client.RemoteDisconnected:
        return False, None, "It closed the connection without answering."
    except http.client.HTTPException:
        return False, None, "It doesn't speak HTTP."
    except TimeoutError:
        return True, None, "It took too long to answer."
    except OSError:
        return True, None, "It isn't answering."
    finally:
        c.close()


def web_ports(c):
    if DATABASE.search(c["image"]):
        return []
    return [(h, i) for h, i in c["ports"] if i not in NOT_WEB and h != config.PORT and (c["id"], h) not in _mute]


def look_docker(group, off=False):
    """One card: a compose project, or a container on its own. off: stopped with Nook's button."""
    parts, state, note, ports = [], None, None, []
    alone = len(group) == 1
    for c in group:
        st, why = judge(c)
        if off and st == "down" and c["state"]["Status"] == "exited":
            st, why = "stopped", None
        for host, _ in web_ports(c) if st == "up" else []:
            web, status, reason = ask(host)
            if not web:
                _mute.add((c["id"], host))
                continue
            ports.append(host)
            if status is None or status >= 500:
                st, why = "down", reason or f"It answers with an error ({status})."
        label = c["service"] or c["name"]
        parts.append({"name": label, "container": c["name"], "state": st, "note": why})
        if st == "down" and state != "down":
            state, note = "down", why if alone else f"{label}: {why}"
    if state is None:
        have = {p["state"] for p in parts}
        state = "updating" if "updating" in have else "up" if "up" in have else "stopped"
        note = parts[0]["note"] if alone else None
    began = [t for c in group if c["state"].get("Running") and (t := moment(c["state"].get("StartedAt")))]
    ended = [t for c in group if not c["state"].get("Running") and (t := moment(c["state"].get("FinishedAt")))]
    at = min(began, default=None) if state == "up" else max(ended, default=None) if state == "stopped" else None
    return {"state": state, "note": note, "parts": parts, "ports": ports, "at": at}


def look_app(a, docker_ok):
    if a["type"] == "docker" and not docker_ok:
        return "unknown", "Docker isn't running."
    if a["status"] in ("deploying", "new"):
        return "updating", None
    if a["status"] == "stopped":
        return "stopped", None
    if a["status"] != "running":
        return "down", a["note"]
    path = json.loads(a["config"]).get("health") or "/" if a["config"] else "/"
    _, status, reason = ask(a["port"], path)
    if status is None or status >= 400:
        return "down", reason or f"Its health check answers with an error ({status})."
    return "up", None


def online():
    """False if this Mac has no network at all. Sends nothing."""
    try:
        return subprocess.run(["/sbin/route", "-n", "get", "default"], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return True


def look_site(url):
    began = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Nook"}), timeout=15) as r:
            status = r.status
    except urllib.error.HTTPError as e:
        status = e.code
        e.close()
    except Exception as e:
        why = getattr(e, "reason", e)
        if isinstance(why, ssl.SSLCertVerificationError):
            return "down", f"Its security certificate isn't valid: {why.verify_message}.", None
        if not online() and urlsplit(url).hostname not in ("localhost", "127.0.0.1"):
            return "unknown", "This Mac is offline.", None
        return "down", "It took too long to answer." if isinstance(why, TimeoutError) else "It can't be reached.", None
    ms = round((time.time() - began) * 1000)
    if status < 400 or status in (401, 403):   # asking for a sign-in is an answer too
        return "up", None, ms
    return "down", f"It answers with an error ({status}).", ms


def look():
    """Look at everything once."""
    now = time.time()
    if now - _state["looked"] > max(60, 6 * config.CHECK):   # Nook has just started, or the Mac was asleep
        _state["awake"] = now
    _state["looked"] = now
    found = containers()
    docker_ok = found is not None
    _docker_state(docker_ok, now)
    jobs = {}
    with ThreadPoolExecutor(8) as pool:
        for a in db.q("SELECT a.*,r.name repo,l.config FROM apps a JOIN repos r ON r.id=a.repo_id LEFT JOIN releases l ON l.id=a.release_id"):
            jobs[f"app:{a['id']}"] = ({"kind": "nook", "name": a["name"], "repo": a["repo"], "app": a["id"], "type": a["type"], "ports": [a["port"]],
                                       "at": a["updated"] if a["status"] == "running" else None},
                                      pool.submit(lambda a=a: dict(zip(("state", "note"), look_app(a, docker_ok)))))
        groups, offs = {}, {w["key"] for w in db.q("SELECT key FROM watch WHERE off=1")}
        for c in found or []:
            groups.setdefault(f"compose:{c['project']}" if c["project"] else f"container:{c['name']}", []).append(c)
        for key, g in groups.items():
            g.sort(key=lambda c: c["service"] or c["name"])
            jobs[key] = ({"kind": "docker", "name": key.split(":", 1)[1]}, pool.submit(look_docker, g, key in offs))
        for key, r, _, name, p in programs.listed(("background",)):
            jobs[key] = ({"kind": "background", "name": name, "repo": r["name"], "about": p["about"], "folder": p["folder"]},
                         pool.submit(programs.look, p, _state["awake"]))
        for s in db.q("SELECT * FROM sites"):
            key, old = f"site:{s['id']}", _sites.get(s["id"])
            base = {"kind": "site", "name": s["name"], "url": s["url"], "ports": []}
            # Look again sooner after a bad answer, to be sure before saying so.
            if old and old[1] == s["url"] and now - old[0] < (SITE_EVERY if old[2][0] == "up" else SITE_EVERY / 2) - 1:
                jobs[key] = (base, None)
            else:
                jobs[key] = (base, pool.submit(lambda s=s: _site(s)))
    fresh, news = {}, []
    for key, (base, job) in jobs.items():
        if job is None:
            fresh[key] = {**_now.get(key, {}), **base}
            continue
        try:
            fresh[key] = {**base, **job.result()}
        except Exception as e:
            print(f"looking at {key}: {e!r}", file=sys.stderr)
            continue
        if control.busy(key):   # it is being started or stopped: not news
            continue
        if base["kind"] == "docker":
            _remember(key, fresh[key], now)
        news += _record(key, fresh[key], now)
    if not docker_ok:   # keep showing what we knew
        for key, v in _now.items():
            if v["kind"] == "docker":
                fresh[key] = {**v, "state": "unknown", "note": "Docker isn't running.", "ports": []}
                _record(key, fresh[key], now)
    else:
        live = {c["id"] for c in found}
        for id_ in set(_restarts) - live:
            _restarts.pop(id_, None)
        _mute.intersection_update({m for m in _mute if m[0] in live})
        for w in db.q("SELECT key FROM watch WHERE state<>'gone' AND (key LIKE 'compose:%' OR key LIKE 'container:%')"):
            if w["key"] not in fresh:
                db.ex("UPDATE watch SET state='gone', last=NULL, alerted=0, note=NULL, since=? WHERE key=?", now, w["key"])
    for w in db.q("SELECT key FROM watch WHERE key LIKE 'app:%' OR key LIKE 'site:%' OR key LIKE 'background:%'"):
        if w["key"] not in fresh and w["key"] not in jobs:
            db.ex("DELETE FROM watch WHERE key=?", w["key"])
    with _lock:
        _now.clear()
        _now.update(fresh)
        _state["checked"] = now
    _announce(news)
    _disk()


def _remember(key, v, now):
    """Which containers belong to the running app, so that Start leaves the others off. Only once it
    has been the same for a minute: while an app is stopping, its containers go one by one."""
    on = sorted(p["container"] for p in v["parts"] if p["state"] in ("up", "updating"))
    if v["state"] != "up" or _steady.get(key, (None,))[0] != on:
        _steady[key] = (on, now)
    elif now - _steady[key][1] >= (60 if config.CHECK >= 15 else config.CHECK):
        db.ex("UPDATE watch SET parts=?, off=0 WHERE key=? AND (parts IS NOT ? OR off=1)", json.dumps(on), key, json.dumps(on))


def known(key):
    with _lock:
        v = _now.get(key)
        return {**v, "key": key} if v else None


def settled(key):
    """An action has ended: forget half-seen states and look again."""
    _bad.pop(key, None)
    _steady.pop(key, None)
    _wake.set()


def _site(s):
    state, note, ms = look_site(s["url"])
    _sites[s["id"]] = (time.time(), s["url"], (state, note, ms))
    return {"state": state, "note": note, "ms": ms}


# ---------- what changed ----------

def _record(key, v, now):
    """Remember the state. Returns [(name, 'down' or 'up', note)] for what is worth a notification."""
    w = db.one("SELECT * FROM watch WHERE key=?", key)
    state = v["state"]
    # Off altogether, not just part of it: if it was that way before, it is meant to be.
    off = v["absent"] if v["kind"] == "background" else v["kind"] == "docker" and not any(p["state"] == "up" for p in v["parts"])
    if not w or w["state"] == "gone":
        # New here. One that is off already is old news.
        if state == "down" and off:
            state = v["state"] = "stopped"
        db.ex("INSERT INTO watch(key,state,note,since,last,last_since) VALUES(?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
              "state=excluded.state,note=excluded.note,since=excluded.since,last=excluded.last,last_since=excluded.last_since,alerted=0",
              key, state, v["note"], now, state, now)
        _bad.pop(key, None)
        return []
    if state == "down" and w["state"] == "stopped" and off:
        state = v["state"] = "stopped"
    if state == "down" and w["state"] != "down":
        _bad[key] = _bad.get(key, 0) + 1
        if _bad[key] < 2 or now < _state["quiet"]:   # one bad look can be a hiccup
            v["state"], v["note"] = w["state"], w["note"]
            return []
    elif state != "down":
        _bad.pop(key, None)
    if state == w["state"]:
        if v["note"] != w["note"]:
            db.ex("UPDATE watch SET note=? WHERE key=?", v["note"], key)
        return []
    db.ex("UPDATE watch SET state=?, note=?, since=? WHERE key=?", state, v["note"], now, key)
    if state in ("updating", "unknown") or state == w["last"]:   # back to what it was: nothing happened
        return []
    name, news = w["title"] or v["name"], []
    if w["last"] is not None:
        db.ex("INSERT INTO events(at,key,name,state,note) VALUES(?,?,?,?,?)", now, key, name, state, v["note"])
        db.ex("DELETE FROM events WHERE id <= (SELECT MAX(id) FROM events) - 300")
    alerted = 0
    if state == "down" and w["last"] == "up" and w["alert"] and not w["hidden"]:
        if v["kind"] != "docker" or now - (w["last_since"] or 0) >= MIN_UP:
            alerted, news = 1, [(name, "down", v["note"])]
    elif state == "up" and w["alerted"]:
        news = [(name, "up", None)]
    db.ex("UPDATE watch SET last=?, last_since=?, alerted=? WHERE key=?", state, now, alerted, key)
    return news


def _announce(news):
    down, up = [n for n in news if n[1] == "down"], [n for n in news if n[1] == "up"]
    if len(down) == 1:
        tell(f"{down[0][0]} is down", down[0][2] or "It stopped working.")
    elif down:
        tell(f"{len(down)} apps are down", ", ".join(n[0] for n in down))
    if len(up) == 1:
        tell(f"{up[0][0]} is back", "It's working again.")
    elif up:
        tell(f"{len(up)} apps are back", ", ".join(n[0] for n in up))


def _docker_state(ok, now):
    s = _state
    if ok:
        if not s["docker"]:
            s["quiet"] = now + 4 * config.CHECK   # its containers need a moment to start
        if s["docker_told"]:
            tell("Docker is running again", "Your Docker apps are starting.")
        s.update(docker=True, docker_bad=0, docker_told=False, docker_seen=True)
        return
    s["docker_bad"] += 1
    if s["docker_bad"] >= 2:
        s["docker"] = False
        # After a login Docker can take minutes to open. That's not news.
        busy = db.one("SELECT key FROM watch WHERE last='up' AND alert=1 AND hidden=0 AND (key LIKE 'co%' OR key IN (SELECT 'app:'||id FROM apps WHERE type='docker'))")
        if not s["docker_told"] and busy and (s["docker_seen"] or now - s["began"] > 300):
            s["docker_told"] = True
            tell("Docker isn't running", "Your Docker apps are off until you open Docker Desktop.")


def _disk():
    use = shutil.disk_usage(config.DATA)
    free, pct = use.free / 1e9, round(100 * (1 - use.free / use.total))
    told = setting("disk_told", 0)      # the level we last warned about
    level = next((x for x in reversed(DISK) if free < x), 0)
    if level and (not told or level < told):
        tell("Your disk is almost full", f"{free:.0f} GB is free. Apps and databases can fail when it runs out.")
        set_setting("disk_told", level)
    elif told and free > told + 5:
        set_setting("disk_told", level)
    _state["disk"] = {"free_gb": round(free), "used_pct": pct, "low": pct >= 90 or bool(level)}


# ---------- for the page ----------

def _size(text):
    m = re.match(r"([\d.]+)\s*([KMGT]?i?B)", text)
    return float(m[1]) * {"B": 1, "KiB": 2**10, "MiB": 2**20, "GiB": 2**30, "TiB": 2**40, "kB": 1e3, "KB": 1e3, "MB": 1e6, "GB": 1e9}.get(m[2], 0) if m else 0


def _measure():
    data = {}
    for line in _docker("stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}")[1].splitlines():
        try:
            name, cpu, mem = line.split("\t")
            data[name] = (float(cpu.rstrip("%")), _size(mem))
        except ValueError:
            pass
    pids = {a["pid"]: a["id"] for a in db.q("SELECT id,pid FROM apps WHERE pid IS NOT NULL")}
    if pids:
        for line in subprocess.run(["/bin/ps", "-axo", "pgid=,%cpu=,rss="], capture_output=True).stdout.decode().splitlines():
            g, cpu, rss = line.split()
            if int(g) in pids:
                k = deploy.container(pids[int(g)])
                c, m = data.get(k, (0, 0))
                data[k] = (c + float(cpu), m + int(rss) * 1024)
    _stats.update(at=time.time(), data=data, busy=False)


def stats():
    """Measured only while someone has the page open. Never waits."""
    with _lock:
        due = not _stats["busy"] and time.time() - _stats["at"] > 12
        _stats["busy"] = _stats["busy"] or due
    if due:
        def go():
            try:
                _measure()
            except Exception as e:
                _stats.update(busy=False, at=time.time())
                print(f"measuring: {e!r}", file=sys.stderr)
        threading.Thread(target=go, daemon=True).start()
    return _stats["data"]


def overview():
    use, rows = stats(), {w["key"]: w for w in db.q("SELECT * FROM watch")}
    with _lock:
        now = {k: dict(v) for k, v in _now.items()}
    items = []
    for key, v in now.items():
        w = rows.get(key)
        if not w or w["state"] == "gone":
            continue
        names = [deploy.container(v["app"])] if v["kind"] == "nook" else [p["container"] for p in v.get("parts", [])]
        got = [use[n] for n in names if n in use]
        items.append({**v, "key": key, "name": w["title"] or v["name"], "original": v["name"], "state": w["state"], "note": w["note"], "since": v.get("at") or w["since"],
                      **control.describe({**v, "key": key}), "alert": bool(w["alert"]), "hidden": bool(w["hidden"]), "link": w["link"],
                      "mem": max(1, round(sum(m for _, m in got) / 1e7)) * 10_000_000 if got else None, "cpu": round(sum(c for c, _ in got)) if got else None})
    items.sort(key=lambda i: ({"nook": 0, "docker": 1, "background": 2, "site": 3}[i["kind"]], i["name"].lower()))
    return {"items": items, "programs": programs.overview(), "docker": _state["docker"], "disk": _state["disk"], "alerts": setting("alerts", True), "ready": _state["checked"] is not None,
            "events": db.q("SELECT id,at,name,state,note FROM events ORDER BY id DESC LIMIT 12")}


def down_now():
    """[(name, what is wrong)] of what is down, for the home page."""
    with _lock:
        names = {k: v["name"] for k, v in _now.items()}
    return [(w["title"] or names.get(w["key"], "An app"), w["note"]) for w in db.q("SELECT key,title,note FROM watch WHERE state='down' AND hidden=0 ORDER BY since")]


def down():
    return db.one("SELECT COUNT(*) n FROM watch WHERE state='down' AND hidden=0")["n"]


def log(key, container):
    with _lock:
        known = {p["container"] for p in _now.get(key, {}).get("parts", [])}
    if container not in known:
        return None
    return deploy.docker("logs", "--tail", "400", container)[1]


def check_soon():
    _wake.set()


def _loop():
    while not _stop.is_set():
        _wake.clear()
        try:
            look()
        except Exception as e:
            print(f"monitor: {e!r}", file=sys.stderr)
        _wake.wait(config.CHECK)


def start():
    _stop.clear()
    _state["began"] = time.time()
    threading.Thread(target=_loop, daemon=True).start()


def shutdown():
    _stop.set()
    _wake.set()
