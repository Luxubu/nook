"""Nook on your phone: the same pages, only for reading.

Tailscale carries the phone's requests to a port of their own (config.PHONE), and everything that
arrives there is treated as coming from a phone. So nothing in a request, such as its Host header,
can turn it into one from this Mac. What isn't listed in READ is refused, also when it's new.
"""
import hashlib
import hmac
import json
import re
import secrets
import subprocess
import threading
import time
from http.cookies import CookieError, SimpleCookie

from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse

from . import config, db

# Left out on purpose: secrets, backups, public links, folders, git itself, and what apps print,
# because Nook can't tell what is private in that.
READ = re.compile(r"/api/(overview|attention|status|watch|apps|runs|runs/\d+|steps/\d+/log(\.txt)?"
                  r"|repos/[^/]+(/(tree|file|raw|commits|commit/[^/]+|branches|review|changes|pipelines))?)")
COOKIE = "nook-phone"
MINUTES, TRIES = 10, 5      # how long a code works, and how many wrong ones end it
_lock = threading.Lock()
_code = {"code": None, "until": 0, "wrong": 0}


# ---------- letting a phone in ----------

def new_code():
    with _lock:
        _code.update(code=f"{secrets.randbelow(10 ** 8):08d}", until=time.time() + MINUTES * 60, wrong=0)
        return {"code": _code["code"], "until": _code["until"]}


def _hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def pair(said, agent):
    """The key for a phone that knows the code, or None. A code works once."""
    said = re.sub(r"\s", "", said) if isinstance(said, str) else ""
    with _lock:
        if not _code["code"] or time.time() > _code["until"]:
            return None
        if not hmac.compare_digest(said.encode(), _code["code"].encode()):
            _code["wrong"] += 1
            if _code["wrong"] >= TRIES:
                _code["code"] = None
            return None
        _code["code"] = None
    key, now = secrets.token_urlsafe(32), time.time()
    name = next((n for n in ("iPhone", "iPad", "Android") if n in agent), "Browser")
    if "NookApp" in agent:      # the app in ios/, which is let in apart from Safari on the same phone
        name += " app"
    db.ex("INSERT INTO phones(name,key,created,seen) VALUES(?,?,?,?)", name, _hash(key), now, now)
    return key


def known(cookies):
    try:
        got = SimpleCookie(cookies).get(COOKIE)
    except CookieError:
        return False
    row = db.one("SELECT id,seen FROM phones WHERE key=?", _hash(got.value)) if got else None
    if row and time.time() - row["seen"] > 60:
        db.ex("UPDATE phones SET seen=? WHERE id=?", time.time(), row["id"])
    return bool(row)


def forget(id_):
    db.ex("DELETE FROM phones WHERE id=?", id_)


# ---------- the address Tailscale gives it ----------

def _tailscale(*args):
    try:
        p = subprocess.run([config.TAILSCALE, *args, "--json"], capture_output=True, timeout=5)
        return json.loads(p.stdout) if p.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def info():
    """What the Phone page shows. Nook only looks at Tailscale's settings, and never changes them."""
    out = {"port": config.PHONE, "tailscale": False, "address": None, "public": False,
           "phones": db.q("SELECT id,name,created,seen FROM phones ORDER BY id")}
    status = _tailscale("status") if config.TAILSCALE else None
    if not status or status.get("BackendState") != "Running":
        return out
    out["tailscale"] = True
    serve = _tailscale("serve", "status") or {}
    for host, site in (serve.get("Web") or {}).items():
        to = ((site.get("Handlers") or {}).get("/") or {}).get("Proxy", "")
        if re.fullmatch(rf"http://(127\.0\.0\.1|localhost):{config.PHONE}/?", to):
            out.update(address="https://" + host.removesuffix(":443"), public=bool((serve.get("AllowFunnel") or {}).get(host)))
    return out


# ---------- what a phone can ask for ----------

def _page(paired):
    html = (config.STATIC / "index.html").read_text("utf-8")
    return html.replace("<html ", f'<html data-phone="{"yes" if paired else "new"}" ', 1)


async def _body(receive, most=1000):
    data = b""
    while True:
        msg = await receive()
        data += msg.get("body", b"")
        if msg["type"] != "http.request" or len(data) > most:
            return None
        if not msg.get("more_body"):
            return data


async def _pair(h, receive):
    if h.get("x-nook") != "1":      # other websites can't send this
        return JSONResponse({"error": "This request is missing the X-Nook header."}, 403)
    try:
        said = json.loads(await _body(receive) or b"")["code"]
    except (ValueError, KeyError, TypeError):
        said = None
    key = await run_in_threadpool(pair, said, h.get("user-agent", ""))
    if not key:
        return JSONResponse({"error": "That code didn't work. Check it, or make a new one on your Mac."}, 400)
    out = JSONResponse({"ok": True})
    out.set_cookie(COOKIE, key, max_age=400 * 86400, path="/", secure=True, httponly=True, samesite="lax")
    return out


async def answer(app, scope, receive, send):
    """Everything that arrives on the phone's port."""
    h = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
    path, host = scope["path"], h.get("host", "").rsplit(":", 1)[0]
    if "tailscale-funnel-request" in h or not (host.endswith(".ts.net") or host in ("localhost", "127.0.0.1")):
        out = PlainTextResponse("Nook can only be opened from your own devices.\n", 403)
    elif scope["method"] == "POST" and path == "/api/phone/pair":
        out = await _pair(h, receive)
    elif scope["method"] not in ("GET", "HEAD"):
        out = JSONResponse({"error": "On your phone, Nook is only for reading."}, 403)
    elif path.startswith("/static/"):       # the same files for everyone, with nothing of yours in them
        out = app
    else:
        paired = await run_in_threadpool(known, h.get("cookie", ""))
        if not path.startswith("/api/"):
            out = HTMLResponse(_page(paired), headers={"Cache-Control": "no-store"})
        elif not paired:
            out = JSONResponse({"error": "This phone isn't connected to Nook."}, 401)
        else:
            out = app if READ.fullmatch(path) else JSONResponse({"error": "You can only see this on your Mac."}, 403)
    await out(scope, receive, send)
