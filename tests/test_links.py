"""Public links, against a pretend Cloudflare that keeps what it is told, a pretend cloudflared and a pretend Keychain."""
import json
import os
import shutil
import signal
import socket
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import yaml

from nookd import cloudflare, config, db, deploy, keychain, links, linkwatch, monitor, outside, server, tunnel

KEY, TEAM = "cfut_" + "a1B2" * 10, "sam.cloudflareaccess.com"

# Says it is connected as soon as it runs, and writes down how it was started.
CLOUDFLARED = """#!{python} -I
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
a = sys.argv[1:]
with open({seen!r}, "a") as f:
    f.write(json.dumps({{"args": a, "env": os.environ.get("TUNNEL_CRED_CONTENTS"), "pid": os.getpid()}}) + "\\n")
if os.path.exists({broken!r}):
    sys.exit(1)
class Ready(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{{"status":200,"readyConnections":4}}')
    def log_message(self, *_): pass
HTTPServer(("127.0.0.1", int(a[a.index("--metrics") + 1].split(":")[1])), Ready).serve_forever()
"""


class Account(BaseHTTPRequestHandler):
    """A Cloudflare account. `rule` can answer a request in its own way, to make something go wrong."""

    @classmethod
    def reset(cls):
        cls.dns, cls.apps, cls.idps, cls.tunnels, cls.done, cls.n, cls.rule, cls.outside = {}, {}, {}, {}, [], 0, None, None

    def handle_any(self):
        me, method, url = type(self), self.command, urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
        if path.startswith("/outside/"):
            assert "Authorization" not in self.headers
            return self.stranger(path.split("/")[2])
        if self.headers["Authorization"] != f"Bearer {KEY}":
            return self.no(403, "Invalid access token")
        if method != "GET":
            me.done.append((method, path, body))
        if me.rule and (said := me.rule(method, path, body)):
            return self.no(*said)
        part = path.split("/")
        if len(part) == 3 and part[1] == "zones":
            return self.yes({"id": part[2], "name_servers": ["ann.ns.example", "bob.ns.example"]})
        kind = next((k for k in ("dns_records", "apps", "identity_providers", "cfd_tunnel") if k in part), None)
        store = {"dns_records": me.dns, "apps": me.apps, "identity_providers": me.idps, "cfd_tunnel": me.tunnels}.get(kind)
        if store is None:
            return self.no(404, "no such address")
        id_ = part[part.index(kind) + 1] if part[-1] != kind else None
        if part[-1] == "revoke_tokens":
            return self.yes({})
        if id_ and id_ not in store:
            return self.no(404, "not found")
        if method == "GET":
            found = [r for r in store.values() if "name" not in query or r["name"] == query["name"][0]]
            return self.yes(store[id_] if id_ else found)
        if method == "DELETE":
            if kind == "dns_records":
                assert store.pop(id_)
                return self.say(200, {"result": {"id": id_}})            # as the real one may: without "success"
            if kind == "apps":     # the rule that matters most
                assert not any(d["name"] == store[id_]["domain"] for d in me.dns.values()), "the email check went before the address"
            return self.yes(store.pop(id_))
        if not id_:
            me.n += 1
            id_ = f"{kind}-{me.n}"
        if kind == "dns_records":
            assert any(a["domain"] == body["name"] for a in me.apps.values()), "an address without an email check"
        store[id_] = {**body, "id": id_, **({"aud": f"aud-of-{id_}"} if kind == "apps" else {})}
        self.yes(store[id_])

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def stranger(self, host):
        me = type(self)
        if me.outside:
            return self.say(me.outside, {}, "https://elsewhere.example/login")
        if not any(d["name"] == host for d in me.dns.values()):
            return self.say(530, {})
        if any(a["domain"] == host for a in me.apps.values()):
            return self.say(302, {}, f"https://{TEAM}/cdn-cgi/access/login/{host}?kid=1")
        self.say(200, {"the": "app itself"})

    def yes(self, result):
        self.say(200, {"success": True, "errors": [], "result": result})

    def no(self, status, why):
        self.say(status, {"success": False, "errors": [{"code": 1, "message": why}], "result": None})

    def say(self, status, out, to=None):
        body = json.dumps(out).encode()
        self.send_response(status)
        if to:
            self.send_header("Location", to)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Links(unittest.TestCase):
    def setUp(self):
        config.ensure_dirs()
        db.init()
        for t in ("links", "settings", "repos"):
            db.ex(f"DELETE FROM {t}")
        Account.reset()
        self.dir = Path(tempfile.mkdtemp())
        self.seen, self.broken = self.dir / "seen", self.dir / "broken"
        exe = self.dir / "cloudflared"
        exe.write_text(CLOUDFLARED.format(python=sys.executable, seen=str(self.seen), broken=str(self.broken)))
        exe.chmod(0o755)
        web = ThreadingHTTPServer(("127.0.0.1", 0), Account)
        self.faults = []
        web.handle_error = lambda *_: self.faults.append(sys.exc_info()[1])     # one of the asserts above
        threading.Thread(target=web.serve_forever, args=(0.02,), daemon=True).start()
        base = f"http://127.0.0.1:{web.server_port}"
        for p in (mock.patch.multiple(config, CLOUDFLARE=base, OUTSIDE=base + "/outside", CLOUDFLARED=str(exe), KEYCHAIN=str(self.dir / "keychain")),
                  mock.patch.dict(links.TEST, {"for": 0.6, "every": 0.05, "settle": 0.1})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.dir)
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)
        keychain.save(cloudflare.KEY, KEY)
        monitor.set_setting("cloudflare", {"domain": "example.com", "zone": "z1", "account": {"id": "acc", "name": "Sam"}, "team": TEAM, "checks": [], "problem": None})
        self.repo = db.ex("INSERT INTO repos(name,created,updated) VALUES('shop',0,0)")
        self.app = self.add("web", 3001)
        tunnel._stop.clear()
        linkwatch._seen.clear()
        linkwatch._tries.clear()
        linkwatch._state["at"] = 0
        self.clock, self.told = time.time(), []
        for p in (mock.patch.object(linkwatch, "time", types.SimpleNamespace(time=lambda: self.clock)), mock.patch.object(monitor, "tell", lambda *a: self.told.append(a))):
            p.start()
            self.addCleanup(p.stop)
        tunnel._now.update(p=None, text=None, port=None, error=None, tries=0, after=0)
        self.addCleanup(tunnel.shutdown)

    def tearDown(self):
        self.quiet()
        self.assertEqual(self.faults, [])

    def add(self, name, port, **more):
        f = {"repo_id": self.repo, "name": name, "type": "static", "port": port, "status": "running", "desired": "running", "release_id": 1, "updated": 0, **more}
        return db.ex(f"INSERT INTO apps({','.join(f)}) VALUES({','.join('?' * len(f))})", *f.values())

    def until(self, ok, what="that"):
        end = time.time() + 15
        while not ok():
            self.assertLess(time.time(), end, f"waited too long for {what}: {links.info()}")
            time.sleep(0.01)

    def quiet(self):
        self.until(lambda: not links._steps and not links._off, "the background work")

    def share(self, app=None, name="shop", emails=("sam@example.com",)):
        id_ = links.share(app or self.app, name, list(emails))["id"]
        self.until(lambda: id_ not in links._steps, "sharing")
        return db.one("SELECT * FROM links WHERE id=?", id_)

    def rules(self):
        return {r["hostname"]: r for r in yaml.safe_load(tunnel._now["text"])["ingress"] if "hostname" in r} if tunnel._now["text"] else {}

    def nothing_left(self):
        self.assertEqual((Account.dns, Account.apps, self.rules()), ({}, {}, {}))

    # ---------- on and off ----------

    def test_on_and_off(self):
        row = self.share(emails=["Sam@Example.com ", "ann@example.com", "sam@example.com"])
        self.assertEqual((row["state"], row["error"], row["host"]), ("on", None, "shop.example.com"))
        made = [(m, p.rsplit("/", 1)[-1]) for m, p, _ in Account.done]
        self.assertEqual(made, [("POST", "identity_providers"), ("POST", "apps"), ("POST", "cfd_tunnel"), ("POST", "dns_records")])     # the check first, the address last
        check, = Account.apps.values()
        self.assertEqual(check["policies"][0]["include"], [{"email": {"email": "sam@example.com"}}, {"email": {"email": "ann@example.com"}}])
        self.assertEqual((check["policies"][0]["decision"], len(check["policies"]), check["allowed_idps"]), ("allow", 1, ["identity_providers-1"]))
        address, = Account.dns.values()
        self.assertEqual((address["name"], address["proxied"], address["content"]), ("shop.example.com", True, f"{monitor.setting('tunnel', None)['id']}.cfargotunnel.com"))
        rule = self.rules()["shop.example.com"]
        self.assertEqual(rule["service"], "http://127.0.0.1:3001")
        self.assertEqual(rule["originRequest"]["access"], {"required": True, "teamName": "sam", "audTag": [check["aud"]]})
        self.assertEqual(yaml.safe_load(tunnel._now["text"])["ingress"][-1], {"service": "http_status:404"})
        self.assertTrue(links.info()["tunnel"]["connected"])
        Account.done.clear()
        self.assertEqual(links.turn_off(row["id"]), {"left": False})
        self.assertEqual([p.split("/")[-2] for _, p, _ in Account.done], ["dns_records", "apps"])
        self.nothing_left()
        self.assertEqual(links.info()["links"], [])
        self.assertIsNone(tunnel._now["p"])

    def test_the_tunnels_key_stays_hidden(self):
        self.share()
        secret, how = keychain.read(tunnel.SECRET), json.loads(self.seen.read_text().splitlines()[-1])
        import base64
        coded = base64.b64encode(bytes.fromhex(secret)).decode()
        self.assertEqual(json.loads(how["env"])["TunnelSecret"], coded)
        self.assertNotIn(coded, " ".join(how["args"]))
        db.ex("PRAGMA wal_checkpoint(TRUNCATE)")
        for f in config.DATA.rglob("*"):
            if f.is_file():
                for s in (secret, coded, KEY):
                    self.assertNotIn(s.encode(), f.read_bytes(), f)
        self.assertEqual(tunnel.FILE.stat().st_mode & 0o777, 0o600)

    def test_two_apps_use_one_tunnel(self):
        self.share()
        other = self.share(self.add("blog", 3002), "blog")
        self.assertEqual((len(Account.tunnels), len(Account.idps)), (1, 1))
        self.assertEqual(set(self.rules()), {"shop.example.com", "blog.example.com"})
        links.turn_off(other["id"])
        self.assertEqual(set(self.rules()), {"shop.example.com"})

    # ---------- what isn't allowed ----------

    def test_what_is_refused_at_once(self):
        def no(says, app=self.app, name="shop", emails=("a@b.co",)):
            with self.assertRaisesRegex(links.LinkError, says):
                links.share(app, name, list(emails) if isinstance(emails, tuple) else emails)
        no("no password", self.add("me", config.PORT))
        no("Start the app", self.add("off", 3009, status="stopped", desired="stopped"))
        no("no longer exists", 999)
        for name in ("", "a.b", "-a", "a-", "*", "a b", "x" * 64, "é"):
            no("letters, digits", name=name)
        no("at least one", emails=("", " "))
        for bad in ("everyone", "@example.com", "*@example.com", "a@*.com", "a@b", "a@b.co,c@d.co", 'a"@b.co'):
            no("isn't an email", emails=(bad,))
        no("50 people", emails=tuple(f"p{i}@b.co" for i in range(51)))
        no("isn't valid", emails="a@b.co")
        with mock.patch.object(tunnel, "program", return_value=None):
            no("brew install cloudflared")
        keychain.delete(cloudflare.KEY)
        no("Connect Nook to Cloudflare")
        self.assertEqual((Account.done, db.q("SELECT * FROM links")), ([], []))

    def test_nook_is_never_shared(self):
        row = self.share()
        db.update("apps", self.app, port=config.PORT)        # however that came to be
        tunnel.sync()
        self.assertEqual(self.rules(), {})
        db.update("apps", self.app, port=3001)
        links.turn_off(row["id"])

    def test_names_in_use_are_left_alone(self):
        Account.dns["mine"] = {"id": "mine", "type": "A", "name": "shop.example.com", "content": "192.0.2.1"}
        self.assertIn("already in use", self.share()["error"])
        self.assertEqual((list(Account.dns), Account.apps), (["mine"], {}))
        Account.dns.clear()
        for theirs in ({"domain": "shop.example.com/open"}, {"domain": "x.example.com", "destinations": [{"type": "public", "uri": "shop.example.com"}]}):
            Account.apps["theirs"] = {"id": "theirs", "name": "Mine", **theirs}
            self.assertIn("already has an application", self.share()["error"])
            self.assertEqual((list(Account.apps), Account.dns), (["theirs"], {}))
        self.assertTrue(all(m == "POST" for m, _, _ in Account.done) if Account.done else True)

    # ---------- when something goes wrong ----------

    def test_nothing_stays_behind(self):
        """Whatever step fails, everything before it is taken away again."""
        for part in ("identity_providers", "apps", "cfd_tunnel", "dns_records"):
            with self.subTest(part):
                Account.reset()
                db.ex("DELETE FROM settings WHERE name='tunnel'")
                Account.rule = lambda method, path, body, part=part: (403, "nope") if method == "POST" and path.endswith(part) else None
                row = self.share()
                self.assertEqual((row["state"], row["dns_id"], row["access_id"]), ("off", None, None))
                self.assertIn("Check that the key has", row["error"])
                self.nothing_left()
        Account.rule = None
        self.assertEqual(self.share()["state"], "on")        # and it can be tried again

    def test_an_answer_that_got_lost(self):
        """Cloudflare made it, but Nook never heard."""
        real = cloudflare.ask
        for part in ("apps", "dns_records"):
            with self.subTest(part):
                def ask(key, path, method="GET", body=None, part=part, **query):
                    out = real(key, path, method, body, **query)
                    if method == "POST" and path.endswith(part):
                        raise cloudflare.CloudflareError("Cloudflare can't be reached.")
                    return out
                with mock.patch.object(cloudflare, "ask", ask):
                    self.assertIn("can't be reached", self.share()["error"])
                self.nothing_left()

    def test_a_link_that_does_not_ask(self):
        for status, says in ((200, "without asking for an email"), (302, r"answer was 302"), (403, "answer was 403")):
            with self.subTest(status):
                Account.outside = status
                row = self.share()
                self.assertEqual(row["state"], "off")
                self.assertRegex(row["error"], says)
                self.nothing_left()
        with mock.patch.object(config, "OUTSIDE", "http://127.0.0.1:1"):
            self.assertIn("couldn't reach Cloudflare to test shop.example.com", self.share()["error"])
        self.nothing_left()

    def test_a_check_that_is_not_what_nook_asked_for(self):
        wide = {"id": "x", "aud": "a", "domain": "shop.example.com", "policies": [{"decision": "allow", "include": [{"email": {"email": "sam@example.com"}}]}]}
        row = {"host": "shop.example.com"}
        self.assertTrue(links._strict(wide, row, ["sam@example.com"]))
        for change in ({"aud": ""}, {"domain": "example.com"}, {"policies": []}, {"policies": None}, {"policies": wide["policies"] + [{"decision": "bypass", "include": [{"everyone": {}}]}]},
                       {"policies": [{"decision": "bypass", "include": wide["policies"][0]["include"]}]}, {"policies": [{"decision": "allow", "include": wide["policies"][0]["include"] + [{"everyone": {}}]}]}):
            self.assertFalse(links._strict({**wide, **change}, row, ["sam@example.com"]), change)
        with mock.patch.object(links, "_strict", return_value=False):
            self.assertIn("nothing was put online", self.share()["error"])
        self.nothing_left()
        self.assertFalse([p for _, p, _ in Account.done if "dns_records" in p])

    def test_cloudflared_that_does_not_run(self):
        self.broken.touch()
        real = tunnel.wait
        with mock.patch.object(tunnel, "wait", lambda _, still: real(0.5, still)):
            self.assertIn("couldn't connect this Mac", self.share()["error"])
        self.nothing_left()

    # ---------- turning off, whatever else is happening ----------

    def test_off_without_internet(self):
        row = self.share()
        with mock.patch.object(config, "CLOUDFLARE", "http://127.0.0.1:1"):
            self.assertEqual(links.turn_off(row["id"]), {"left": True})
            self.assertEqual(self.rules(), {})                              # nobody gets through
            self.assertIsNone(tunnel._now["p"])
            now, = links.info()["links"]
            self.assertTrue(now["left"])
            self.assertIn("couldn't remove everything", now["error"])
            with self.assertRaisesRegex(links.LinkError, "still has to remove"):
                links.share(self.app, "shop", ["a@b.co"])
            with self.assertRaisesRegex(links.LinkError, "Turn off your public links"):
                server.disconnect_cloudflare()
        self.assertEqual(links.turn_off(row["id"]), {"left": False})
        self.nothing_left()

    def test_the_check_stays_if_the_address_does(self):
        row = self.share()
        Account.rule = lambda method, path, body: (500, "no") if method == "DELETE" and "dns_records" in path else None
        self.assertEqual(links.turn_off(row["id"]), {"left": True})
        self.assertEqual((len(Account.dns), len(Account.apps)), (1, 1))
        Account.rule = None
        links.turn_off(row["id"])
        self.nothing_left()

    def test_deleted_at_cloudflare_by_hand(self):
        row = self.share()
        Account.dns.clear()
        Account.apps.clear()
        self.assertEqual(links.turn_off(row["id"]), {"left": False})
        self.assertEqual(links.info()["links"], [])

    def test_off_while_it_is_turning_on(self):
        for part in ("apps", "cfd_tunnel", "dns_records"):
            with self.subTest(part):
                reached, go = threading.Event(), threading.Event()

                def rule(method, path, body, part=part):
                    if method == "POST" and path.endswith(part):
                        reached.set()
                        go.wait(5)
                db.ex("DELETE FROM settings WHERE name='tunnel'")
                Account.rule = rule
                id_ = links.share(self.app, "shop", ["a@b.co"])["id"]
                self.assertTrue(reached.wait(5))
                links.turn_off(id_)
                go.set()
                self.quiet()
                self.nothing_left()
                self.assertEqual(links.info()["links"], [])
                Account.rule = None

    def test_removing_the_app(self):
        self.share()
        with mock.patch.object(deploy, "delete_app", side_effect=lambda id_: self.assertEqual(self.rules(), {})) as gone:     # cut off before its port is free
            server.remove_app(self.app)
        gone.assert_called_once()
        self.until(lambda: not links.info()["links"])
        self.nothing_left()

    def test_a_stopped_app_and_a_new_port(self):
        self.share()
        db.update("apps", self.app, desired="stopped", status="stopped")
        tunnel.sync()
        self.assertEqual(self.rules(), {})        # something else could take its port
        db.update("apps", self.app, desired="running", status="running", port=3055)
        tunnel.sync()
        self.assertEqual(self.rules()["shop.example.com"]["service"], "http://127.0.0.1:3055")

    # ---------- turning off by itself ----------

    def test_time_that_is_over(self):
        row = self.share()
        self.assertAlmostEqual(row["until"], time.time() + 24 * 3600, delta=20)          # a day, unless asked otherwise
        db.update("links", row["id"], until=time.time() - 1)
        tunnel.sync()
        self.assertEqual(self.rules(), {})                      # closed by the tunnel itself, whatever else happens
        linkwatch.look()
        self.until(lambda: not links.info()["links"])
        self.nothing_left()
        self.assertEqual(self.told, [("shop.example.com is off", "Its 24 hours are over. Share the app again if you still need it.")])

    def test_time_that_is_over_without_internet(self):
        row = self.share()
        db.update("links", row["id"], until=time.time() - 1)
        with mock.patch.object(config, "CLOUDFLARE", "http://127.0.0.1:1"):
            linkwatch.look()
            self.quiet()
            self.until(lambda: links.info()["links"][0]["left"])
            self.assertEqual(self.rules(), {})
            self.assertEqual(list(linkwatch.attention()), [])   # not worth a line before a second try
            self.pass_time(130)
            now, = linkwatch.attention()
            self.assertEqual((now["tone"], now["text"]), ("warn", "shop.example.com is off, but not removed at Cloudflare yet"))
        self.pass_time(130)                                     # it is finished without being asked
        self.assertEqual(links.info()["links"], [])
        self.nothing_left()

    def test_why_it_failed_stays(self):
        """What is left is removed later, but the reason must still be there to read."""
        Account.outside = 403
        Account.rule = lambda method, path, body: (500, "no") if method == "DELETE" else None
        self.assertIn("answer was 403", self.share()["error"])
        linkwatch.look()
        Account.rule = None
        self.pass_time(130)
        self.nothing_left()
        now, = links.info()["links"]
        self.assertTrue(now["error"].startswith("Strangers didn't get") and links.LEFT not in now["error"] and not now["left"], now)

    def test_more_time(self):
        row = self.share()
        server.change_link(row["id"], {"hours": 1})
        self.assertAlmostEqual(links.info()["links"][0]["until"], time.time() + 3600, delta=20)
        db.update("links", row["id"], until=time.time() - 1)
        server.change_link(row["id"], {"hours": None})           # just in time
        linkwatch.look()
        now, = links.info()["links"]
        self.assertEqual((now["state"], now["until"], now["hours"]), ("on", None, None))
        self.assertEqual(set(self.rules()), {"shop.example.com"})
        for bad in (0, -1, 2, "24", True, 1.0, 9999):
            with self.assertRaisesRegex(links.LinkError, "isn't valid"):
                links.keep_on(row["id"], bad)
            with self.assertRaisesRegex(links.LinkError, "isn't valid"):
                links.share(self.app, "x", ["a@b.co"], bad)
        links.turn_off(row["id"])
        with self.assertRaises(links.LinkError):
            links.keep_on(row["id"], 24)

    # ---------- saying so when it doesn't work ----------

    def pass_time(self, seconds, step=30):
        for _ in range(0, seconds, step):
            self.clock += step
            linkwatch.look()

    def trouble(self):
        return links.info()["links"][0]["trouble"]

    def test_a_connection_that_drops(self):
        self.share()
        linkwatch.look()
        with mock.patch.object(tunnel, "connected", return_value=False):
            self.pass_time(120)
            self.assertEqual((self.told, self.trouble()), ([], None))                        # a hiccup is no news
            self.pass_time(30)
            self.assertEqual(self.told, [("Problem with shop.example.com", "This Mac isn't connected to Cloudflare. Check its internet connection.")])
            self.assertEqual([i["text"] for i in linkwatch.attention()], ["Problem with shop.example.com"])
            self.pass_time(300)
            self.assertEqual(len(self.told), 1)                                              # said once
        self.pass_time(30)
        self.assertEqual(self.told[1], ("shop.example.com works again", "The problem lasted 8 minutes."))
        self.assertIsNone(self.trouble())
        last = links.info()["links"][0]["last"]
        self.assertEqual((last["to"] - last["from"], last["why"][:23]), (450, "This Mac isn't connecte"))
        self.assertEqual(list(linkwatch.attention()), [])

    def test_a_mac_that_slept(self):
        """No notification each morning, but the page says so."""
        self.share()
        linkwatch.look()
        self.clock += 8 * 3600
        with mock.patch.object(tunnel, "connected", return_value=False):
            linkwatch.look()                                    # it needs a moment to connect again
        self.pass_time(30)
        self.assertEqual(self.told, [])
        last = links.info()["links"][0]["last"]
        self.assertEqual((round(last["to"] - last["from"], -2), last["why"]), (8 * 3600, "This Mac was asleep."))

    def test_changed_at_cloudflare(self):
        everyone = {"decision": "allow", "include": [{"everyone": {}}]}

        def widen():
            next(iter(Account.apps.values()))["policies"].append(everyone)
        for what, says in ((Account.dns.clear, "address is gone"), (Account.apps.clear, "email check is gone"), (widen, "email check was changed")):
            with self.subTest(says):
                self.told.clear()
                row = self.share()
                linkwatch.look()
                self.assertIsNone(self.trouble())
                what()
                self.pass_time(480)
                self.assertIn(says, self.trouble())
                self.assertEqual(len(self.told), 1)
                links.turn_off(row["id"])
                Account.dns.clear()
                Account.apps.clear()

    def test_what_cannot_be_found_out_is_no_problem(self):
        self.share()
        with mock.patch.object(config, "CLOUDFLARE", "http://127.0.0.1:1"), mock.patch.object(config, "OUTSIDE", "http://127.0.0.1:1"):
            self.pass_time(900)
        self.assertEqual((self.told, self.trouble()), ([], None))

    def test_a_link_that_stops_asking(self):
        self.share()
        linkwatch.look()
        Account.outside = 200
        self.pass_time(300)
        self.assertEqual(self.rules(), {})                      # not after two minutes: at once
        self.until(lambda: not links.info()["links"][0]["left"])
        self.nothing_left()
        self.assertIn("without asking for an email", links.info()["links"][0]["error"])
        self.assertEqual(self.told, [("Nook turned off shop.example.com", "It opened without asking for an email.")])

    def test_several_at_once(self):
        self.share()
        self.share(self.add("blog", 3002), "blog")
        linkwatch.look()
        with mock.patch.object(tunnel, "connected", return_value=False):
            self.pass_time(180)
        self.pass_time(30)
        self.assertEqual([t for t, _ in self.told], ["Problem with 2 public links", "2 public links work again"])

    def test_an_app_that_is_stopped_or_down(self):
        self.share()
        db.ex("INSERT INTO watch(key,state,since) VALUES(?,'down',0)", f"app:{self.app}")
        self.addCleanup(db.ex, "DELETE FROM watch")
        self.assertTrue(links.info()["links"][0]["down"])
        db.update("apps", self.app, desired="stopped", status="stopped")
        tunnel.sync()
        self.pass_time(600)
        self.assertEqual(self.told, [])                         # you stopped it yourself

    def test_a_key_that_ends(self):
        cf, day = monitor.setting("cloudflare", None), 86400
        for expires, problem, says in ((None, None, None), (40 * day, None, None), (5 * day, None, "stops working soon"), (-day, None, "has expired"), (None, "x", "needs your attention")):
            at = expires and time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + expires))
            monitor.set_setting("cloudflare", {**cf, "expires": at, "problem": problem})
            self.assertEqual(says in (cloudflare.ending() or "") if says else cloudflare.ending() is None, True, (expires, cloudflare.ending()))
        self.assertEqual(list(linkwatch.attention()), [])       # nobody needs it now
        db.ex("INSERT INTO links(app_id,app,repo,host,emails,state,zone,account,team,created) VALUES(1,'a','r','h','[]','on','z','a','t',0)")
        self.assertEqual([i["key"] for i in linkwatch.attention()], ["cloudflare"])

    # ---------- who can open it ----------

    def test_changing_who_can_open_it(self):
        row = self.share(emails=["sam@example.com", "ann@example.com"])
        Account.done.clear()
        links.let_in(row["id"], ["sam@example.com", "ann@example.com", "new@example.com"])
        self.assertEqual([m for m, _, _ in Account.done], ["PUT"])
        links.let_in(row["id"], ["new@example.com"])
        self.assertTrue(Account.done[-1][1].endswith("/revoke_tokens"))        # those who left are signed out
        check, = Account.apps.values()
        self.assertEqual(check["policies"][0]["include"], [{"email": {"email": "new@example.com"}}])
        self.assertEqual(links.info()["links"][0]["emails"], ["new@example.com"])
        with self.assertRaisesRegex(links.LinkError, "at least one"):
            links.let_in(row["id"], [])
        Account.rule = lambda method, path, body: (500, "no") if method == "PUT" else None
        with self.assertRaises(cloudflare.CloudflareError):
            links.let_in(row["id"], ["sam@example.com"])
        self.assertEqual(links.info()["links"][0]["emails"], ["new@example.com"])

    # ---------- Nook itself stopping and starting ----------

    def test_stopping_and_starting_nook(self):
        self.share()
        pid = tunnel._now["p"].pid
        tunnel.shutdown()
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        links.start()
        self.until(tunnel.connected, "the tunnel")
        self.assertEqual(set(self.rules()), {"shop.example.com"})
        os.killpg(tunnel._now["p"].pid, signal.SIGKILL)        # it is started again by itself
        self.until(lambda: tunnel._now["p"] and tunnel._now["p"].pid != pid and tunnel.connected(), "the tunnel to come back")

    def test_nook_that_was_force_quit(self):
        row = self.share()
        old = tunnel._now["p"]
        tunnel._now.update(p=None, text=None, port=None)
        db.update("links", row["id"], state="starting")
        links.start()
        old.wait(5)                                            # the one left running is gone
        self.until(lambda: not links.info()["links"][0]["left"])
        self.assertIn("Nook closed", links.info()["links"][0]["error"])
        self.nothing_left()

    def test_restored_on_another_mac(self):
        self.share()
        tunnel._halt()
        keychain.delete(tunnel.SECRET)
        tunnel.sync()
        self.assertIsNone(tunnel._now["p"])
        self.assertIn("isn't in this Mac's Keychain", links.info()["tunnel"]["error"])

    def test_disconnecting(self):
        row = self.share()
        with self.assertRaisesRegex(links.LinkError, "Turn off your public links"):
            server.disconnect_cloudflare()
        links.turn_off(row["id"])
        server.disconnect_cloudflare()
        self.assertEqual(Account.tunnels, {})
        self.assertIsNone(keychain.read(tunnel.SECRET))
        self.assertIsNone(monitor.setting("tunnel", None))
        self.assertEqual(self.share_error(), "Connect Nook to Cloudflare first, under Public links.")

    def share_error(self):
        with self.assertRaises(links.LinkError) as e:
            links.share(self.app, "shop", ["a@b.co"])
        return str(e.exception)


