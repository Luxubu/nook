"""Runs cloudflared, which carries visitors from Cloudflare to the shared apps on this Mac.

Which apps can be reached is decided here, by a file that Nook writes, and not at Cloudflare. So turning a link off
works at once, even without internet. cloudflared also checks every visitor's pass itself: without one that
Cloudflare's email check gave out for that very app, it answers "forbidden"."""
import base64
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import yaml

from . import config, db, deploy, keychain, monitor
from .proc import kill_group

SECRET = "Cloudflare tunnel"      # its name in the Keychain
FILE = config.DATA / "tunnel.yml"
LOG = config.DATA / "tunnel.log"

_lock = threading.RLock()
_stop = threading.Event()
_now = {"p": None, "text": None, "port": None, "error": None, "tries": 0, "after": 0}


class TunnelError(Exception):
    pass


def program():
    return shutil.which(config.CLOUDFLARED or "cloudflared")


# ---------- what can be reached ----------

def shared():
    """[(address, port, team, the email check's own mark)]. Only running apps whose time isn't over, and never Nook itself: it has no password."""
    return [(r["host"], r["port"], r["team"], r["aud"]) for r in db.q(
        "SELECT l.host,l.team,l.aud,a.port FROM links l JOIN apps a ON a.id=l.app_id WHERE l.state IN ('starting','on') AND l.aud IS NOT NULL "
        "AND l.team IS NOT NULL AND a.desired='running' AND a.release_id IS NOT NULL AND a.port<>? AND (l.until IS NULL OR l.until>?) ORDER BY l.host", config.PORT, time.time())]


def _wanted():
    tunnel, apps = monitor.setting("tunnel", None), shared()
    if not tunnel or not apps:
        return None
    rules = [{"hostname": host, "service": f"http://127.0.0.1:{port}",
              "originRequest": {"access": {"required": True, "teamName": team.removesuffix(".cloudflareaccess.com"), "audTag": [aud]}}} for host, port, team, aud in apps]
    return yaml.safe_dump({"tunnel": tunnel["id"], "ingress": rules + [{"service": "http_status:404"}]}, sort_keys=False)


# ---------- running it ----------

def _start(text):
    exe, secret, tunnel = program(), keychain.read(SECRET), monitor.setting("tunnel", None)
    if not exe:
        raise TunnelError("cloudflared isn't installed on this Mac.")
    if not secret:
        raise TunnelError("The key to Nook's tunnel isn't in this Mac's Keychain. Turn the link off, then share the app again.")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with open(os.open(FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(text)
    # through the environment, where other people on this Mac can't see it, and not in a file
    env = {k: v for k, v in deploy.mac_env().items() if not k.startswith("TUNNEL_")}
    env["TUNNEL_CRED_CONTENTS"] = json.dumps({"AccountTag": tunnel["account"], "TunnelID": tunnel["id"], "TunnelSecret": base64.b64encode(bytes.fromhex(secret)).decode()})
    with open(LOG, "wb") as f:
        p = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--loglevel", "warn", "--grace-period", "1s", "--metrics", f"127.0.0.1:{port}", "--config", str(FILE), "run"],
                             env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)
    _now.update(p=p, text=text, port=port, error=None)
    monitor.set_setting("tunnel_pid", [p.pid, deploy._pid_start(p.pid)])


def _halt():
    if _now["p"]:
        kill_group(_now["p"], 3)
        db.ex("DELETE FROM settings WHERE name='tunnel_pid'")
    _now.update(p=None, text=None, port=None)


def sync(soon=True):
    """Make what is running match what is shared. Anything that shouldn't be reached is cut off before this returns."""
    with _lock:
        want = None if _stop.is_set() else _wanted()
        dead = _now["p"] and _now["p"].poll() is not None
        if want == _now["text"] and not dead:
            if want is None:
                _now.update(error=None, tries=0, after=0)
            return
        _halt()
        if want is None:
            return
        if soon:
            _now.update(tries=0, after=0)
        if time.time() < _now["after"]:
            return
        _now["tries"] += 1
        _now["after"] = time.time() + min(60, 3 * 2 ** _now["tries"])     # if it stops again, wait longer each time
        try:
            _start(want)
        except (TunnelError, keychain.KeychainError, OSError) as e:
            _now["error"] = str(e)


def connected():
    """Whether Cloudflare can reach this Mac through it now."""
    port = _now["port"]
    if not port:
        return False
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/ready", timeout=2) as r:
            on = json.load(r).get("readyConnections", 0) > 0
    except (OSError, ValueError):
        return False
    if on:
        _now.update(tries=0, after=0)      # it worked, so if it stops now it is started again at once
    return on


def wait(seconds, still=lambda: None):
    """Until it is connected. `still` is asked all the time, and can end the waiting."""
    end = time.time() + seconds
    while not connected():
        still()
        if _now["error"]:
            raise TunnelError(_now["error"])
        if time.time() > end or _stop.wait(0.3):
            raise TunnelError("cloudflared couldn't connect this Mac to Cloudflare. Check your internet connection and try again.")


def info():
    return {"program": bool(program()), "connected": connected(), "error": _now["error"]}


def _keep():
    while not _stop.wait(2):
        try:
            sync(soon=False)
        except Exception as e:
            print("tunnel:", e, file=sys.stderr)


def start():
    _stop.clear()
    _now.update(tries=0, after=0)
    old = monitor.setting("tunnel_pid", None)
    # Left over from a Nook that was force-quit. The start time guards against a reused pid.
    if old and old[1] and deploy._pid_start(old[0]) == old[1]:
        try:
            os.killpg(old[0], signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    db.ex("DELETE FROM settings WHERE name='tunnel_pid'")
    threading.Thread(target=_keep, daemon=True).start()


def shutdown():
    """Links stop with Nook: nobody would be looking after them."""
    _stop.set()
    with _lock:
        _halt()
