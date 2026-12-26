"""The connection to your Cloudflare account. Connecting only looks. What changes something there is in links.py."""
import json
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urlencode

from . import config, db, keychain, monitor

KEY = "Cloudflare"         # its name in the Keychain
_lock = threading.Lock()   # one change at a time


class CloudflareError(Exception):
    pass


class Refused(CloudflareError):
    """Cloudflare answered, and the answer was no."""

    def __init__(self, status, said, text=None):
        super().__init__(text or f"Cloudflare said no: {said or status}.")
        self.status, self.said = status, said


# ---------- asking ----------

class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):     # never take the key to another address
        return None


stay = urllib.request.build_opener(_Stay)


def ask(key, path, method="GET", body=None, **query):
    """One question to Cloudflare: the whole answer."""
    url = config.CLOUDFLARE + path + ("?" + urlencode(query) if query else "")
    try:
        sent = None if body is None else json.dumps(body).encode()
        with stay.open(urllib.request.Request(url, sent, {"Authorization": f"Bearer {key}", "User-Agent": "Nook", "Content-Type": "application/json"}, method=method), timeout=15 if method == "GET" else 30) as r:
            status, body = r.status, r.read()
    except urllib.error.HTTPError as e:
        with e:
            status, body = e.code, e.read()
    except OSError:
        raise CloudflareError("Cloudflare can't be reached. Check your internet connection and try again.")
    if status == 429:
        raise CloudflareError("Cloudflare got too many questions from this account. Wait five minutes and try again.")
    try:
        out = json.loads(body) if body or status >= 300 else {"result": None}
        ok = out.get("success", status < 300)      # some answers leave it out
    except (ValueError, AttributeError):
        ok = out = None
    if status >= 500 or ok is None:
        raise CloudflareError("Cloudflare is having trouble answering. Try again in a few minutes.")
    if not ok:
        raise Refused(status, "; ".join(str(e.get("message", "")) for e in out.get("errors") or [])[:300])
    return out


def change(key, method, path, body=None):
    """Make, change or delete something at Cloudflare: what it is now."""
    try:
        return ask(key, path, method, body)["result"]
    except Refused as e:
        if e.status in (401, 403):
            need = next(p for part, p in PERMISSIONS if part in path)
            raise Refused(e.status, e.said, f"Cloudflare didn't let Nook change this. Check that the key has “{need}”. (It said: {e.said or e.status})")
        raise


def _about(key, account=None):
    """What Cloudflare says about the key itself, or None. A key belongs to a person or to an account."""
    for path in ["/user/tokens/verify"] + ([f"/accounts/{account}/tokens/verify"] if account else []):
        try:
            return ask(key, path)["result"]
        except Refused:
            pass


def domains(key):
    found, page = [], 1
    try:
        while True:
            out = ask(key, "/zones", status="active", per_page=50, page=page)
            found += [{"id": z["id"], "name": z["name"], "account": {"id": z["account"]["id"], "name": z["account"]["name"]}} for z in out["result"]]
            if page >= min((out.get("result_info") or {}).get("total_pages") or 1, 20):
                break
            page += 1
    except Refused:
        if not key.startswith("cfat_") and not _about(key):     # an account's key can't be asked about without knowing the account
            raise Refused(401, "", "Cloudflare doesn't accept this key. Copy the whole key again, or make a new one.")
        found = []
    if not found:
        raise CloudflareError("This key can't see a domain. It needs “Zone: Read” for a domain that is active on Cloudflare.")
    return sorted(found, key=lambda z: z["name"])


NEEDS = (("tunnels", "Tunnels", "Account: Cloudflare Tunnel: Edit"),
         ("access", "Email checks", "Account: Access: Apps and Policies: Edit"),
         ("team", "Sign-in settings", "Account: Access: Organizations, Identity Providers, and Groups: Edit"),
         ("dns", "Web addresses", "Zone: DNS: Edit"))


PERMISSIONS = (("/cfd_tunnel", NEEDS[0][2]), ("/access/apps", NEEDS[1][2]), ("/access/", NEEDS[2][2]), ("/dns_records", NEEDS[3][2]))


def look(key, zone):
    """(what the key can see, the team's name). Asks only to read, so it can't tell whether the key may also change things."""
    account = f"/accounts/{zone['account']['id']}"
    asks = {"tunnels": f"{account}/cfd_tunnel", "access": f"{account}/access/apps", "team": f"{account}/access/organizations", "dns": f"/zones/{zone['id']}/dns_records"}

    def one(need):
        id_, name, permission = need
        try:
            out = ask(key, asks[id_], **({} if id_ == "team" else {"per_page": 5}))["result"]
        except Refused as e:
            off = "not_enabled" in e.said or (id_ == "team" and e.status == 404)
            return {"id": id_, "name": name, "ok": False, "off": off, "needs": permission}, None
        team = (out or {}).get("auth_domain") if id_ == "team" else None
        return {"id": id_, "name": name, "ok": id_ != "team" or bool(team), "off": id_ == "team" and not team, "needs": permission}, team
    with ThreadPoolExecutor(len(NEEDS)) as pool:
        done = list(pool.map(one, NEEDS))
    return [c for c, _ in done], next((t for _, t in done if t), None)


