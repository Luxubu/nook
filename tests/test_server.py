"""End-to-end: a real server, real git, real Docker. Uses its own data folder and ports."""
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("NOOK_TEST_PORT", "4700"))
APP, APP2, APP3 = PORT + 1, PORT + 2, PORT + 3
URL = f"http://localhost:{PORT}"
HAS_DOCKER = shutil.which("docker") and subprocess.run(["docker", "info"], capture_output=True).returncode == 0


def quiet(tmp):
    """Look often, and write notifications to a file instead of showing them."""
    return {"NOOK_CHECK": "1", "NOOK_NOTIFY": str(tmp / "notes"), "NOOK_TEST": str(PORT),
            "NOOK_OPEN": str(tmp / "opened"), "NOOK_PROGRAMS": str(tmp / "programs"), "NOOK_TAILSCALE": str(tmp / "tailscale")}


def http(method, url, data=None, headers=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, body, {"X-Nook": "1", **(headers or {})}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def api(method, path, data=None, ok=True):
    code, text = http(method, f"{URL}/api{path}", data)
    if ok:
        assert code == 200, (method, path, code, text)
    return json.loads(text) if ok else (code, text)


def wait(fn, secs=90, what=""):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting {what}")


class Harness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="nook test ")).resolve()  # the space is on purpose
        cls.launch()

    @classmethod
    def launch(cls):
        cls.err = open(cls.tmp / "server.log", "a")
        cls.p = subprocess.Popen([sys.executable, "-m", "nookd"], cwd=ROOT, stdout=cls.err, stderr=cls.err,
                                 env={**os.environ, "NOOK_DATA": str(cls.tmp / "data"), "NOOK_PORT": str(PORT), **quiet(cls.tmp)})

        def up():
            try:
                return http("GET", URL + "/api/status")[0] == 200
            except OSError:
                return False
        try:
            wait(up, 20, "for the server")
        except AssertionError:
            cls.p.kill()     # nothing else would stop it: tearDownClass doesn't run after this
            cls.p.wait()
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            for r in api("GET", "/overview")["repos"]:
                api("DELETE", f"/repos/{r['name']}")
            if HAS_DOCKER:
                subprocess.run(["docker", "volume", "rm", "-f", f"{cls.prefix()}-1-data"], capture_output=True)
            cls.p.send_signal(signal.SIGTERM)
            cls.p.wait(20)
        finally:
            cls.p.kill()     # does nothing if it has already stopped
            cls.err.close()
        log = (cls.tmp / "server.log").read_text()
        shutil.rmtree(cls.tmp)
        assert "Traceback" not in log, log

    # --- helpers ---
    @classmethod
    def prefix(cls):
        return "nook-" + hashlib.sha1(str(cls.tmp / "data").encode()).hexdigest()[:6]

    def git(self, *args, cwd=None, ok=True):
        p = subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                           cwd=cwd, capture_output=True, text=True)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def make(self, name, files, branch="main", mac=True):
        api("POST", "/repos", {"name": name})
        if mac:
            api("PATCH", f"/repos/{name}", {"allow_mac": True})
        d = self.tmp / "clones" / name
        d.mkdir(parents=True)
        self.git("init", "-q", "-b", branch, cwd=d)
        self.git("remote", "add", "origin", f"{URL}/{name}.git", cwd=d)
        self.push(d, files, branch)
        return d

    def push(self, d, files, branch="main", msg="change"):
        for f, text in files.items():
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            (d / f).write_text(text)
        self.git("add", "-A", cwd=d)
        self.git("commit", "-qm", msg, cwd=d)
        self.git("push", "-q", "origin", branch, cwd=d)

    def finished(self, repo, number, secs=180):
        def look():
            r = [x for x in api("GET", f"/runs?repo={repo}")["runs"] if x["number"] == number]
            return r and r[0]["status"] not in ("queued", "running") and r[0]
        return api("GET", f"/runs/{wait(look, secs, f'for {repo} #{number}')['id']}")

    def logs(self, run):
        return "\n".join(api("GET", f"/steps/{s['id']}/log")["text"] for j in run["jobs"] for s in j["steps"])

    def page(self, port, path="/"):
        try:
            return http("GET", f"http://localhost:{port}{path}")
        except OSError:
            return 0, ""


