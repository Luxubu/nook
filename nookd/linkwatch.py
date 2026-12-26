"""Looks after the public links: turns them off when their time is over, says so when one doesn't work, and finishes
what couldn't be removed at Cloudflare.

When time is over, the tunnel stops letting anyone through by itself (see shared() in tunnel.py). So that needs neither
this nor the internet."""
import json
import sys
import threading
import time

from . import cloudflare, db, keychain, links, monitor, outside, tunnel

# Seconds: between two rounds, between two looks at a link at Cloudflare (sooner after a bad one), before a problem
# is news, between two tries to remove what is left, and the pause after which this Mac must have been asleep.
EVERY = {"round": 5, "look": 300, "again": 30, "patience": 120, "retry": 120, "asleep": 60}
SPANS = {1: "hour is", 24: "24 hours are", 72: "3 days are", 168: "week is"}
AGAIN = "Turn the link off and share the app again."

_seen = {}                # link -> what is known about it
_tries = {}               # link that is off, but not removed at Cloudflare -> [when it was last tried, how often]
_state = {"at": 0}        # when the last round ended


def _new():
    return {"next": 0, "found": None, "why": None, "since": None, "told": False, "last": None}


class _Open(Exception):
    """Strangers get in."""


def _inspect(row):
    """What is wrong with it at Cloudflare, or None. What can't be found out now is no problem."""
    try:
        key = links._key()
        try:
            check = cloudflare.ask(key, f"/accounts/{row['account']}/access/apps/{row['access_id']}")["result"]
        except cloudflare.Refused as e:
            if e.status == 404:
                return f"Its email check is gone at Cloudflare, so nobody can open it. {AGAIN}"
            raise
        if not links._strict(check, row, json.loads(row["emails"])):
            return f"Its email check was changed at Cloudflare, so Nook can't tell who can open it. {AGAIN}"
        if not any(links._ours(r) for r in links._addresses(key, row)):
            return f"Its address is gone at Cloudflare. {AGAIN}"
    except (cloudflare.CloudflareError, links.LinkError, keychain.KeychainError):
        pass
    said = outside.visit(row["host"], row["team"])
    if said and said[0] < 300:
        raise _Open
    if said and not links._asks(said, row["team"]):
        return f"Strangers don't get Cloudflare's sign-in page (the answer was {said[0]})."


def _wrong(row, seen, now):
    if not tunnel.connected():
        return tunnel._now["error"] or "This Mac isn't connected to Cloudflare. Check its internet connection."
    if now >= seen["next"]:
        seen["found"] = _inspect(row)
        seen["next"] = now + EVERY["again" if seen["found"] else "look"]
    return seen["found"]


def _minutes(seconds):
    n = max(1, round(seconds / 60))
    return f"{n} minute{'s' if n > 1 else ''}" if n < 90 else f"{round(n / 60)} hours"


def _tell(news):
    bad, good = [n for n in news if n[1]], [n for n in news if not n[1]]
    if len(bad) == 1:
        monitor.tell(f"Problem with {bad[0][0]}", bad[0][1])
    elif bad:
        same = len({why for _, why, _ in bad}) == 1
        monitor.tell(f"Problem with {len(bad)} public links", bad[0][1] if same else ", ".join(host for host, _, _ in bad))
    if len(good) == 1:
        monitor.tell(f"{good[0][0]} works again", f"The problem lasted {_minutes(good[0][2])}.")
    elif good:
        monitor.tell(f"{len(good)} public links work again", ", ".join(host for host, _, _ in good))


def look():
    """One round."""
    now = time.time()
    slept = _state["at"] if _state["at"] and now - _state["at"] > EVERY["asleep"] else None
    rows, news = db.q("SELECT l.*,a.desired FROM links l LEFT JOIN apps a ON a.id=l.app_id"), []
    for row in rows:
        id_ = row["id"]
        if row["state"] == "on" and row["until"] and row["until"] <= now:
            if links.expire(id_):
                monitor.tell(f"{row['host']} is off", f"Its {SPANS.get(row['hours'], 'time is')} over. Share the app again if you still need it.")
        elif row["state"] == "on" and row["desired"] == "running":
            seen = _seen.setdefault(id_, _new())
            if slept:       # not news, but good to know. It gets a moment to connect again.
                seen["last"] = {"from": slept, "to": now, "why": "This Mac was asleep."}
                if not seen["told"]:
                    seen.update(why=None, since=None)
            try:
                why = _wrong(row, seen, now)
            except _Open:
                if links.shut(id_, "The address opened without asking for an email, so Nook turned it off."):
                    monitor.tell(f"Nook turned off {row['host']}", "It opened without asking for an email.")
                continue
            if why:
                seen.update(why=why, since=seen["since"] or now)
                if not seen["told"] and now - seen["since"] >= EVERY["patience"]:
                    seen["told"] = True
                    news.append((row["host"], why, 0))
            elif seen["why"]:
                if now - seen["since"] >= EVERY["asleep"]:
                    seen["last"] = {"from": seen["since"], "to": now, "why": seen["why"]}
                if seen["told"]:
                    news.append((row["host"], None, now - seen["since"]))
                seen.update(why=None, since=None, told=False)
        else:
            _seen.pop(id_, None)
        if row["state"] == "off" and links._left(row) and id_ not in links._steps and id_ not in links._off:
            tried = _tries.setdefault(id_, [now, 0])
            if now - tried[0] >= EVERY["retry"]:
                tried[:] = [now, tried[1] + 1]
                links.finish(id_)
        else:
            _tries.pop(id_, None)
    for known in (_seen, _tries):
        for id_ in set(known) - {r["id"] for r in rows}:
            known.pop(id_, None)
    _tell(news)
    _state["at"] = time.time()


def about(id_):
    """For the page: a problem only once it has lasted, and the last time that it couldn't be opened."""
    seen = _seen.get(id_) or _new()
    return {"trouble": seen["why"] if seen["told"] else None, "since": seen["since"] if seen["told"] else None, "last": seen["last"]}


def attention():
    """For the home page."""
    rows = db.q("SELECT * FROM links ORDER BY host")
    item = {"to": "/apps/links", "action": "Open"}
    for r in rows:
        if r["state"] == "on" and (why := about(r["id"])["trouble"]):
            yield {**item, "key": f"link:{r['id']}", "tone": "bad", "text": f"Problem with {r['host']}", "note": why}
        elif r["state"] == "off" and links._left(r) and _tries.get(r["id"], (0, 0))[1]:
            yield {**item, "key": f"link:{r['id']}", "tone": "warn", "text": f"{r['host']} is off, but not removed at Cloudflare yet", "note": "Nobody can open it. Nook keeps trying to remove it."}
    if rows and (why := cloudflare.ending()):
        yield {**item, "key": "cloudflare", "tone": "warn", "text": why, "note": "Your public links need it.", "action": "See why"}


def _loop():
    while not tunnel._stop.wait(EVERY["round"]):
        try:
            look()
        except Exception as e:
            print(f"links: {e!r}", file=sys.stderr)


def start():
    _seen.clear()
    _tries.clear()
    _state["at"] = 0
    threading.Thread(target=_loop, daemon=True).start()