def wrong(checks):
    """What to do about the checks that failed, or None."""
    if any(c["off"] for c in checks):
        return "Zero Trust isn't set up in this Cloudflare account yet. Open Zero Trust in Cloudflare, choose a team name and the free plan, then try again."
    if missing := [c["needs"] for c in checks if not c["ok"]]:
        return f"This key is missing {'a permission' if len(missing) == 1 else 'some permissions'}: {'; '.join(missing)}. Add {'it' if len(missing) == 1 else 'them'} to the key in Cloudflare, then try again."


# ---------- connecting ----------

def tidy(key):
    key = re.sub(r"^Bearer\s+", "", key.strip(), flags=re.I)
    if key.startswith("cfk_") or re.fullmatch(r"[0-9a-f]{37}", key):
        raise CloudflareError("That is your Global API Key, which can do everything in your account. Make an API token with only what Nook needs instead.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,200}", key):
        raise CloudflareError("That doesn't look like a Cloudflare API token. Copy the whole token, without spaces.")
    return key


def _result(key, zone):
    checks, team = look(key, zone)
    about = _about(key, zone["account"]["id"]) or {}
    return {"domain": zone["name"], "zone": zone["id"], "account": zone["account"], "team": team, "checks": checks,
            "problem": wrong(checks), "expires": about.get("expires_on"), "checked": time.time()}


def connect(key, zone=None):
    """Checks the key and keeps it. If it can see several domains and none is chosen, returns them and keeps nothing."""
    key = tidy(key)
    with _lock:
        seen = domains(key)
        if not zone and len(seen) > 1:
            return {"choose": [{"id": z["id"], "name": z["name"], "account": z["account"]["name"]} for z in seen]}
        picked = next((z for z in seen if not zone or z["id"] == zone), None)
        if not picked:
            raise CloudflareError("This key can't see that domain any more. Try again.")
        if db.one("SELECT id FROM links WHERE (zone<>? OR account<>?) AND (state<>'off' OR dns_id IS NOT NULL OR access_id IS NOT NULL)", picked["id"], picked["account"]["id"]):
            raise CloudflareError("Turn off your public links first. They belong to another domain.")
        found = _result(key, picked)
        if found["problem"]:
            raise CloudflareError(found["problem"])
        keychain.save(KEY, key)
        monitor.set_setting("cloudflare", found)
    return info()


def check():
    """Ask Cloudflare again. If it can't be reached, what is known stays as it was."""
    with _lock:
        now = monitor.setting("cloudflare", None)
        if not now:
            raise CloudflareError("Cloudflare isn't connected.")
        key = keychain.read(KEY)
        if not key:
            return info()
        try:
            zone = next((z for z in domains(key) if z["id"] == now["zone"]), None)
            found = _result(key, zone) if zone else {"checks": [], "problem": f"This key can't see {now['domain']} any more."}
        except Refused as e:
            found = {"checks": [], "problem": str(e)}     # what it could see before says nothing now
        monitor.set_setting("cloudflare", {**now, "checked": time.time(), **found})
    return info()


def disconnect():
    with _lock:
        keychain.delete(KEY)
        db.ex("DELETE FROM settings WHERE name='cloudflare'")


def ending():
    """What is wrong with the key, or about to be, as far as is known here. Or None."""
    now = monitor.setting("cloudflare", None) or {}
    if now.get("problem"):
        return "The connection to Cloudflare needs your attention"
    try:
        left = datetime.fromisoformat(now["expires"].replace("Z", "+00:00")).timestamp() - time.time()
    except (KeyError, AttributeError, ValueError):       # it has no end
        return None
    return None if left > 14 * 86400 else "Nook's key to Cloudflare stops working soon" if left > 0 else "Nook's key to Cloudflare has expired"


def info():
    """What the page shows. Never the key."""
    now = monitor.setting("cloudflare", None)
    if not now:
        return {"connected": False}
    # After a restore on another Mac, the settings are here but the key isn't.
    return {"connected": True, "key": keychain.has(KEY), **{k: now.get(k) for k in ("domain", "team", "checks", "problem", "expires", "checked")}, "account": now["account"]["name"]}
