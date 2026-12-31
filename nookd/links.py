"""Public links: an address on the internet for an app on this Mac, that only the people you name can open.

The order matters. The email check is made first and removed last, so there is never an address without one. Nook only
changes what it made itself: everything it makes at Cloudflare is written down in the links table first."""
import base64
import json
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

from . import cloudflare, config, db, keychain, monitor, outside, tunnel
from .cloudflare import CloudflareError, Refused, change

MOST = 50                         # emails for one app
HOURS = (1, 24, 72, 168)          # how long a link can stay on, or None: until it is turned off
LEFT = "Nook couldn't remove everything at Cloudflare yet"
_lock = threading.RLock()         # one change at Cloudflare at a time
_steps, _off = {}, set()          # by link: what it is doing, and which were turned off meanwhile
TEST = {"for": 90, "every": 2, "settle": 20}    # seconds


class LinkError(Exception):
    pass


from . import linkwatch  # noqa: E402  (they use each other)


class _TurnedOff(Exception):
    pass


# ---------- what was asked for ----------

def tidy_name(name):
    name = str(name or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", name):
        raise LinkError("Use only letters, digits and - in the address.")
    return name


def tidy_emails(emails):
    if not isinstance(emails, list) or not all(isinstance(e, str) for e in emails):
        raise LinkError("That request isn't valid.")
    out = list(dict.fromkeys(e.strip().lower() for e in emails if e.strip()))
    for e in out:
        if len(e) > 254 or not re.fullmatch(r"[a-z0-9.!#$%&'+/=?^_`{|}~-]+@[a-z0-9-]+(\.[a-z0-9-]+)+", e):
            raise LinkError(f"“{e[:80]}” isn't an email address. Enter whole addresses, one for each person.")
    if not out:
        raise LinkError("Enter the email address of at least one person, such as your own.")
    if len(out) > MOST:
        raise LinkError(f"One app can be shared with {MOST} people at most.")
    return out


def tidy_hours(hours):
    if hours is not None and (type(hours) is not int or hours not in HOURS):
        raise LinkError("That request isn't valid.")
    return hours


def _get(id_):
    row = db.one("SELECT * FROM links WHERE id=?", id_)
    if not row:
        raise LinkError("That link no longer exists.")
    return row


def _left(row):
    """Whether something of it may still be at Cloudflare."""
    return bool(row["dns_id"] or row["access_id"])


def share(app_id, name, emails, hours=24):
    """Checks what can be checked at once, then does the rest in the background."""
    app = db.one("SELECT a.*, r.name repo FROM apps a JOIN repos r ON r.id=a.repo_id WHERE a.id=?", app_id)
    if not app:
        raise LinkError("That app no longer exists.")
    if app["port"] in (config.PORT, config.PHONE):
        raise LinkError("Nook itself can't be shared, because it has no password.")
    name, emails, hours = tidy_name(name), tidy_emails(emails), tidy_hours(hours)
    if app["status"] != "running":
        raise LinkError("Start the app first.")
    cf = monitor.setting("cloudflare", None)
    if not cf or cf.get("problem") or not cf.get("team") or not keychain.has(cloudflare.KEY):
        raise LinkError("Connect Nook to Cloudflare first, under Public links.")
    if not tunnel.program():
        raise LinkError("Install cloudflared first: brew install cloudflared")
    host = f"{name}.{cf['domain']}"
    with db.transaction():
        for old in db.q("SELECT * FROM links WHERE app_id=? OR host=?", app_id, host):
            if old["state"] != "off" and old["app_id"] == app_id:
                raise LinkError("This app is shared already.")
            if old["state"] != "off":
                raise LinkError(f"{old['host']} is used by {old['app']} already. Choose another name.")
            if _left(old):
                raise LinkError(f"Nook still has to remove {old['host']} at Cloudflare. Do that first, under Public links.")
            db.ex("DELETE FROM links WHERE id=?", old["id"])
        id_ = db.ex("INSERT INTO links(app_id,app,repo,host,emails,hours,state,zone,account,team,created) VALUES(?,?,?,?,?,?,'starting',?,?,?,?)",
                    app_id, app["name"], app["repo"], host, json.dumps(emails), hours, cf["zone"], cf["account"]["id"], cf["team"], time.time())
    _steps[id_] = "Starting…"
    threading.Thread(target=_open, args=(id_,), daemon=True).start()
    return {"id": id_}


# ---------- turning on ----------

def _key():
    key = keychain.read(cloudflare.KEY)
    if not key:
        raise LinkError("The key to Cloudflare isn't in this Mac's Keychain. Connect again under Public links.")
    return key


def _say(id_, text):
    if id_ in _off:
        raise _TurnedOff
    _steps[id_] = text


def _open(id_):
    with _lock:
        try:
            _make(id_)
            with db.transaction():      # not if it was turned off in the last moment
                if id_ in _off:
                    raise _TurnedOff
                hours = _get(id_)["hours"]
                db.update("links", id_, state="on", error=None, until=time.time() + hours * 3600 if hours else None)
        except _TurnedOff:
            _close(id_)
        except Exception as e:
            _close(id_, str(e) or type(e).__name__)
        finally:
            _steps.pop(id_, None)


def _pages(key, path, **query):
    found, page = [], 1
    while True:
        out = cloudflare.ask(key, path, per_page=100, page=page, **query)
        found += out["result"] or []
        if page >= min((out.get("result_info") or {}).get("total_pages") or 1, 50):
            return found
        page += 1


def _addresses(key, row):
    return [r for r in _pages(key, f"/zones/{row['zone']}/dns_records", name=row["host"]) if r["name"].lower() == row["host"]]


def _guards(app, host):
    """Whether this email check at Cloudflare covers the address, or a part of it."""
    said = [app.get("domain"), *(app.get("self_hosted_domains") or []), *(d.get("uri") for d in app.get("destinations") or [])]
    return any(re.sub(r"^https?://", "", s).split("/")[0].split(":")[0].lower() == host for s in said if s)


def _checks(key, row):
    return [a for a in _pages(key, f"/accounts/{row['account']}/access/apps") if _guards(a, row["host"])]


def _ours(record):
    """An address that leads to Nook's own tunnel can only be Nook's."""
    t = monitor.setting("tunnel", None)
    return bool(t) and record["type"] == "CNAME" and record["content"].lower() == f"{t['id']}.cfargotunnel.com"


def _title(row):
    return f"Nook: {row['host']}"


def _policy(row, emails, id_=None):
    return {**({"id": id_} if id_ else {}), "name": "People you chose in Nook", "decision": "allow", "precedence": 1, "include": [{"email": {"email": e}} for e in emails]}


def _check_body(row, emails, pin, policy=None):
    return {"type": "self_hosted", "name": _title(row), "domain": row["host"], "session_duration": "24h", "app_launcher_visible": False,
            "allowed_idps": [pin], "policies": [_policy(row, emails, policy)]}


def _strict(app, row, emails):
    """Only true if what Cloudflare made lets in these people and nobody else."""
    try:
        allowed = [i["email"]["email"].lower() for p in app["policies"] for i in p["include"] if p["decision"] == "allow" and list(i) == ["email"]]
        return bool(app["aud"]) and _guards(app, row["host"]) and len(app["policies"]) == 1 and len(app["policies"][0]["include"]) == len(allowed) and set(allowed) == set(emails)
    except (KeyError, TypeError, AttributeError):
        return False


def _pin(key, account):
    """The way to sign in with a code sent by email."""
    for p in _pages(key, f"/accounts/{account}/access/identity_providers"):
        if p["type"] == "onetimepin":
            return p["id"]
    return change(key, "POST", f"/accounts/{account}/access/identity_providers", {"type": "onetimepin", "name": "One-time PIN", "config": {}})["id"]


def _tunnel(key, account):
    """Nook's own tunnel, made the first time. Others in the account are left alone."""
    now = monitor.setting("tunnel", None)
    if now and now["account"] == account and keychain.has(tunnel.SECRET):
        try:
            if not cloudflare.ask(key, f"/accounts/{account}/cfd_tunnel/{now['id']}")["result"].get("deleted_at"):
                return now["id"]
        except Refused as e:
            if e.status != 404:
                raise
    secret = secrets.token_hex(32)
    keychain.save(tunnel.SECRET, secret)
    made = change(key, "POST", f"/accounts/{account}/cfd_tunnel", {"name": f"nook-{secrets.token_hex(4)}", "config_src": "local", "tunnel_secret": base64.b64encode(bytes.fromhex(secret)).decode()})
    monitor.set_setting("tunnel", {"id": made["id"], "account": account})
    return made["id"]


def _make(id_):
    row, key = _get(id_), _key()
    emails, host = json.loads(row["emails"]), row["host"]
    _say(id_, "Looking whether the address is free…")
    for r in _addresses(key, row):
        if not _ours(r):
            raise LinkError(f"{host} is already in use at Cloudflare. Choose another name.")
        change(key, "DELETE", f"/zones/{row['zone']}/dns_records/{r['id']}")     # left behind by an earlier link
    if _checks(key, row):
        raise LinkError(f"Cloudflare Access already has an application for {host}. Choose another name, or delete it there if Nook made it: its name is then “{_title(row)}”.")
    _say(id_, "Making the email check…")
    pin = _pin(key, row["account"])
    db.update("links", id_, access_id="?")      # if the answer gets lost, Nook still knows to look for it
    made = change(key, "POST", f"/accounts/{row['account']}/access/apps", _check_body(row, emails, pin))
    db.update("links", id_, access_id=made["id"])
    if not _strict(made, row, emails):
        raise LinkError("Cloudflare didn't make the email check as Nook asked, so nothing was put online.")
    _say(id_, "Connecting this Mac to Cloudflare…")
    to = _tunnel(key, row["account"])
    db.update("links", id_, aud=made["aud"])    # from here on, visitors with a pass would get through
    tunnel.sync()
    tunnel.wait(45, lambda: _say(id_, _steps.get(id_)))
    _say(id_, "Adding the address…")
    db.update("links", id_, dns_id="?")
    db.update("links", id_, dns_id=change(key, "POST", f"/zones/{row['zone']}/dns_records", {
        "type": "CNAME", "name": host, "content": f"{to}.cfargotunnel.com", "proxied": True, "ttl": 1, "comment": "Made by Nook"})["id"])
    _say(id_, "Testing it from the outside…")
    _test(id_, host, row["team"], cloudflare.ask(key, f"/zones/{row['zone']}")["result"].get("name_servers") or [])


def _asks(answer, team):
    """Whether that is Cloudflare's own sign-in page for this account."""
    to = urlsplit((answer or (0, ""))[1] or "")
    return bool(answer) and answer[0] in (302, 303, 307) and to.scheme == "https" and to.hostname == team


def _live(host, servers, began):
    """Whether the name can be found. If a browser looks it up too early, its network remembers that it doesn't exist."""
    if config.OUTSIDE:
        return True
    # First a name that exists. If something else answers for the name servers, asking it for the new one
    # would make it remember a "no". Then there is nobody to ask, and only waiting helps.
    found = None if outside.look_up(host.split(".", 1)[1], servers) is None else outside.look_up(host, servers)
    return time.time() > began + TEST["settle"] if found is None else bool(found)


def _test(id_, host, team, servers):
    began, last = time.time(), None
    while True:
        _say(id_, "Testing it from the outside…")
        last = outside.visit(host, team) or last
        if _asks(last, team):
            if _live(host, servers, began):
                return
        elif last and last[0] < 300:
            raise LinkError("The address opened without asking for an email, so Nook turned it off.")
        if time.time() > began + TEST["for"]:
            break
        time.sleep(TEST["every"])
    if _asks(last, team):
        raise LinkError(f"The email check works, but {host} didn't go live at Cloudflare in time, so Nook turned the link off. Try again in a few minutes.")
    if last:
        raise LinkError(f"Strangers didn't get Cloudflare's sign-in page (the answer was {last[0]}), so Nook turned the link off. Try again in a few minutes.")
    raise LinkError(f"Nook couldn't reach Cloudflare to test {host}, so it turned the link off. Check your internet connection and try again.")


# ---------- turning off ----------

def _cut(id_):
    """Nobody gets through any more once this returns. Needs neither Cloudflare nor the internet."""
    _off.add(id_)
    db.update("links", id_, state="off", error=None)
    tunnel.sync()


def _remove(key, path):
    try:
        change(key, "DELETE", path)
    except Refused as e:
        if e.status != 404:      # it is gone already
            raise


def _close(id_, error=None):
    """Cut it off, then remove what Nook made: the address first, the email check last. True if nothing is left."""
    with _lock:
        row = db.one("SELECT * FROM links WHERE id=?", id_)
        if not row:
            return True
        db.update("links", id_, state="off", error=error)
        tunnel.sync()
        try:
            if _left(row):
                key = _key()
                if row["dns_id"]:
                    for rid in {r["id"] for r in _addresses(key, row) if r["id"] == row["dns_id"] or _ours(r)}:
                        _remove(key, f"/zones/{row['zone']}/dns_records/{rid}")
                    db.update("links", id_, dns_id=None)
                if row["access_id"]:
                    for aid in [row["access_id"]] if row["access_id"] != "?" else [a["id"] for a in _checks(key, row) if a["name"] == _title(row)]:
                        _remove(key, f"/accounts/{row['account']}/access/apps/{aid}")
                    db.update("links", id_, access_id=None)
        except Exception as e:
            db.update("links", id_, error=f"{error + ' ' if error else ''}{LEFT}: {e}")
            return False
        if not error:
            db.ex("DELETE FROM links WHERE id=?", id_)
        return True


def turn_off(id_):
    _get(id_)
    busy = id_ in _steps
    _cut(id_)
    if busy:        # what is turning it on sees that, and stops at its next step
        _tidy_later(id_)
        return {"left": False}
    return {"left": not _tidy(id_)}


def _tidy(id_, error=None):
    try:
        return _close(id_, error)
    finally:
        _off.discard(id_)


def _tidy_later(id_, error=None):
    threading.Thread(target=_tidy, args=(id_, error), daemon=True).start()


def expire(id_):
    """Turn it off because its time is over. False if it was given more time just now, or is off already."""
    with db.transaction():
        row = db.one("SELECT state,until FROM links WHERE id=?", id_)
        if not row or row["state"] != "on" or not row["until"] or row["until"] > time.time():
            return False
        _off.add(id_)
        db.update("links", id_, state="off", error=None)
    tunnel.sync()
    _tidy_later(id_)
    return True


def shut(id_, why):
    """Turn it off because something is wrong with it. False if it is off already."""
    if (db.one("SELECT state FROM links WHERE id=?", id_) or {}).get("state") != "on":
        return False
    _cut(id_)
    _tidy_later(id_, why)
    return True


def finish(id_):
    """Try again to remove what is left of a link that is off. Why it was turned off stays on the page."""
    return _close(id_, (_get(id_)["error"] or "").split(LEFT)[0].strip() or None)


def forget(id_):
    """For when the key is gone for good: what is left has to be deleted at Cloudflare by hand."""
    if _get(id_)["state"] != "off" or id_ in _steps:
        raise LinkError("Turn the link off first.")
    db.ex("DELETE FROM links WHERE id=?", id_)


def app_leaves(app_id):
    """Before an app is removed: its port could soon belong to something else."""
    for row in db.q("SELECT id FROM links WHERE app_id=?", app_id):
        _cut(row["id"])
        _tidy_later(row["id"])


# ---------- how long, and who can open it ----------

def keep_on(id_, hours):
    """From now on for so many hours, or until it is turned off."""
    hours = tidy_hours(hours)
    with db.transaction():
        if _get(id_)["state"] != "on":
            raise LinkError("This link isn't on.")
        db.update("links", id_, hours=hours, until=time.time() + hours * 3600 if hours else None)
    tunnel.sync()


def let_in(id_, emails):
    emails = tidy_emails(emails)
    with _lock:
        row = _get(id_)
        if row["state"] != "on":
            raise LinkError("This link isn't on.")
        before, key = json.loads(row["emails"]), _key()
        path = f"/accounts/{row['account']}/access/apps/{row['access_id']}"
        now = cloudflare.ask(key, path)["result"]
        policy = next((p.get("id") for p in now.get("policies") or []), None)
        made = change(key, "PUT", path, _check_body(row, emails, _pin(key, row["account"]), policy))
        if not _strict(made, row, emails):
            _close(id_, "Cloudflare didn't change the email check as Nook asked, so Nook turned the link off.")
            raise LinkError("Cloudflare didn't change the email check as Nook asked, so Nook turned the link off.")
        db.update("links", id_, emails=json.dumps(emails))
        if set(before) - set(emails):
            try:
                change(key, "POST", f"{path}/revoke_tokens", {})
            except CloudflareError as e:
                raise LinkError(f"The list is changed, but people you removed may stay signed in for up to a day. To cut them off now, turn the link off and share the app again. ({e})")


# ---------- the rest of Nook ----------

def info():
    rows = db.q("SELECT l.*, a.desired, w.state look FROM links l LEFT JOIN apps a ON a.id=l.app_id LEFT JOIN watch w ON w.key='app:'||l.app_id ORDER BY l.host")
    return {"tunnel": tunnel.info(), "links": [{
        "id": r["id"], "app_id": r["app_id"], "app": r["app"], "repo": r["repo"], "host": r["host"], "emails": json.loads(r["emails"]), "state": r["state"], "error": r["error"],
        "step": _steps.get(r["id"]), "left": r["state"] == "off" and _left(r) and r["id"] not in _steps, "stopped": r["desired"] != "running", "down": r["look"] == "down",
        "hours": r["hours"], "until": r["until"], "created": r["created"], **linkwatch.about(r["id"])} for r in rows]}


def leave():
    """Before Cloudflare is disconnected."""
    if db.one("SELECT id FROM links WHERE state<>'off' OR dns_id IS NOT NULL OR access_id IS NOT NULL"):
        raise LinkError("Turn off your public links first. Without its key, Nook couldn't remove them from Cloudflare.")
    now = monitor.setting("tunnel", None)
    if now:
        try:
            _remove(_key(), f"/accounts/{now['account']}/cfd_tunnel/{now['id']}")
        except (CloudflareError, LinkError, keychain.KeychainError):
            pass        # an empty tunnel does nothing
    keychain.delete(tunnel.SECRET)
    db.ex("DELETE FROM settings WHERE name='tunnel'")
    db.ex("DELETE FROM links")        # only those that never worked


def start():
    halfway = [r["id"] for r in db.q("SELECT id FROM links WHERE state='starting'")]
    for id_ in halfway:
        db.update("links", id_, state="off")
    tunnel.start()
    linkwatch.start()

    def tidy():
        for id_ in halfway:
            _close(id_, "Nook closed while it was sharing this app.")
    if halfway:
        threading.Thread(target=tidy, daemon=True).start()