class Server(Harness):
    def test_git_and_browsing(self):
        d = self.make("code", {"src/a b.py": "x = '<b>'\n", "README.md": "# Hi\n", "é.txt": "ü\n"}, branch="master", mac=False)
        info = wait(lambda: (i := api("GET", "/repos/code")) and i["default_branch"] == "master" and i, 10)
        self.assertEqual(info["commits"], 1)
        self.assertIn("<h1>Hi</h1>", api("GET", "/repos/code/tree")["readme"]["html"])
        self.assertIn("é.txt", [i["name"] for i in api("GET", "/repos/code/tree")["items"]])
        f = api("GET", "/repos/code/file?path=src/a%20b.py")
        self.assertIn("&lt;b&gt;", f["lines"][0])
        # Large push (git switches to chunked upload above 1 MB)
        (d / "big.bin").write_bytes(os.urandom(5_000_000))
        self.push(d, {}, "master")
        self.git("clone", "-q", f"{URL}/code.git", str(self.tmp / "clones/again"))
        self.assertEqual((self.tmp / "clones/again/big.bin").stat().st_size, 5_000_000)
        # Edit in the browser, then a stale edit
        sha = api("GET", "/repos/code/tree")["sha"]
        edit = {"path": "src/a b.py", "content": "x = 2\n", "branch": "master", "expect": sha}
        new = api("POST", "/repos/code/files", edit)["sha"]
        self.assertEqual(api("POST", "/repos/code/files", {**edit, "content": "x = 3\n"}, ok=False)[0], 400)
        diff = api("GET", f"/repos/code/commit/{new}")["files"][0]
        self.assertEqual((diff["adds"], diff["dels"]), (1, 1))
        self.assertEqual(api("POST", "/repos/code/files", {"path": "../x", "content": "", "branch": "master"}, ok=False)[0], 400)
        self.assertEqual(api("POST", "/repos/code/files", {"path": ".git/config", "content": "", "branch": "master"}, ok=False)[0], 400)

    def test_import(self):
        src = self.tmp / "source"
        src.mkdir()
        self.git("init", "-q", "-b", "trunk", cwd=src)
        (src / "f").write_text("1")
        self.git("add", "-A", cwd=src)
        self.git("commit", "-qm", "one", cwd=src)
        api("POST", "/repos", {"name": "imported", "start": "import", "url": str(src)})
        info = wait(lambda: (i := api("GET", "/repos/imported"))["status"] == "ready" and i, 20)
        self.assertEqual(info["default_branch"], "trunk")
        api("POST", "/repos", {"name": "nope", "start": "import", "url": f"{URL}/missing.git"})
        self.assertTrue(wait(lambda: (i := api("GET", "/repos/nope"))["status"] == "failed" and i["error"], 20))

    def test_backup(self):
        far = self.tmp / "far copy.git"
        self.git("init", "-q", "--bare", "-b", "main", str(far))
        there = lambda: self.git("rev-parse", "-q", "--verify", "main", cwd=far, ok=False).stdout.strip()
        state = lambda: api("GET", "/repos/safe/backup")["backup"]
        d = self.make("safe", {"a": "1"}, mac=False)
        here = lambda: self.git("rev-parse", "HEAD", cwd=d).stdout.strip()
        self.assertIsNone(state())
        # Addresses that must be refused
        for bad in ("http://github.com/a/b.git", "https://me:pw@github.com/a/b.git", "ext::sh -c id", "--upload-pack=x", str(self.tmp / "data/repos/safe.git"), ""):
            self.assertEqual(api("PUT", "/repos/safe/backup", {"url": bad}, ok=False)[0], 400, bad)
        self.assertEqual(api("POST", "/repos/safe/backup", {}, ok=False)[0], 409)
        # Turning it on copies what is there, then every push follows
        api("PUT", "/repos/safe/backup", {"url": str(far)})
        wait(lambda: there() == here(), 20, "for the first backup")
        self.push(d, {"a": "2"})
        wait(lambda: there() == here() and state()["status"] == "ok" and not state()["behind"], 20, "for the next backup")
        # Edits in the browser too, but not other branches
        new = api("POST", "/repos/safe/files", {"path": "b", "content": "x", "branch": "main", "new": True})["sha"]
        wait(lambda: there() == new, 20, "for the browser edit")
        self.git("pull", "-q", "origin", "main", cwd=d)
        self.git("push", "-q", "origin", "main:other", cwd=d)
        time.sleep(1.5)
        self.assertEqual(self.git("branch", "--format=%(refname:short)", cwd=far).stdout.split(), ["main"])
        # Off: nothing is sent until asked
        api("PATCH", "/repos/safe/backup", {"auto": False})
        self.push(d, {"a": "3"})
        wait(lambda: state()["behind"], 10)
        time.sleep(1.5)
        self.assertEqual(there(), new)
        api("POST", "/repos/safe/backup", {})
        wait(lambda: there() == here(), 20, "for Back up now")
        api("PATCH", "/repos/safe/backup", {"auto": True})
        # Someone else's commits there are never overwritten
        other = self.tmp / "other"
        self.git("clone", "-q", str(far), str(other))
        (other / "z").write_text("z")
        self.git("add", "-A", cwd=other)
        self.git("commit", "-qm", "theirs", cwd=other)
        self.git("push", "-q", "origin", "main", cwd=other)
        theirs = there()
        self.push(d, {"a": "4"})
        wait(lambda: state()["status"] == "failed", 20, "for the refusal")
        self.assertIn("aren't in Nook", state()["error"])
        self.assertEqual(there(), theirs)
        self.assertEqual(api("GET", "/repos/safe")["backup"]["status"], "failed")
        # Merged: works again
        self.git("pull", "-q", "--no-rebase", "--no-edit", str(other), "main", cwd=d)
        self.git("push", "-q", "origin", "main", cwd=d)
        wait(lambda: there() == here() and state()["status"] == "ok", 20, "for the merge")
        # The place is gone, and a push made while Nook was closed is caught up
        far.rename(self.tmp / "away")
        self.push(d, {"a": "5"})
        wait(lambda: state()["status"] == "failed", 20, "for the missing folder")
        (self.tmp / "away").rename(far)
        self.p.send_signal(signal.SIGTERM)
        self.p.wait(20)
        type(self).err.close()
        type(self).launch()
        wait(lambda: there() == here(), 20, "for the catch-up")
        # Stopping leaves the copy alone
        api("DELETE", "/repos/safe/backup")
        self.assertIsNone(state())
        self.assertEqual(there(), here())

    def test_review_and_merge(self):
        flow = "name: Check\non:\n  push:\njobs:\n  t:\n    runs-on: mac\n    steps:\n      - run: test ! -e broken\n"
        only = "name: Publish\non:\n  push:\n    branches: [main]\njobs:\n  t:\n    runs-on: mac\n    steps:\n      - run: echo out\n"
        d = self.make("rev", {".nook/workflows/check.yml": flow, ".nook/workflows/publish.yml": only, "a.txt": "1\n"})
        [self.finished("rev", n) for n in (1, 2)]
        look = lambda b: api("GET", f"/repos/rev/review?branch={b}")
        body = lambda x, **more: {"branch": x["branch"], "into": x["into"], "sha": x["sha"], "into_sha": x["into_sha"], **more}
        self.git("checkout", "-qb", "feat/x", cwd=d)
        self.push(d, {"b.txt": "b\n"}, "feat/x", "Add b")
        self.assertEqual(self.finished("rev", 3)["status"], "success")
        x = look("feat/x")
        self.assertEqual((x["state"], x["tests"], x["ahead"], x["behind"], x["starts"], x["expected"]), ("ready", "success", 1, 0, ["Check", "Publish"], True))
        self.assertEqual([(c["subject"], c["run"]["status"]) for c in x["commits"]], [("Add b", "success")])
        self.assertEqual([f["path"] for f in api("GET", f"/repos/rev/changes?from={x['base']}&to={x['sha']}")["files"]], ["b.txt"])
        rows = api("GET", "/repos/rev/branches")
        self.assertEqual([(b["name"], b["ahead"], b["behind"], b["tests"]) for b in rows["items"]], [("feat/x", 1, 0, "success")])
        # What must be refused
        for bad in ({**body(x), "sha": None}, {**body(x), "into_sha": "main"}, {**body(x), "into": "feat/x"}, {**body(x), "into": "nope"}, {**body(x), "sha": "0" * 40}):
            self.assertEqual(api("POST", "/repos/rev/merge", bad, ok=False)[0], 400)
        self.assertEqual(api("GET", "/repos/rev/review?branch=nope", ok=False)[0], 404)
        self.assertEqual(api("GET", "/repos/rev/changes?from=--help&to=main", ok=False)[0], 400)
        # The merge starts what a push to main would
        done = api("POST", "/repos/rev/merge", body(x, delete=True))
        self.assertEqual((done["sha"], len(done["runs"])), (x["sha"], 2))
        self.assertEqual({self.finished("rev", n)["branch"] for n in (4, 5)}, {"main"})
        self.assertEqual(api("GET", "/repos/rev/branches")["items"], [])
        # A failing branch says so; conflicts name the files
        self.push(d, {"broken": "", "a.txt": "mine\n"}, "feat/x", "Break it")
        self.assertEqual(self.finished("rev", 6)["status"], "failed")
        self.git("checkout", "-qB", "main", "HEAD~1", cwd=d)
        self.push(d, {"a.txt": "yours\n"}, "main", "Change a")
        x = look("feat/x")
        self.assertEqual((x["state"], x["conflicts"], x["tests"], x["behind"]), ("conflicts", ["a.txt"], "failed", 1))
        self.assertIn("by hand", api("POST", "/repos/rev/merge", body(x), ok=False)[1])
        [self.finished("rev", n) for n in (7, 8)]
        # A branch from before there were pipelines: the page says what merging starts, and can test the two together
        d = self.make("older", {"a.txt": "1\n"})
        self.git("checkout", "-qb", "side", cwd=d)
        self.push(d, {"b.txt": "b\n"}, "side", "Before pipelines")
        self.git("checkout", "-q", "main", cwd=d)
        self.push(d, {".nook/workflows/check.yml": flow, ".nook/workflows/publish.yml": only}, "main", "Add pipelines")
        [self.finished("older", n) for n in (1, 2)]
        x = api("GET", "/repos/older/review?branch=side")
        self.assertEqual((x["state"], x["tests"], x["expected"], x["together"], x["starts"]), ("ready", None, False, True, ["Check", "Publish"]))
        self.assertEqual(len(api("GET", "/repos/older")["branches"]), 2)    # looking adds nothing
        api("POST", "/repos/older/merge", {"branch": "main", "sha": x["into_sha"], "into": "side", "into_sha": x["sha"]})
        self.assertEqual((self.finished("older", 3)["branch"], self.finished("older", 3)["status"]), ("side", "success"))
        x = api("GET", "/repos/older/review?branch=side")
        self.assertEqual((x["state"], x["tests"], x["behind"], x["together"], [c["subject"] for c in x["commits"]][1:]), ("ready", "success", 0, False, ["Before pipelines"]))
        self.assertEqual([f["path"] for f in api("GET", f"/repos/older/changes?from={x['base']}&to={x['sha']}")["files"]], ["b.txt"])

    def test_status_and_attention(self):
        """A failure on the main branch shows until that same pipeline passes there."""
        flow = lambda name, run, more="": f"name: {name}\non:\n  push:\n{more}  workflow_dispatch:\njobs:\n  t:\n    runs-on: mac\n    steps:\n      - name: Test\n        run: |\n          {run}\n      - name: Report\n        if: failure()\n        run: echo '5 passed, 5 failed'\n"
        bad, good = "echo 'FAIL adds up'; echo '3 passed, 1 failed'; exit 1", "echo '4 passed, 0 failed'"
        look = lambda: next(x for x in api("GET", "/overview")["repos"] if x["name"] == "stat")
        told = lambda: {i["text"]: i for i in api("GET", "/attention")["items"]}
        d = self.make("stat", {".nook/workflows/a.yml": flow("Full", bad), ".nook/workflows/b.yml": flow("Small", good, "    paths: [small/**]\n"), "small/x": "1"})
        first = self.finished("stat", 1)
        second = self.finished("stat", 2)
        full, small = (first, second) if first["name"] == "Full" else (second, first)
        job = full["jobs"][0]
        self.assertEqual(job["tests"], {"passed": 3, "failed": 1, "skipped": 0, "names": ["adds up"]})
        self.assertEqual((job["broke"], small["jobs"][0]["tests"]["passed"], small["jobs"][0]["broke"]), ("Test", 4, None))
        self.push(d, {"small/x": "2"})      # Full fails again, and Small passes: whichever ends last, it stays red
        for n in (3, 4):
            self.finished("stat", n)
        r = look()
        self.assertEqual(({x["name"]: x["status"] for x in r["runs"]}, r["tests"], r["pipelines"]), ({"Full": "failed", "Small": "success"}, "failed", 2))
        self.assertEqual(api("GET", "/repos/stat")["tests"], "failed")
        item = told()["Full failed in stat"]
        self.assertEqual(item["to"], f"/run/{next(x['id'] for x in r['runs'] if x['name'] == 'Full')}")
        # Another branch changes nothing here
        self.git("switch", "-qc", "side", cwd=d)
        self.push(d, {".nook/workflows/a.yml": flow("Full", good)}, "side")
        self.finished("stat", 5)
        self.assertEqual(look()["tests"], "failed")
        # Fixed on main; Small didn't run for this, and still counts
        self.git("switch", "-q", "main", cwd=d)
        self.push(d, {".nook/workflows/a.yml": flow("Full", good)})
        self.finished("stat", 6)
        self.assertEqual((look()["tests"], len(look()["runs"])), ("success", 2))
        self.assertNotIn("Full failed in stat", told())
        # Running the old commit again fails, but says nothing about the newest one
        api("POST", f"/runs/{full['id']}/rerun")
        self.assertEqual(self.finished("stat", 7)["status"], "failed")
        self.assertEqual(look()["tests"], "success")
        # A pipeline that is gone no longer counts
        (d / ".nook/workflows/b.yml").unlink()
        self.push(d, {"c": "1"})
        wait(lambda: look()["tests"] == "success" and [x["name"] for x in look()["runs"]] == ["Full"], 20)
        # Work that isn't in Nook
        api("PUT", "/folders", {"roots": [str(self.tmp / "clones")]})
        mine = "stat has work you haven't pushed"
        self.assertNotIn(mine, told())
        (d / "c").write_text("2")
        self.assertEqual((told()[mine]["note"], told()[mine]["folder"]), ("main · 1 change not committed", str(d)))
        self.git("commit", "-qam", "x", cwd=d)
        self.assertEqual(told()[mine]["note"], "main · 1 commit not pushed")
        self.git("push", "-q", "origin", "main", cwd=d)
        self.assertNotIn(mine, told())
        self.assertEqual((told()["No full backup yet"]["to"], told()["No full backup yet"]["action"]), ("/backup", "Set up"))

    def test_folders(self):
        d = self.make("proj", {"a.txt": "1"}, mac=False)
        top = self.tmp / "clones"
        look = lambda: api("GET", "/repos/proj/folders")
        # Where it looks can be chosen, but not everything, and not something that isn't there.
        for bad in (["/"], ["~"], ["~/Library"], ["relative"], [str(top / "nope")], "x", [1]):
            self.assertEqual(api("PUT", "/folders", {"roots": bad}, ok=False)[0], 400, bad)
        api("PUT", "/folders", {"roots": [str(top), "", str(top)]})
        r = look()
        self.assertEqual((r["roots"], len(r["folders"]), r["others"]), ([str(top)], 1, []))

        def state():
            f = look()["folders"][0]
            self.assertEqual(f["path"], str(d))
            return f["changed"], f["ahead"], f["behind"], f["new_branch"]
        self.assertEqual(state(), (0, 0, 0, False))
        # Changes, commits here and commits only in Nook. Looking must not change the folder in any way.
        (d / "a.txt").write_text("2")
        (d / "new.txt").write_text("n")
        self.assertEqual(state(), (2, 0, 0, False))
        self.git("add", "-A", cwd=d)
        self.git("commit", "-qm", "here", cwd=d)
        self.assertEqual(state(), (0, 1, 0, False))
        other = self.tmp / "away"
        self.git("clone", "-q", f"{URL}/proj.git", str(other))
        self.push(other, {"b.txt": "1"})
        self.push(other, {"b.txt": "2"})
        ran = self.tmp / "ran"
        watcher = self.tmp / "watcher"
        watcher.write_text(f"#!/bin/sh\ntouch '{ran}'\n")
        watcher.chmod(0o755)
        self.git("config", "core.fsmonitor", f"'{watcher}'", cwd=d)
        (d / "a.txt").touch()   # git would like to refresh its index now
        files = lambda: {str(p): (p.stat().st_mtime_ns, p.stat().st_size) for p in d.rglob("*")}
        before = files()
        self.assertEqual(state(), (0, 1, 2, False))
        self.assertEqual(files(), before)
        self.assertFalse(ran.exists())
        self.git("config", "--unset", "core.fsmonitor", cwd=d)
        self.git("switch", "-qc", "idea", cwd=d)
        self.assertEqual(state(), (0, 1, None, True))     # "here" is on no branch in Nook
        self.git("switch", "-qc", "same", "origin/main", cwd=d)
        self.git("branch", "--unset-upstream", cwd=d)
        self.assertEqual(state(), (0, 0, None, True))     # a new name for what is already there
        self.git("switch", "-q", "main", cwd=d)
        # Copies that push somewhere else: same address as this folder's other remote, or same name and history.
        self.git("remote", "add", "github", "https://me:s3cret@github.com/Me/Proj.git", cwd=d)
        for name, url in (("old", "git@github.com:me/proj.git"), ("fork", "https://example.com/you/proj"), ("unrelated", "https://example.com/you/thing")):
            self.git("clone", "-q", str(d), str(top / "deep" / "er" / name))
            self.git("remote", "set-url", "origin", url, cwd=top / "deep" / "er" / name)
        namesake = top / "namesake"
        self.git("init", "-q", str(namesake))
        self.git("remote", "add", "origin", "https://example.com/them/proj", cwd=namesake)
        self.git("commit", "-q", "--allow-empty", "-m", "else", cwd=namesake)
        # Connected as a second remote: found, but it says that a plain push goes elsewhere.
        both = top / "both"
        self.git("clone", "-q", str(d), str(both))
        self.git("remote", "set-url", "origin", "https://u:s3cret@example.com/x/y.git", cwd=both)
        self.git("remote", "add", "nook", f"http://127.0.0.1:{PORT}/PROJ.git", cwd=both)
        api("PUT", "/folders", {"roots": [str(top)]})   # saving also looks again at once
        r = look()
        self.assertEqual([(Path(f["path"]).name, f["direct"], f["to"], f["remote"]) for f in r["folders"]], [("proj", True, None, "origin"), ("both", False, "example.com/x/y", "nook")])
        self.assertEqual({Path(f["path"]).name: f["to"] for f in r["others"]}, {"old": "github.com/me/proj", "fork": "example.com/you/proj"})
        self.assertNotIn("s3cret", json.dumps(r))
        # Opening: only folders Nook found, and only in programs it knows.
        opened, apps = self.tmp / "opened", self.tmp / "programs"
        self.assertEqual(api("POST", "/folders/open", {"path": "/etc", "in": "finder"}, ok=False)[0], 400)
        self.assertIn("Choose your editor", api("POST", "/folders/open", {"path": str(d), "in": "editor"}, ok=False)[1])
        api("POST", "/folders/open", {"path": str(d), "in": "finder"})
        (apps / "Cursor.app").mkdir(parents=True)
        self.assertEqual(look()["editor"], "Cursor")
        (apps / "Zed.app").mkdir()
        self.assertEqual((look()["editor"], look()["editors"]), (None, ["Cursor", "Zed"]))
        self.assertEqual(api("PUT", "/folders", {"editor": "Calculator"}, ok=False)[0], 400)
        api("PUT", "/folders", {"editor": "Zed"})
        api("POST", "/folders/open", {"path": str(d), "in": "editor"})
        self.assertEqual(opened.read_text(), f"-R\t{d}\n-a\t{apps / 'Zed.app'}\t{d}\n")
        # A moved folder is found again by itself, and a repo without one gets a place next to the others.
        shutil.move(d, top / "deep" / "moved")
        self.assertNotIn(str(d), [f["path"] for f in look()["folders"]])
        wait(lambda: str(top / "deep" / "moved") in json.dumps(look()), 15, "for the moved folder")
        api("POST", "/repos", {"name": "empty"})
        r = api("GET", "/repos/empty/folders")
        self.assertEqual((r["folders"], r["others"]), ([], []))
        self.assertIn("deep/empty", r["place"])

    def test_steps_secrets_and_conditions(self):
        wf = """
on: push
env: {TOP: top}
jobs:
  one:
    runs-on: mac
    env: {TOKEN: "${{ secrets.TOKEN }}"}
    steps:
      - uses: actions/checkout@v4
      - run: echo "token=$TOKEN inline=${{ secrets.TOKEN }} top=$TOP branch=$NOOK_BRANCH"
      - {run: "exit 3", continue-on-error: true}
      - run: "false | true"
      - run: echo never
      - {run: echo cleanup, if: always()}
  two: {needs: one, runs-on: mac, steps: [{run: echo no}]}
  three: {needs: one, if: always(), runs-on: mac, steps: [{run: echo yes-three}]}
"""
        self.make("steps", {"a": "1"})
        api("PUT", "/repos/steps/secrets", {"name": "TOKEN", "value": "s3cr3t-value"})
        self.push(self.tmp / "clones/steps", {".nook/workflows/w.yml": wf})
        run = self.finished("steps", 1)
        jobs = {j["key"]: j for j in run["jobs"]}
        self.assertEqual([s["status"] for s in jobs["one"]["steps"]],
                         ["success", "success", "success", "failed", "failed", "skipped", "success"], self.logs(run))
        self.assertEqual((run["status"], jobs["two"]["status"], jobs["three"]["status"]), ("failed", "skipped", "success"))
        text = self.logs(run)
        self.assertIn("token=*** inline=*** top=top branch=main", text)
        self.assertNotIn("s3cr3t", text)
        self.assertNotIn("s3cr3t", json.dumps(api("GET", "/repos/steps/secrets")))

    def test_mac_jobs_are_off_by_default(self):
        self.make("guarded", {".nook/workflows/w.yml": f"on: push\njobs:\n  a: {{runs-on: mac, steps: [{{run: touch '{self.tmp}/ran'}}]}}\n"}, mac=False)
        run = self.finished("guarded", 1)
        self.assertEqual(run["status"], "failed")
        self.assertIn("Allow Mac jobs", self.logs(run))
        self.assertFalse((self.tmp / "ran").exists())

    def test_only_when_some_files_change(self):
        job = "jobs:\n  a: {runs-on: mac, steps: [{run: echo hi}]}\n"
        d = self.make("picky", {".nook/workflows/all.yml": "on: push\n" + job, "app/a.txt": "1", "b.txt": "1",
                                ".nook/workflows/some.yml": "on:\n  push:\n    paths: ['app/**']\n" + job})

        def ran():
            """The pipelines the newest commit started. all.yml is always one, so it shows the push was handled."""
            sha = self.git("rev-parse", "HEAD", cwd=d).stdout.strip()

            def look():
                files = sorted(r["file"] for r in api("GET", "/runs?repo=picky")["runs"] if r["sha"] == sha)
                return "all.yml" in files and files
            wait(look, 20, "for the push")
            time.sleep(0.5)
            return look()
        both = ["all.yml", "some.yml"]
        self.assertEqual(ran(), both)                       # the first push
        self.push(d, {"b.txt": "2"})
        self.assertEqual(ran(), ["all.yml"])
        self.push(d, {"app/a.txt": "2"})
        self.assertEqual(ran(), both)
        self.git("commit", "-q", "--allow-empty", "-m", "in between", cwd=d)
        self.git("mv", "app/a.txt", "c.txt", cwd=d)         # moved out counts, and so does any commit of the push
        self.git("commit", "-qm", "move", cwd=d)
        self.push(d, {"b.txt": "3"})
        self.assertEqual(ran(), both)
        self.git("switch", "-qc", "one", cwd=d)             # new branches: compared with where they started
        self.push(d, {"b.txt": "4"}, "one")
        self.assertEqual(ran(), ["all.yml"])
        self.git("switch", "-qc", "two", "main", cwd=d)
        self.push(d, {"app/n.txt": "1"}, "two")
        self.assertEqual(ran(), both)
        n = len(api("GET", "/runs?repo=picky")["runs"])
        self.git("push", "-q", "origin", "main:same", cwd=d)    # a branch that changes nothing yet
        wait(lambda: len(api("GET", "/runs?repo=picky")["runs"]) > n, 20, "for the push")
        time.sleep(0.5)
        self.assertEqual([r["file"] for r in api("GET", "/runs?repo=picky")["runs"] if r["branch"] == "same"], ["all.yml"])

    def test_not_when_only_ignored_files_change(self):
        job = "jobs:\n  a: {runs-on: mac, steps: [{run: echo hi}]}\n"
        d = self.make("ignoring", {".nook/workflows/all.yml": "on: push\n" + job, "phone/a.txt": "1", "b.txt": "1",
                                   ".nook/workflows/most.yml": "on:\n  push:\n    paths-ignore: ['phone/**']\n" + job})

        def ran():
            """As in test_only_when_some_files_change."""
            sha = self.git("rev-parse", "HEAD", cwd=d).stdout.strip()

            def look():
                files = sorted(r["file"] for r in api("GET", "/runs?repo=ignoring")["runs"] if r["sha"] == sha)
                return "all.yml" in files and files
            wait(look, 20, "for the push")
            time.sleep(0.5)
            return look()
        both = ["all.yml", "most.yml"]
        self.assertEqual(ran(), both)                       # the first push
        self.push(d, {"phone/a.txt": "2"})
        self.assertEqual(ran(), ["all.yml"])
        self.push(d, {"phone/a.txt": "3", "b.txt": "2"})
        self.assertEqual(ran(), both)
        self.git("switch", "-qc", "one", cwd=d)             # a new branch: compared with where it started
        self.push(d, {"phone/a.txt": "4"}, "one")
        self.assertEqual(ran(), ["all.yml"])

    def test_broken_file_is_reported(self):
        self.make("broken", {".nook/workflows/w.yml": "on: push\njobs: {}\n"})
        self.assertIn("at least one job", self.finished("broken", 1)["error"])

    def test_cancel(self):
        self.make("slow", {".nook/workflows/w.yml": "on: push\njobs:\n  a: {runs-on: mac, steps: [{run: 'sleep 61.7 & sleep 61.7'}, {run: echo x}]}\n"})
        rid = wait(lambda: (r := api("GET", "/runs?repo=slow")["runs"]) and r[0]["status"] == "running" and r[0]["id"], 20)
        time.sleep(1)
        api("POST", f"/runs/{rid}/cancel")
        run = self.finished("slow", 1, 15)
        self.assertEqual(run["status"], "cancelled")
        self.assertEqual(subprocess.run(["pgrep", "-f", "sleep 61.7"], capture_output=True).stdout, b"")

    def test_static_deploy_rollback_and_restart(self):
        wf = f"on: push\njobs:\n  d:\n    deploy: {{type: static, port: {APP}, health: /ok.html, health-timeout: 3}}\n"
        d = self.make("site", {".nook/workflows/w.yml": wf, "index.html": "v1", "ok.html": "ok"})
        os.symlink("/etc/hosts", d / "leak.txt")
        self.assertEqual(self.finished("site", 1)["status"], "success")
        self.assertEqual(self.page(APP)[1], "v1")
        self.push(d, {"index.html": "v2"})
        self.assertEqual(self.finished("site", 2)["status"], "success")
        self.assertEqual(self.page(APP)[1], "v2")
        self.assertEqual(self.page(APP, "/leak.txt")[0], 404)
        self.assertEqual(self.page(APP, "/.git/config")[0], 404)
        # A version that fails its health check: the old one comes back
        (d / "ok.html").unlink()
        self.push(d, {"index.html": "v3"})
        run = self.finished("site", 3)
        self.assertEqual(run["status"], "failed", self.logs(run))
        self.assertEqual(self.page(APP)[1], "v2")
        app = api("GET", "/apps?repo=site")["apps"][0]
        self.assertEqual(app["status"], "running")
        self.assertIn("run #2 is still running", app["note"])
        # Roll back to v1
        old = [r for r in app["releases"] if r["number"] == 1][0]["id"]
        api("POST", f"/apps/{app['id']}/rollback", {"release": old})
        wait(lambda: self.page(APP)[1] == "v1", 15, "for the rollback")
        # Stop, start
        api("POST", f"/apps/{app['id']}/stop")
        self.assertEqual(self.page(APP)[0], 0)
        api("POST", f"/apps/{app['id']}/start")
        wait(lambda: self.page(APP)[1] == "v1", 15, "for start")
        # Force-quit Nook: the app must come back cleanly on its port
        self.p.kill()
        self.p.wait()
        self.err.close()
        type(self).launch()
        wait(lambda: self.page(APP)[1] == "v1" and api("GET", "/apps?repo=site")["apps"][0]["status"] == "running", 20, "after a crash")
        # Port already owned by another app
        self.make("clash", {".nook/workflows/w.yml": wf, "index.html": "x", "ok.html": "ok"})
        self.assertIn("already belongs", self.logs(self.finished("clash", 1)))

    def test_process_deploy_restarts_after_crash(self):
        app = "import os,http.server as h\nclass H(h.BaseHTTPRequestHandler):\n  def do_GET(s):\n    if s.path=='/die': os._exit(1)\n    s.send_response(200); s.end_headers(); s.wfile.write(os.environ['MSG'].encode())\nh.HTTPServer(('127.0.0.1',int(os.environ['PORT'])),H).serve_forever()\n"
        self.make("proc", {"app.py": app, ".nook/workflows/w.yml": f"on: push\njobs:\n  d:\n    deploy: {{type: process, port: {APP2}, run: exec python3 app.py, env: {{MSG: hello}}}}\n"})
        run = self.finished("proc", 1)
        self.assertEqual(run["status"], "success", self.logs(run))
        self.assertEqual(self.page(APP2)[1], "hello")
        self.page(APP2, "/die")
        wait(lambda: self.page(APP2)[1] == "hello", 20, "for the restart")

    def test_push_while_closed_and_schedules(self):
        wf = "on: {push: , schedule: [{cron: '30 4 * * *'}]}\njobs:\n  a: {runs-on: mac, steps: [{run: echo hi}]}\n"
        d = self.make("late", {".nook/workflows/w.yml": wf})
        self.finished("late", 1)
        self.p.send_signal(signal.SIGTERM)
        self.p.wait(20)
        self.err.close()
        self.git("remote", "set-url", "origin", str(self.tmp / "data/repos/late.git"), cwd=d)
        self.push(d, {"b": "2"}, msg="while closed")
        # With the server closed, ask the scheduler about two different minutes
        code = ("import time; from nookd import config, db, runner; db.init();"
                "at = lambda s: time.mktime(time.strptime('2026-12-23 ' + s, '%Y-%m-%d %H:%M'));"
                "runner.run_schedules(at('04:31')); runner.run_schedules(at('04:30')); time.sleep(3)")
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True,
                       env={**os.environ, "NOOK_DATA": str(self.tmp / "data"), "NOOK_PORT": str(PORT), **quiet(self.tmp)})
        type(self).launch()
        self.assertEqual(self.finished("late", 3)["message"], "while closed")
        runs = [(r["number"], r["event"], r["status"]) for r in api("GET", "/runs?repo=late")["runs"]]
        self.assertEqual(runs, [(3, "push", "success"), (2, "schedule", "success"), (1, "push", "success")])

    def test_other_websites_are_blocked(self):
        for h in ({"Origin": "http://evil.example"}, {"Origin": "http://localhost:3000"}, {"Sec-Fetch-Site": "same-site"},
                  {"Host": "evil.example"}, {"X-Nook": "0"}):
            self.assertEqual(http("POST", URL + "/api/repos", {"name": "evil"}, h)[0], 403, h)
        self.assertEqual(http("GET", URL + "/api/overview", headers={"Host": f"evil.example:{PORT}"})[0], 403)

    def test_a_phone_only_reads(self):
        at, home = f"http://localhost:{PORT + 4}", {"Host": "mac.tail1.ts.net"}
        d = self.make("onphone", {".nook/workflows/w.yml": "on: push\njobs:\n  a:\n    runs-on: mac\n    steps:\n      - run: echo hi\n"})
        run = self.finished("onphone", 1)
        step = api("GET", f"/runs/{run['id']}")["jobs"][0]["steps"][0]["id"]
        api("PUT", "/repos/onphone/secrets", {"name": "KEY", "value": "v"})

        def ask(path, method="GET", data=None, **more):
            return http(method, at + path, data, {**home, **more})
        # before it is let in: its own page, and nothing else
        self.assertIn('data-phone="new"', ask("/")[1])
        self.assertEqual(ask("/static/icon.png", "HEAD")[0], 200)
        for path in ("/api/overview", "/api/repos/onphone/file?path=x"):
            self.assertEqual(ask(path)[0], 401, path)
        self.assertEqual(ask("/api/overview", Cookie="nook-phone=guess")[0], 401)
        self.assertEqual(ask("/api/phone/pair", "POST", {"code": ""})[0], 400)       # no code was made

        def pair(code, **more):
            req = urllib.request.Request(at + "/api/phone/pair", json.dumps({"code": code}).encode(), {"X-Nook": "1", "User-Agent": "Mozilla/5.0 (iPhone)", **home, **more})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.headers["Set-Cookie"]
            except urllib.error.HTTPError as e:
                return e.code
        # wrong guesses end a code, and a good one works once
        code = api("POST", "/phone/code")["code"]
        wrong = f"{(int(code) + 1) % 10 ** 8:08d}"
        self.assertEqual([pair(wrong) for _ in range(5)] + [pair(code)], [400] * 6)
        code = api("POST", "/phone/code")["code"]
        self.assertEqual(pair(code, **{"X-Nook": "0"}), 403)
        self.assertEqual(pair("1" * 5000), 400)
        cookie = pair(f"{code[:4]} {code[4:]}")
        for want in ("HttpOnly", "Secure", "SameSite=lax"):
            self.assertIn(want, cookie)
        self.assertEqual(pair(code), 400)
        key = cookie.split(";")[0]
        self.assertNotIn(key.split("=")[1], json.dumps(api("GET", "/phone")))

        def get(path, method="GET", data=None, **more):
            return ask(path, method, data, Cookie=key, **more)
        self.assertIn('data-phone="yes"', get("/r/onphone")[1])
        for path in ("overview", "attention", "status", "watch", "apps", "runs", f"runs/{run['id']}", f"steps/{step}/log", f"steps/{step}/log.txt", "repos/onphone",
                     *(f"repos/onphone/{p}" for p in ("tree", "file?path=.nook/workflows/w.yml", "raw?path=.nook/workflows/w.yml", "commits", "commit/HEAD", "branches", "pipelines"))):
            self.assertEqual(get("/api/" + path)[0], 200, path)
        # everything else is refused, whatever the phone says about itself
        for more in ({}, {"Host": f"localhost:{PORT}"}, {"Host": f"localhost:{PORT + 4}", "X-Forwarded-Host": f"localhost:{PORT}", "X-Forwarded-For": "127.0.0.1"}):
            for path in ("repos/onphone/secrets", "repos/onphone/backup", "repos/onphone/folders", "repos/onphone/buttons", "full", "cloudflare", "links", "phone", "watch/log?key=a&container=b",
                         "watch/output?key=a", "apps/1/log", "repos/onphone/tree/../secrets", "repos/onphone%2Fsecrets", "nothing"):
                self.assertEqual(get("/api/" + path, **more)[0], 403, (path, more))
            for method, path in (("POST", "repos"), ("DELETE", "repos/onphone"), ("PATCH", "repos/onphone"), ("POST", f"runs/{run['id']}/rerun"), ("POST", "phone/code"), ("DELETE", "phone/1"), ("POST", "overview")):
                self.assertEqual(get("/api/" + path, method, {}, **more)[0], 403, (method, path, more))
            for path in ("info/refs?service=git-upload-pack", "info/refs?service=git-receive-pack", "HEAD"):      # git gets the page, not the repo
                self.assertIn("data-phone", get("/onphone.git/" + path, **more)[1])
            self.assertEqual(get("/onphone.git/git-upload-pack", "POST", {}, **more)[0], 403)
        self.assertEqual(get("/api/overview", Host="evil.example")[0], 403)
        self.assertEqual(get("/api/overview", **{"Tailscale-Funnel-Request": "?1"})[0], 403)
        # what the phone has means nothing at the Mac's own address, and the other way round
        self.assertEqual(http("GET", URL + "/api/overview", headers=home)[0], 403)
        self.assertNotIn("data-phone", http("GET", URL + "/")[1])
        # it stays connected when Nook restarts, until it is removed
        self.p.send_signal(signal.SIGTERM)
        self.p.wait(30)
        type(self).launch()
        self.assertEqual(get("/api/overview")[0], 200)
        phone = api("GET", "/phone")["phones"][-1]
        self.assertEqual(phone["name"], "iPhone")
        api("DELETE", f"/phone/{phone['id']}")
        self.assertEqual(get("/api/overview")[0], 401)
        # the iPhone app has a name of its own
        self.assertIn("nook-phone=", pair(api("POST", "/phone/code")["code"], **{"User-Agent": "Mozilla/5.0 (iPhone) NookApp"}))
        phone = api("GET", "/phone")["phones"][-1]
        self.assertEqual(phone["name"], "iPhone app")
        api("DELETE", f"/phone/{phone['id']}")
        self.assertTrue(d.exists())

    def test_the_address_for_a_phone(self):
        def tailscale(serve, state="Running"):
            f = self.tmp / "tailscale"
            f.write_text(f"#!/bin/bash\n[ $1 = serve ] && echo '{json.dumps(serve)}' || echo '{json.dumps({'BackendState': state})}'\n")
            f.chmod(0o755)
            got = api("GET", "/phone")
            return got["tailscale"], got["address"], got["public"]
        site = lambda port: {"Web": {"mac.tail1.ts.net:443": {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{port}"}}}}}
        self.assertEqual(tailscale({}), (True, None, False))
        self.assertEqual(tailscale(site(PORT + 4)), (True, "https://mac.tail1.ts.net", False))
        self.assertEqual(tailscale(site(PORT)), (True, None, False))         # that one isn't for phones
        self.assertEqual(tailscale({**site(PORT + 4), "AllowFunnel": {"mac.tail1.ts.net:443": True}}), (True, "https://mac.tail1.ts.net", True))
        self.assertEqual(tailscale({}, "Stopped"), (False, None, False))

    @unittest.skipUnless(HAS_DOCKER, "Docker isn't running")
    def test_docker_job_and_deploy(self):
        port = APP3
        wf = f"""
on: push
jobs:
  test:
    container: python:3.13-alpine
    env: {{PATH_LIKE: "a b", TOKEN: "x y\\nz"}}
    steps:
      - run: test "$PATH_LIKE" = "a b" && test -f Dockerfile && echo made > made.txt && echo "[$TOKEN]"
      - run: cat made.txt; ls -a /nook
      - name: attack
        run: |
          python - <<'P'
          import urllib.request as u
          def t(name, path, data, headers):
              try: print(name, u.urlopen(u.Request("http://host.docker.internal:{PORT}"+path, data, headers)).status)
              except u.HTTPError as e: print(name, e.code)
          H = {{"Host": "localhost:{PORT}", "X-Nook": "1"}}
          t("api", "/api/repos/dock/run", b'{{"file":"w.yml","branch":"main"}}', H)
          t("push", "/dock.git/info/refs?service=git-receive-pack", None, H)
          t("pack", "/dock.git/git-receive-pack", b"0000", H)
          t("read", "/api/status", None, H)
          t("logs", "/api/watch/log?key=a&container=b", None, H)
          P
  ship:
    needs: test
    deploy: {{type: docker, port: {port}, container-port: 80, volumes: ["data:/data"], env: {{MSG: "one two"}}}}
"""
        df = "FROM python:3.13-alpine\nCMD echo \"$MSG\" > index.html && exec python -m http.server 80\n"
        d = self.make("dock", {".nook/workflows/w.yml": wf, "Dockerfile": df}, mac=False)
        run = self.finished("dock", 1, 300)
        text = self.logs(run)
        self.assertEqual(run["status"], "success", text)
        for want in ("made", "[x y", "api 403", "push 403", "pack 403", "read 200", "logs 403"):
            self.assertIn(want, text)
        self.assertEqual(self.page(port)[1], "one two\n")
        self.push(d, {"Dockerfile": df.replace("exec python -m http.server 80", "echo boom && exit 1")})
        run = self.finished("dock", 2, 120)
        self.assertEqual(run["status"], "failed")
        self.assertIn("boom", self.logs(run))
        self.assertEqual(self.page(port)[1], "one two\n")
        left = subprocess.run(["docker", "ps", "-aq", "--filter", f"label=nook.job={self.prefix()}"], capture_output=True, text=True).stdout
        self.assertEqual(left, "")
