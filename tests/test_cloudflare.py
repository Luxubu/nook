"""The connection to Cloudflare, against a pretend Cloudflare and a pretend Keychain."""
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from nookd import callers, cloudflare, config, db, keychain, monitor, server

KEY = "cfut_" + "a1B2" * 10
ONE = {"id": "z1", "name": "example.com", "account": {"id": "acc", "name": "Sam's account"}}
TWO = {"id": "z2", "name": "another.dev", "account": {"id": "acc", "name": "Sam's account"}}

# Acts like /usr/bin/security for the four things Nook asks of it, and writes down its arguments.
SECURITY = """#!{python} -I
import json, shlex, sys
store, seen = {store!r}, {seen!r}
with open(seen, "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
try:
    items = json.load(open(store))
except FileNotFoundError:
    items = {{}}
def do(args):
    o = dict(zip(args, args[1:]))
    item = o["-a"] + "|" + o["-s"]
    if args[0] == "add-generic-password":
        items[item] = o["-w"]
    elif item not in items:
        return 44
    elif args[0] == "delete-generic-password":
        del items[item]
    elif args[-1] == "-w":
        print(items[item])
    return 0
if sys.argv[1] == "-i":
    for line in sys.stdin:
        do(shlex.split(line))
    code = 0
else:
    code = do(sys.argv[1:])
json.dump(items, open(store, "w"))
sys.exit(code)
"""


