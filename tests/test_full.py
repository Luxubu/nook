"""Full backups and restoring them, with a real server, real git and a real PostgreSQL."""
import json
import os
import sqlite3
import subprocess
import time
import unittest
from pathlib import Path

from tests import test_server as base
from tests.test_server import APP, APP2, HAS_DOCKER, PORT, api, wait

PASSWORD = "a long enough password"


class Full(base.Harness):
    def setup_backups(self, folder="drive", **more):
        self.folder = self.tmp / folder
        api("PATCH", "/full", {"auto": False, "folder": str(self.folder), "password": PASSWORD, **more})

    def done(self, secs=120, error=False):
        def look():
            try:
                j = api("GET", "/full")["job"]
            except OSError:
                return None
            return j and not j["busy"] and j
        j = wait(look, secs, "for the backup or restore")
        self.assertEqual(bool(j["error"]), error, j)
        return j

    def backup(self):
        api("POST", "/full/run")
        return self.done()["result"]

    def open(self, file):
        return api("POST", "/full/open", {"file": file, "password": PASSWORD})

    def restore(self, token, what, name=None, **more):
        api("POST", "/full/restore", {"token": token, "what": what, "name": name, **more})
        return self.done()["result"]

    def sha(self, repo, ref="refs/heads/main"):
        return subprocess.run(["git", "--git-dir", str(self.tmp / "data/repos" / f"{repo}.git"), "rev-parse", ref], capture_output=True, text=True).stdout.strip()

    def test_setting_up(self):
        for bad in ("", "relative/folder", str(self.tmp / "data/repos"), str(self.tmp / "data"), "/Volumes/Not There/Nook", "/System/nook"):
            self.assertEqual(api("PATCH", "/full", {"folder": bad}, ok=False)[0], 400, bad)
        self.assertEqual(api("PATCH", "/full", {"password": "short"}, ok=False)[0], 400)
        self.assertEqual(api("POST", "/full/run", ok=False)[0], 400)
        self.setup_backups(keep=2, every=7)
        i = api("GET", "/full")
        self.assertEqual((i["keep"], i["every"], i["password"], i["same_disk"], i["files"]), (2, 7, True, True, []))
        self.assertNotIn("salt", json.dumps(i))
        for bad in (str(self.tmp), str(self.folder / "x.nookbackup")):
            self.assertEqual(api("POST", "/full/open", {"file": bad, "password": PASSWORD}, ok=False)[0], 400)
        self.assertEqual(api("POST", "/full/restore", {"token": "made up", "what": "all"}, ok=False)[0], 400)
        # Only the newest stay, and files Nook didn't make are left alone.
        (self.folder / "Nook 2001-01-01 00-00-00.nookbackup").write_text("from elsewhere")
        first = self.backup()["file"]
        for _ in range(2):
            time.sleep(1.1)
            last = self.backup()["file"]
        names = sorted(os.listdir(self.folder))
        self.assertEqual(len(names), 3, names)
        self.assertNotIn(os.path.basename(first), names)
        self.assertIn("Nook 2001-01-01 00-00-00.nookbackup", names)
        # Incomplete ones never push out the last complete one.
        api("PATCH", "/full", {"database": "not-here", "on": True})
        for _ in range(3):
            time.sleep(1.1)
            if HAS_DOCKER:
                self.assertEqual(len(self.backup()["problems"]), 1)
        self.assertTrue(os.path.exists(last))
        self.assertLessEqual(len(os.listdir(self.folder)), 4)
        self.assertEqual(os.stat(last).st_mode & 0o777, 0o600)
        api("POST", "/full/show", {"file": last})
        self.assertIn(last, (self.tmp / "opened").read_text())
        self.assertEqual(api("POST", "/full/show", {"file": "/etc/passwd"}, ok=False)[0], 404)
        # A folder that can't be written to: said once, not at every look
        self.folder.chmod(0o500)
        try:
            api("POST", "/full/run")
            self.assertIn("macOS doesn't let Nook", self.done(error=True)["error"])
        finally:
            self.folder.chmod(0o700)
        self.assertEqual(api("GET", "/full")["last"]["status"], "failed")

    def test_by_itself(self):
        self.setup_backups(auto=True)
        wait(lambda: api("GET", "/full")["files"], 30, "for a backup by itself")
        self.done()
        time.sleep(3)
        self.assertEqual(len(api("GET", "/full")["files"]), 1)    # not again until tomorrow
        db = sqlite3.connect(self.tmp / "data/nook.db", timeout=10)
        db.execute("UPDATE full_backups SET at=at-8*86400")
        db.commit()
        db.close()
        wait(lambda: len(api("GET", "/full")["files"]) == 2, 30, "for the next one")
        self.done()
        # turned off, and old: a reminder, once
        api("PATCH", "/full", {"auto": False})
        db = sqlite3.connect(self.tmp / "data/nook.db", timeout=10)
        db.execute("UPDATE full_backups SET at=at-9*86400")
        db.commit()
        db.close()
        notes = lambda: (self.tmp / "notes").read_text().count("Your last backup is old") if (self.tmp / "notes").exists() else 0  # noqa: E731
        wait(notes, 15, "for the reminder")
        time.sleep(3)
        self.assertEqual(notes(), 1)

    def test_repos_and_everything(self):
        d = self.make("code", {"a.txt": "one\n", ".nook/workflows/w.yml": "on: push\njobs:\n  t:\n    runs-on: mac\n    steps:\n      - run: echo \"hello\"\n"})
        self.finished("code", 1)
        self.git("tag", "v1", cwd=d)
        self.git("push", "-q", "origin", "v1", "main:side", cwd=d)
        api("PUT", "/repos/code/secrets", {"name": "TOKEN", "value": "very secret words"})
        api("POST", "/repos", {"name": "empty"})
        self.make("lost", {"b.txt": "two\n"}, mac=False)
        self.finished("code", 2)
        one = self.sha("code")
        self.setup_backups()
        r = self.backup()
        self.assertEqual((r["repos"], r["problems"]), (3, []))
        raw = Path(r["file"]).read_bytes()
        for text in (b"very secret words", b"a.txt", b"lost"):
            self.assertNotIn(text, raw)
        self.assertEqual(api("POST", "/full/open", {"file": r["file"], "password": "not the password"}, ok=False), (400, '{"error":"That password doesn\'t open this backup."}'))
        # one that was damaged on the drive
        bad = self.folder / "damaged.nookbackup"
        spot = len(raw) // 2
        bad.write_bytes(raw[:spot] + bytes([raw[spot] ^ 1]) + raw[spot + 1:])
        code, text = api("POST", "/full/open", {"file": str(bad), "password": PASSWORD}, ok=False)
        self.assertEqual(code, 400)
        self.assertIn("damaged", text)
        bad.unlink()

        self.push(d, {"a.txt": "later\n"})
        self.finished("code", 3)
        api("DELETE", "/repos/lost")
        o = self.open(r["file"])
        self.assertEqual({x["name"]: (x["here"], x["branches"], x["tags"]) for x in o["repos"]}, {"code": (True, 2, 1), "empty": (True, 0, 0), "lost": (False, 1, 0)})
        # One repo: under its own name if that is free, else next to the one that is there
        self.assertEqual(self.restore(o["token"], "repo", "lost")["repo"], "lost")
        self.assertEqual(api("GET", "/repos/lost/tree")["items"][0]["name"], "b.txt")
        self.assertEqual(self.restore(o["token"], "repo", "code")["repo"], "code-restored")
        self.assertEqual((self.sha("code-restored"), self.sha("code-restored", "refs/tags/v1")), (one, one))
        self.assertNotEqual(self.sha("code"), one)
        self.assertEqual([s["name"] for s in api("GET", "/repos/code-restored/secrets")["items"]], ["TOKEN"])
        self.assertFalse(api("GET", "/repos/code-restored")["allow_mac"])
        # Everything: exactly as it was, and what was here is kept
        api("POST", "/full/restore", {"token": o["token"], "what": "all", "data": True})

        def back():
            try:
                return api("GET", "/full")["restored"]
            except OSError:
                return None
        m = wait(back, 60, "for Nook to come back")
        self.assertEqual(m["problems"], [])
        self.assertNotIn("full", m)
        self.assertEqual(sorted(x["name"] for x in api("GET", "/overview")["repos"]), ["code", "empty", "lost"])
        self.assertEqual(self.sha("code"), one)
        self.assertEqual(len(api("GET", "/runs?repo=code")["runs"]), 2)
        self.assertIn("hello", self.logs(self.finished("code", 1)))
        self.assertTrue(api("GET", "/repos/code")["allow_mac"])
        self.assertTrue((self.tmp / "data" / os.path.basename(m["aside"]) / "repos/code-restored.git").is_dir())
        self.assertTrue(api("GET", "/full")["password"])
        # and it works: a push still starts the pipeline
        self.git("fetch", "-q", cwd=d)
        self.git("reset", "-q", "--hard", "origin/main", cwd=d)
        self.push(d, {"a.txt": "after\n"})
        self.assertEqual(self.finished("code", 3)["status"], "success")
        api("DELETE", "/full/restored")
        self.assertIsNone(api("GET", "/full")["restored"])
        time.sleep(1.1)
        self.assertEqual(self.backup()["problems"], [])
        # without the web page
        p = subprocess.run([base.sys.executable, "-c", "import getpass,sys; getpass.getpass=lambda _: sys.argv.pop(); from nookd import fullbackup as f; f.extract(*sys.argv[1:3])",
                            r["file"], str(self.tmp / "out"), PASSWORD], cwd=base.ROOT, capture_output=True, text=True, env={**os.environ, "NOOK_DATA": str(self.tmp / "none")})
        self.assertIn("all of them match", p.stdout, p.stderr)
        self.assertTrue((self.tmp / "out/nook/repos/code.git/HEAD").exists())

    @unittest.skipUnless(HAS_DOCKER, "needs Docker")
    def test_docker_databases(self):
        name = f"nook-test-db-{PORT}"

        def docker(*a, ok=True):
            p = subprocess.run(["docker", *a], capture_output=True, text=True)
            if ok:
                self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout.strip()

        def sql(text, db="shop", user="owner"):
            return docker("exec", name, "psql", "-XqAt", "-U", user, "-d", db, "-c", text)

        def clean():
            docker("rm", "-f", name, ok=False)
            docker("volume", "rm", "-f", name, ok=False)
        clean()
        self.addCleanup(clean)
        docker("run", "-d", "--name", name, "--label", f"nook.test={PORT}", "-e", "POSTGRES_USER=owner", "-e", "POSTGRES_PASSWORD=p w'\"$x", "-e", "POSTGRES_DB=shop",
               "-p", f"127.0.0.1:{APP2}:5432", "-v", f"{name}:/var/lib/postgresql/data", "--restart", "unless-stopped", "postgres:16", "postgres", "-c", "work_mem=5MB")
        wait(lambda: subprocess.run(["docker", "exec", name, "pg_isready", "-q", "-h", "127.0.0.1"], capture_output=True).returncode == 0, 60, "for PostgreSQL")
        sql("CREATE EXTENSION pg_trgm; CREATE TABLE t(id serial PRIMARY KEY, v text); INSERT INTO t(v) SELECT 'row ''' || g FROM generate_series(1,5000) g; CREATE ROLE app LOGIN PASSWORD 'app'; GRANT SELECT ON t TO app")
        sql("REVOKE ALL ON DATABASE shop FROM PUBLIC; GRANT CONNECT ON DATABASE shop TO app; ALTER DATABASE shop SET search_path TO public, extra; ALTER DATABASE shop SET statement_timeout TO '9s'")
        sql("CREATE DATABASE \"odd \"\"name\"")
        sql("CREATE TABLE z AS SELECT 7 AS n", 'odd "name')
        # an app that keeps files in a volume
        self.make("dock", {"Dockerfile": "FROM python:3.13-alpine\nWORKDIR /data\nCMD test -f f || echo first > f; exec python -m http.server 80\n",
                           ".nook/workflows/w.yml": f"on: push\njobs:\n  ship:\n    deploy: {{type: docker, port: {APP}, container-port: 80, volumes: [\"data:/data\"]}}\n"}, mac=False)
        self.assertEqual(self.finished("dock", 1, 300)["status"], "success")
        app = f"{self.prefix()}-app-1"
        self.setup_backups()
        r = self.backup()
        self.assertEqual((r["databases"], r["volumes"], r["problems"]), ([name], 1, []))
        self.assertNotIn("p w'", json.dumps(api("GET", "/full")))
        o = self.open(r["file"])
        self.assertNotIn("p w'", json.dumps(o))
        self.assertEqual(o["databases"][0]["databases"], ['odd "name', "shop"])

        # Damaged data comes back, even while something is connected, and the damaged copy is kept
        def right():
            self.assertEqual(sql("SELECT count(*), max(id) FROM t"), "5000|5000")
            self.assertEqual(sql("SELECT n FROM z", 'odd "name'), "7")
            self.assertEqual(sql("SHOW search_path"), "public, extra")
            self.assertEqual(sql("SHOW statement_timeout"), "9s")
            self.assertEqual(sql("SELECT count(*) FROM t", user="app"), "5000")
            self.assertEqual(sql("SELECT has_database_privilege('app','shop','CONNECT'), (SELECT datacl::text LIKE '%{=%' FROM pg_database WHERE datname='shop')"), "t|f")
            self.assertEqual(sql("INSERT INTO t(v) VALUES('n') RETURNING id"), "5001")
        sql("DELETE FROM t WHERE id > 10; ALTER ROLE app PASSWORD 'changed'")
        secret = sql("SELECT rolpassword FROM pg_authid WHERE rolname='app'")
        busy = subprocess.Popen(["docker", "exec", name, "psql", "-U", "owner", "-d", "shop", "-c", "SELECT pg_sleep(8)"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        kept = self.restore(o["token"], "database", name)["kept"]
        busy.wait()
        right()
        self.assertEqual(len(kept), 2)
        self.assertEqual(sql("SELECT count(*) FROM t", [k for k in kept if k.startswith("shop")][0]), "10")
        self.assertEqual(sql("SELECT rolpassword FROM pg_authid WHERE rolname='app'"), secret)
        # The set-aside copies aren't backed up again; one that is off is missed
        docker("stop", name)
        time.sleep(1.1)
        self.assertIn("wasn't running", self.backup()["problems"][0])
        self.assertEqual(self.restore(o["token"], "database", name)["database"], name)
        self.assertEqual(docker("inspect", "-f", "{{.State.Status}}", name), "exited")    # as it was
        # Gone altogether, with its volume: everything makes both again
        clean()
        docker("exec", app, "sh", "-c", "echo second > f")
        api("POST", "/full/restore", {"token": o["token"], "what": "all", "data": True})

        def back():
            try:
                return api("GET", "/full")["restored"]
            except OSError:
                return None
        m = wait(back, 120, "for Nook to come back")
        self.assertEqual(m["problems"], [])
        right()
        self.assertEqual(json.loads(docker("inspect", "-f", "{{json .HostConfig.PortBindings}}", name)), {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(APP2)}]})
        self.assertEqual(sql("SHOW work_mem"), "5MB")
        self.assertIn("PASSWORD=p w'\"$x", docker("inspect", "-f", "{{.Config.Env}}", name))
        wait(lambda: self.page(APP, "/f")[1] == "first\n", 60, "for the app and its files")
        self.assertIn("second", subprocess.run(["tar", "-xOf", next((self.tmp / "data" / os.path.basename(m["aside"]) / "volumes").iterdir()), "data/f"], capture_output=True, text=True).stdout)
        # On a new Mac the app's image is missing: say what to do
        image = docker("inspect", "-f", "{{.Config.Image}}", app)
        docker("rm", "-f", app)
        docker("rmi", "-f", image)
        api("POST", "/apps/1/start")
        wait(lambda: "Run its pipeline to make it again" in (api("GET", "/apps")["apps"][0]["note"] or ""), 30, "for the reason")


if __name__ == "__main__":
    unittest.main()