class Outside(unittest.TestCase):
    """Asking the domain's own name servers, against one that answers what the test wants."""

    def setUp(self):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.bind(("127.0.0.1", 0))
        self.addCleanup(self.s.close)
        p = mock.patch.object(outside, "PORT", self.s.getsockname()[1])
        p.start()
        self.addCleanup(p.stop)

    def ask(self, make):
        def once():
            q, who = self.s.recvfrom(512)
            self.asked = q
            self.s.sendto(make(q), who)
        t = threading.Thread(target=once)
        t.start()
        try:
            return outside.look_up("shop.example.com", ["127.0.0.1"])
        finally:
            t.join(5)

    def reply(self, flags, *records):
        return lambda q: q[:2] + struct.pack(">HHHHH", flags, 1, len(records), 0, 0) + q[12:] + b"".join(b"\xc0\x0c" + struct.pack(">HHIH", kind, 1, 300, len(d)) + d for kind, d in records)

    def test_live(self):
        alias = (5, b"\x01x\xc0\x11")
        self.assertEqual(self.ask(self.reply(0x8400, alias, (1, bytes([104, 16, 0, 1])), (1, bytes([104, 16, 0, 2])))), ["104.16.0.1", "104.16.0.2"])
        self.assertIn(b"\x04shop\x07example\x03com\x00\x00\x01\x00\x01", self.asked)

    def test_not_live_yet(self):
        self.assertEqual(self.ask(self.reply(0x8403)), [])

    def test_no_use(self):
        self.assertIsNone(self.ask(self.reply(0x8405)))                                          # refused
        self.assertIsNone(self.ask(self.reply(0x8183)))                                          # a router that answers in its place, from memory
        self.assertIsNone(self.ask(lambda q: b"\0\0" if q[:2] != b"\0\0" else b"\1\1"))          # cut short
        self.assertIsNone(self.ask(lambda q: bytes([q[0] ^ 1]) + self.reply(0x8400)(q)[1:]))     # meant for someone else
        self.assertIsNone(outside.look_up("shop.example.com", []))

    def test_ready_only_when_the_name_is_live(self):
        """Else the first browser to look would make its network remember that it doesn't exist."""
        sign_in = (302, f"https://{TEAM}/cdn-cgi/access/login")
        for found, said in (([[], [], ["192.0.2.1"]], None), ([None] * 99, None), ([[]] * 99, "didn't go live")):
            new, asked = iter(found), []

            def look_up(name, servers):
                asked.append(name)
                return next(new) if name == "h.example.com" or found[0] is None else []
            with self.subTest(str(found[:3])), mock.patch.object(config, "OUTSIDE", None), mock.patch.object(outside, "look_up", look_up), \
                    mock.patch.object(outside, "visit", return_value=sign_in), mock.patch.dict(links.TEST, {"for": 0.5, "every": 0.02, "settle": 0.2}):
                began = time.time()
                if said:
                    with self.assertRaisesRegex(links.LinkError, said):
                        links._test(0, "h.example.com", TEAM, ["ns"])
                else:
                    links._test(0, "h.example.com", TEAM, ["ns"])
                if found[0] is None:
                    self.assertGreater(time.time() - began, 0.2)       # nobody to ask, so it waits a while
                    self.assertEqual(set(asked), {"example.com"})      # a router would remember that the new name doesn't exist
                elif not said:
                    self.assertEqual(asked.count("h.example.com"), 3)

    def test_its_name_is_never_looked_up(self):
        names = []

        def find(name, *_):
            names.append(name)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 1))]
        with mock.patch.object(config, "OUTSIDE", None), mock.patch.object(socket, "getaddrinfo", find), mock.patch.object(socket, "create_connection", side_effect=OSError) as to:
            self.assertIsNone(outside.visit("shop.example.com", TEAM))
        self.assertEqual((names, to.call_args.args[0][0]), ([TEAM], "127.0.0.1"))


@unittest.skipUnless(shutil.which("cloudflared"), "cloudflared isn't installed")
class RealCloudflared(unittest.TestCase):
    def test_it_understands_the_file(self):
        import subprocess
        config.ensure_dirs()
        db.init()
        monitor.set_setting("tunnel", {"id": "6ff42ae2-765d-4adf-8112-31c55c1551ef", "account": "acc"})
        self.addCleanup(db.ex, "DELETE FROM settings")
        with mock.patch.object(tunnel, "shared", return_value=[("shop.example.com", 3001, TEAM, "a" * 64)]), tempfile.NamedTemporaryFile("w", suffix=".yml") as f:
            f.write(tunnel._wanted())
            f.flush()
            for args, says in ((("validate",), "OK"), (("rule", "https://shop.example.com/x"), "http://127.0.0.1:3001"), (("rule", "https://other.example.com/"), "http_status:404")):
                p = subprocess.run([shutil.which("cloudflared"), "tunnel", "--config", f.name, "ingress", *args], capture_output=True, text=True, timeout=30)
                self.assertIn(says, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