class Pretend(BaseHTTPRequestHandler):
    """Answers like Cloudflare's API. `refuse` holds the ends of addresses the key may not see."""
    keys, zones, refuse, zero_trust, asked, broken = set(), [], set(), True, [], None

    def do_GET(self):
        path, query = urlsplit(self.path).path, parse_qs(urlsplit(self.path).query)
        me = type(self)
        me.asked.append((self.command, path))
        if me.broken:
            return self.say(me.broken, b"<html>Sorry</html>")
        if self.headers.get("Authorization", "").removeprefix("Bearer ") not in me.keys:
            return self.no(403, "Invalid access token")
        if any(path.endswith(r) for r in me.refuse):
            return self.no(403, "Authentication error")
        if path.endswith("/tokens/verify"):
            return self.yes({"id": "t", "status": "active", "expires_on": "2099-01-01T00:00:00Z"})
        if path == "/zones":
            n = int(query["page"][0])
            return self.yes(me.zones[n - 1:n], total_pages=len(me.zones))      # one on each page
        if "/access/" in path and not me.zero_trust:
            return self.no(403, "access.api.error.not_enabled: Access is not enabled.")
        self.yes({"auth_domain": "sam.cloudflareaccess.com"} if path.endswith("/organizations") else [])

    do_POST = do_PUT = do_PATCH = do_DELETE = do_GET

    def yes(self, result, **info):
        self.say(200, json.dumps({"success": True, "errors": [], "result": result, "result_info": info}).encode())

    def no(self, status, why):
        self.say(status, json.dumps({"success": False, "errors": [{"code": 1, "message": why}], "result": None}).encode())

    def say(self, status, body):
        self.send_response(status)
        if status == 302:
            self.send_header("Location", f"http://localhost:{self.server.server_port}/elsewhere")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Connection(unittest.TestCase):
    def setUp(self):
        config.ensure_dirs()
        db.init()
        db.ex("DELETE FROM settings")
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.store, self.seen = self.dir / "items", self.dir / "seen"
        tool = self.dir / "security"
        tool.write_text(SECURITY.format(python=sys.executable, store=str(self.store), seen=str(self.seen)))
        tool.chmod(0o755)
        for k, v in {"keys": {KEY}, "zones": [ONE], "refuse": set(), "zero_trust": True, "asked": [], "broken": None}.items():
            setattr(Pretend, k, v)
        web = ThreadingHTTPServer(("127.0.0.1", 0), Pretend)
        threading.Thread(target=web.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)
        for p in (mock.patch.object(config, "CLOUDFLARE", f"http://127.0.0.1:{web.server_port}"), mock.patch.object(config, "KEYCHAIN", None),
                  mock.patch.object(keychain, "TOOL", str(tool))):
            p.start()
            self.addCleanup(p.stop)

    def refused(self, says, key=KEY, zone=None):
        with self.assertRaisesRegex(cloudflare.CloudflareError, says) as e:
            cloudflare.connect(key, zone)
        self.assertNotIn(key, str(e.exception))
        self.assertEqual(cloudflare.info(), {"connected": False})
        self.assertIsNone(keychain.read("Cloudflare"))

    def test_connecting(self):
        now = cloudflare.connect(f"  Bearer {KEY}\n")
        self.assertEqual((now["connected"], now["key"], now["domain"], now["account"], now["team"], now["problem"]),
                         (True, True, "example.com", "Sam's account", "sam.cloudflareaccess.com", None))
        self.assertTrue(all(c["ok"] for c in now["checks"]))
        self.assertEqual(now["expires"], "2099-01-01T00:00:00Z")
        self.assertEqual({m for m, _ in Pretend.asked}, {"GET"})           # it only looks

    def test_the_key_is_only_in_the_keychain(self):
        now = cloudflare.connect(KEY)
        self.assertEqual(keychain.read("Cloudflare"), KEY)
        self.assertNotIn(KEY, json.dumps(now))
        self.assertNotIn(KEY, self.seen.read_text())                       # other programs can see a program's arguments
        db.ex("PRAGMA wal_checkpoint(TRUNCATE)")
        for f in config.DATA.rglob("*"):
            if f.is_file():
                self.assertNotIn(KEY.encode(), f.read_bytes(), f)

    def test_two_nooks_have_their_own(self):
        cloudflare.connect(KEY)
        with mock.patch.object(config, "PREFIX", "nook-other"):
            self.assertIsNone(keychain.read("Cloudflare"))
            keychain.delete("Cloudflare")
        self.assertEqual(keychain.read("Cloudflare"), KEY)

    def test_choosing_a_domain(self):
        Pretend.zones = [ONE, TWO]
        out = cloudflare.connect(KEY)
        self.assertEqual([z["name"] for z in out["choose"]], ["another.dev", "example.com"])     # from both pages
        self.assertEqual(cloudflare.info(), {"connected": False})
        self.assertIsNone(keychain.read("Cloudflare"))
        self.refused("can't see that domain", zone="z9")
        self.assertEqual(cloudflare.connect(KEY, "z1")["domain"], "example.com")

    def test_keys_that_do_not_work(self):
        self.refused("doesn't accept this key", "cfut_" + "x" * 40)
        self.refused("Global API Key", "cfk_" + "x" * 40)
        self.refused("Global API Key", "0123456789abcdef0123456789abcdef01234")
        for odd in ("short", 'x" -w "' + "y" * 30, "x" * 20 + "\ny", "é" * 30):
            self.refused("doesn't look like", odd)
        Pretend.refuse = {"/zones"}
        self.refused("Zone: Read")
        Pretend.refuse, Pretend.zones = set(), []
        self.refused("can't see a domain")

    def test_missing_permissions(self):
        Pretend.refuse = {"/cfd_tunnel"}
        self.refused("missing a permission: Account: Cloudflare Tunnel: Edit")
        Pretend.refuse = {"/dns_records", "/apps"}
        self.refused("some permissions: Account: Access: Apps and Policies: Edit; Zone: DNS: Edit")
        Pretend.refuse, Pretend.zero_trust = set(), False
        self.refused("Zero Trust isn't set up")

    def test_a_key_of_an_account(self):
        Pretend.keys, Pretend.refuse = {"cfat_" + "a" * 40}, {"/user/tokens/verify"}
        self.assertEqual(cloudflare.connect("cfat_" + "a" * 40)["expires"], "2099-01-01T00:00:00Z")

    def test_checking_again(self):
        cloudflare.connect(KEY)
        Pretend.refuse = {"/dns_records"}
        now = cloudflare.check()
        self.assertIn("Zone: DNS: Edit", now["problem"])
        self.assertEqual([c["id"] for c in now["checks"] if not c["ok"]], ["dns"])
        Pretend.refuse = set()
        self.assertIsNone(cloudflare.check()["problem"])
        Pretend.zones = [TWO]
        self.assertIn("can't see example.com any more", cloudflare.check()["problem"])
        Pretend.keys = set()
        now = cloudflare.check()
        self.assertIn("doesn't accept this key", now["problem"])
        self.assertEqual(now["checks"], [])                                # no old ticks next to it
        self.assertEqual(keychain.read("Cloudflare"), KEY)                 # nothing is thrown away

    def test_cloudflare_away(self):
        for broken, says in ((502, "having trouble"), (200, "having trouble"), (302, "having trouble"), (429, "five minutes")):
            Pretend.broken = broken
            self.refused(says)
        self.assertNotIn("/elsewhere", [p for _, p in Pretend.asked])      # the key isn't taken to another address
        Pretend.broken = None
        before = cloudflare.connect(KEY)
        with mock.patch.object(config, "CLOUDFLARE", "http://127.0.0.1:1"), self.assertRaisesRegex(cloudflare.CloudflareError, "can't be reached"):
            cloudflare.check()
        self.assertEqual(cloudflare.info(), before)                        # being offline says nothing about the key

    def test_restored_on_another_mac(self):
        cloudflare.connect(KEY)
        self.store.unlink()
        now = cloudflare.check()
        self.assertEqual((now["connected"], now["key"], now["domain"]), (True, False, "example.com"))
        self.assertTrue(cloudflare.connect(KEY)["key"])

    def test_disconnecting(self):
        cloudflare.connect(KEY)
        cloudflare.disconnect()
        self.assertEqual(cloudflare.info(), {"connected": False})
        self.assertIsNone(keychain.read("Cloudflare"))
        self.assertIsNone(monitor.setting("cloudflare", None))
        cloudflare.disconnect()                                            # twice does no harm
        with self.assertRaisesRegex(cloudflare.CloudflareError, "isn't connected"):
            cloudflare.check()

    def test_a_keychain_that_does_not_keep_it(self):
        tool = Path(keychain.TOOL)
        tool.write_text(f"#!{sys.executable} -I\nimport sys\nsys.exit(0 if sys.argv[1] == '-i' else 44)\n")
        with self.assertRaisesRegex(keychain.KeychainError, "didn't keep the key"):
            cloudflare.connect(KEY)
        self.assertEqual(cloudflare.info(), {"connected": False})
        tool.write_text(f"#!{sys.executable} -I\nimport sys\nsys.exit(36)\n")
        with self.assertRaisesRegex(keychain.KeychainError, "couldn't remove"):
            cloudflare.disconnect()
        with mock.patch.object(keychain, "TOOL", str(self.dir / "none")), self.assertRaisesRegex(keychain.KeychainError, "there is none here"):
            cloudflare.connect(KEY)

    def test_the_pretend_keychain_of_the_browser_tests(self):
        with mock.patch.object(config, "KEYCHAIN", str(self.dir / "file")):
            keychain.save("Cloudflare", KEY)
            self.assertEqual(stat.S_IMODE(os.stat(config.KEYCHAIN).st_mode), 0o600)
            self.assertTrue(keychain.has("Cloudflare"))
            keychain.delete("Cloudflare")
            self.assertFalse(keychain.has("Cloudflare"))

    def test_containers_cannot_look(self):
        with mock.patch.object(callers, "from_container", return_value=True) as asked:
            self.assertEqual(self.status("/api/cloudflare"), 403)
            asked.assert_called_once()
        with mock.patch.object(callers, "from_container", return_value=None):      # better safe than sorry
            self.assertEqual(self.status("/api/cloudflare"), 403)
        with mock.patch.object(callers, "from_container", return_value=False):
            self.assertEqual(self.status("/api/cloudflare"), 200)

    def status(self, path):
        import asyncio
        sent = []

        async def send(m):
            sent.append(m)

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}
        scope = {"type": "http", "method": "GET", "path": path, "raw_path": path.encode(), "root_path": "", "scheme": "http", "query_string": b"", "http_version": "1.1",
                 "headers": [(b"host", f"localhost:{config.PORT}".encode())], "client": ("127.0.0.1", 5), "server": ("127.0.0.1", config.PORT)}
        asyncio.run(server.app(scope, receive, send))
        return sent[0]["status"]


if __name__ == "__main__":
    unittest.main()
