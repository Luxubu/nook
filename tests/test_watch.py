"""The dashboard: web addresses and Docker apps, watched by a real server."""
import json
import os
import plistlib
import signal
import subprocess
import sys
import time
import unittest

from tests import test_server as base
from tests.test_server import APP, APP2, APP3, HAS_DOCKER, PORT, URL, api, wait


class Watch(base.Harness):
    def notes(self, about):
        f = self.tmp / "notes"
        return [x.split("|")[0] for x in f.read_text().splitlines() if about in x] if f.exists() else []

    def watched(self, name):
        return next((i for i in api("GET", "/watch")["items"] if i["name"] == name), None)

    def test_web_addresses(self):
        for bad in ("javascript:alert(1)", "https://me:pw@example.com", "file:///etc/passwd", "http://", "http://a b", f"http://127.0.0.1:{PORT}/x", URL, ""):
            self.assertEqual(api("POST", "/watch/sites", {"url": bad}, ok=False)[0], 400, bad)
        folder = self.tmp / "www"
        folder.mkdir()

        def serve():
            p = subprocess.Popen([sys.executable, "-m", "http.server", str(APP), "--bind", "127.0.0.1", "-d", str(folder)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            wait(lambda: self.page(APP)[0] == 200, 10)
            return p

        def end(p):
            p.kill()
            p.wait()
        p = serve()
        try:
            site = f"http://127.0.0.1:{APP}/"
            api("POST", "/watch/sites", {"url": site, "name": "Site one"})
            api("POST", "/watch/sites", {"url": site + "missing", "name": "Lost page"})
            self.assertEqual(api("POST", "/watch/sites", {"url": site}, ok=False)[0], 409)
            wait(lambda: (i := self.watched("Site one")) and i["state"] == "up" and i["ms"] is not None, 10)
            wait(lambda: (i := self.watched("Lost page")) and i["state"] == "down" and "404" in i["note"], 10)
            end(p)
            wait(lambda: self.watched("Site one")["state"] == "down", 15, "for it to go down")
            wait(lambda: self.notes("Site one") == ["Site one is down"], 5)
            self.assertGreaterEqual(api("GET", "/status")["down"], 1)
            p = serve()
            wait(lambda: self.watched("Site one")["state"] == "up", 15, "for it to come back")
            wait(lambda: self.notes("Site one") == ["Site one is down", "Site one is back"], 5)
            self.assertEqual([e["state"] for e in api("GET", "/watch")["events"] if e["name"] == "Site one"], ["up", "down"])
            # Links can't run code, and a muted app stays quiet
            key = self.watched("Site one")["key"]
            self.assertEqual(api("PATCH", "/watch", {"key": key, "link": "javascript:alert(1)"}, ok=False)[0], 400)
            self.assertEqual(api("PATCH", "/watch", {"key": "nope", "alert": False}, ok=False)[0], 404)
            api("PATCH", "/watch", {"key": key, "alert": False, "title": "Renamed", "link": "http://127.0.0.1:9/"})
            end(p)
            wait(lambda: self.watched("Renamed")["state"] == "down", 15)
            time.sleep(1.5)
            self.assertEqual(self.notes("Renamed"), [])
            self.assertEqual(self.notes("Lost page"), [])   # it never worked, so it didn't "go down"
            api("DELETE", f"/watch/sites/{key[5:]}")
            wait(lambda: not self.watched("Renamed"), 5)
        finally:
            end(p)

    def test_background_programs(self):
        """A real program run by macOS, under a throwaway name and never in ~/Library/LaunchAgents."""
        label, me = f"nook-test-{PORT}", f"gui/{os.getuid()}"
        beat, plist = self.tmp / "beat", self.tmp / "agent.plist"
        plist.write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": ["/bin/sleep", "9999"], "RunAtLoad": True}))

        def launchctl(*a):
            return subprocess.run(["/bin/launchctl", *a], capture_output=True, text=True).returncode

        def on():
            wait(lambda: launchctl("bootstrap", me, str(plist)) == 0, 20, "for macOS to take it")
        entry = f"""apps:
  Night watch:
    background: {label}
    active: {beat}
    within: 2
    folder: tools
    about: Tells me when something moves.
  Never installed:
    background: {label}-none
"""
        beat.write_text("secret reading 123")
        on()
        try:
            d = self.make("nights", {".nook/apps.yml": entry, "tools/a.txt": "a"})
            w = wait(lambda: (i := self.watched("Night watch")) and i["state"] == "up" and i, 15)
            self.assertEqual((w["kind"], w["repo"], w["folder"], w["buttons"], w["locked"]), ("background", "nights", "tools", [], []))
            self.assertLess(abs(w["since"] - time.time()), 60)
            self.assertLess(abs(w["seen"] - beat.stat().st_mtime), 1)
            self.assertNotIn("reading", json.dumps(api("GET", "/watch")))
            self.assertEqual(self.watched("Never installed")["state"], "stopped")
            self.assertEqual(self.notes("Never installed"), [])
            for action in ("start", "stop", "restart"):   # only looked at
                self.assertEqual(api("POST", "/watch/do", {"key": w["key"], "action": action}, ok=False)[0], 400)
            # A push that breaks the file doesn't end the watching
            self.push(d, {".nook/apps.yml": "apps: ["})
            time.sleep(4)
            self.assertEqual(self.watched("Night watch")["state"], "up")
            self.push(d, {".nook/apps.yml": entry})
            # Turned off by hand is worth telling too: it may be an alarm
            self.assertEqual(launchctl("bootout", f"{me}/{label}"), 0)
            wait(lambda: self.watched("Night watch")["state"] == "down", 15)
            self.assertIn("turned off or removed", self.watched("Night watch")["note"])
            wait(lambda: self.notes("Night watch") == ["Night watch is down"], 5)
            on()
            wait(lambda: self.watched("Night watch")["state"] == "up", 15)
            wait(lambda: self.notes("Night watch") == ["Night watch is down", "Night watch is back"], 5)
            self.push(d, {".nook/apps.yml": "apps: {}\n"})
            wait(lambda: not self.watched("Night watch"), 15)
        finally:
            launchctl("bootout", f"{me}/{label}")

    def test_programs_you_start(self):
        def item(name="Robot"):
            return next(i for i in api("GET", "/watch")["programs"] if i["name"] == name)

        def do(action, ok=True, name="Robot", **more):
            i = item(name)
            return api("POST", "/watch/do", {"key": i["key"], "action": action, "sha": i["sha"], **more}, ok=ok)
        run = f"apps:\n  Robot:\n    program: ./start.sh\n    port: {APP}\n    folder: sim\n  Broken:\n    program: echo went wrong; exit 3\n  Phone:\n    open: ios/My.xcodeproj\n"
        d = self.make("robots", {".nook/apps.yml": run, "ios/My.xcodeproj/project.pbxproj": "x", "sim/a.txt": "a"})
        # What it needs is only in the folder, not in git
        (d / "sim/start.sh").write_text(f"#!/bin/bash\ntrap 'kill $c' TERM\n'{sys.executable}' -m http.server {APP} --bind 127.0.0.1 & c=$!\necho up\nwait $c\n")
        (d / "sim/start.sh").chmod(0o755)
        wait(lambda: any(i["name"] == "Robot" for i in api("GET", "/watch")["programs"]), 10)
        self.assertTrue(item()["locked"])
        self.assertIn("Allow app buttons", do("start", ok=False)[1])
        api("PATCH", "/repos/robots", {"allow_buttons": True})
        self.assertIn("no folder for robots", do("start", ok=False)[1])
        api("PUT", "/folders", {"roots": [str(self.tmp / "clones")]})
        self.assertIn("changed by a push", do("start", ok=False, sha="0" * 40)[1])
        do("start")
        wait(lambda: item()["state"] == "up" and not item()["busy"], 20, "for it to start")
        self.assertEqual(self.page(APP)[0], 200)
        self.assertEqual(item()["result"]["text"], "Started.")
        self.assertIn("already", do("start", ok=False)[1])
        self.assertIn("up", api("GET", f"/watch/output?key={item()['key'].replace(' ', '%20')}")["text"])
        do("stop")
        wait(lambda: item()["state"] == "stopped" and not item()["busy"], 20, "for it to stop")
        self.assertEqual(self.page(APP)[0], 0)
        # One that fails says why, and one that ends by itself is no news
        do("start", name="Broken")
        wait(lambda: (r := item("Broken")["result"]) and not r["ok"] and r["text"] == "went wrong", 10)
        do("start")
        wait(lambda: item()["state"] == "up" and not item()["busy"], 20)
        subprocess.run(["pkill", "-f", f"http.server {APP} --bind"])
        wait(lambda: item()["state"] == "stopped", 10)
        self.assertEqual(self.notes("Robot"), [])
        # Running, but not from here
        p = subprocess.Popen([sys.executable, "-m", "http.server", str(APP), "--bind", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=self.tmp / "clones")
        try:
            wait(lambda: item()["state"] == "elsewhere", 10)
            self.assertIn("used by another program", do("start", ok=False)[1])
        finally:
            p.kill()
            p.wait()
        do("open", name="Phone")
        self.assertTrue((self.tmp / "opened").read_text().splitlines()[-1].endswith("robots/ios/My.xcodeproj"))
        # It stops with Nook, and a Nook that was force-quit still knows it afterwards
        do("start")
        wait(lambda: item()["state"] == "up" and not item()["busy"], 20)
        self.p.kill()
        self.p.wait()
        type(self).launch()
        wait(lambda: item()["state"] == "up", 10)
        do("stop")
        wait(lambda: item()["state"] == "stopped" and not item()["busy"], 30)
        do("start")
        wait(lambda: item()["state"] == "up" and not item()["busy"], 20)
        self.p.send_signal(signal.SIGTERM)
        self.p.wait(20)
        self.assertEqual(self.page(APP)[0], 0)
        type(self).launch()

    @unittest.skipUnless(HAS_DOCKER, "needs Docker")
    def test_controls_docker_apps(self):
        """A compose project whose extra part (think: a public link) must stay off once it was turned off."""
        proj = f"nooktest-{PORT}-shop"
        key, names = f"compose:{proj}", {s: f"{proj}-{s}-1" for s in ("db", "web", "link")}
        img = "python:3.13-alpine"

        def docker(*a):
            p = subprocess.run(["docker", *a], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout.strip()

        def make(s, *more, needs="", cmd=("sleep", "9999")):
            docker("create", "--init", "--name", names[s], "--label", f"nook.test={PORT}", "--label", f"com.docker.compose.project={proj}", "--label", f"com.docker.compose.service={s}",
                   "--label", f"com.docker.compose.depends_on={needs}", *more, img, *cmd)

        def on():
            return {s for s, n in names.items() if docker("inspect", "-f", "{{.State.Running}}", n) == "true"}

        def do(action, ok=True):
            api("POST", "/watch/do", {"key": key, "action": action})
            r = wait(lambda: (i := self.item(key)) and not i["busy"] and i["result"], 60, f"for {action}")
            self.assertEqual(r["ok"], ok, r)
            return r["text"]
        try:
            # Ready only after two seconds, so "web" must wait for it
            make("db", "--health-cmd", "test -f /tmp/ok", "--health-interval", "1s", "--health-retries", "30", cmd=("sh", "-c", "rm -f /tmp/ok; sleep 2; touch /tmp/ok; exec sleep 9999"))
            make("web", needs="db:service_healthy:false", cmd=("sh", "-c", "[ ! -f /tmp/broken ] && exec sleep 9999; exit 4"))
            make("link", needs="web:service_started:false")
            wait(lambda: (i := self.item(key)) and i["state"] == "stopped" and i["ask"] == ["db", "link", "web"], 15)
            self.assertEqual(do("start"), "Started.")
            self.assertEqual(on(), {"db", "web", "link"})
            t = {s: docker("inspect", "-f", "{{.State.StartedAt}}", n) for s, n in names.items()}
            self.assertTrue(t["db"] < t["web"] < t["link"], t)
            # The link is turned off elsewhere. Stop, start and restart all leave it off.
            docker("stop", names["link"])
            do("stop")
            self.assertEqual(on(), set())
            wait(lambda: self.item(key)["state"] == "stopped", 10)
            self.assertIn("link was off before", do("start"))
            self.assertEqual(on(), {"db", "web"})
            do("restart")
            self.assertEqual(on(), {"db", "web"})
            self.assertEqual(self.notes(proj), [])   # none of this was an alarm
            # One part crashes: Restart brings it back too, and still not the link
            docker("exec", names["web"], "touch", "/tmp/broken")
            docker("kill", "-s", "KILL", names["web"])
            self.assertIn("web stopped right after it started", do("start", ok=False))
            wait(lambda: self.item(key)["state"] == "down", 15, "for the crash to show")
            self.assertIn("web", do("restart", ok=False))
            self.assertEqual(on(), {"db"})
            self.assertEqual(self.notes(proj), [f"{proj} is down"])   # the crash, once
            self.assertEqual(api("POST", "/watch/do", {"key": "container:nope", "action": "stop"}, ok=False)[0], 400)
        finally:
            subprocess.run(["docker", "rm", "-f", *names.values()], capture_output=True)

    @unittest.skipUnless(HAS_DOCKER, "needs Docker")
    def test_own_start_and_stop(self):
        """An app that brings its own start and stop: Nook uses those, but only once they are allowed."""
        box, said = f"nooktest-{PORT}-own", self.tmp / "said"
        key = f"container:{box}"
        subprocess.run(["docker", "run", "-d", "--init", "--name", box, "--label", f"nook.test={PORT}", "python:3.13-alpine", "sleep", "9999"], check=True, capture_output=True)
        try:
            self.make("own", {".nook/apps.yml": f"apps:\n  {box}:\n    start: echo start >> '{said}'; docker start {box}\n    stop: echo stop >> '{said}'; docker stop {box}\n"}, mac=False)

            def do(action):
                api("POST", "/watch/do", {"key": key, "action": action})
                r = wait(lambda: (i := self.item(key)) and not i["busy"] and i["result"], 30, action)
                self.assertTrue(r["ok"], r)
                wait(lambda: self.item(key)["state"] == ("stopped" if action == "stop" else "up"), 10)
            wait(lambda: (i := self.item(key)) and i["state"] == "up" and i["locked"] == [{"repo": "own", "names": [], "own": True}], 15)
            do("restart")
            self.assertFalse(said.exists())
            api("PATCH", "/repos/own", {"allow_buttons": True})
            do("stop")
            do("start")
            do("restart")
            self.assertEqual(said.read_text().split(), ["stop", "start", "stop", "start"])
        finally:
            subprocess.run(["docker", "rm", "-f", box], capture_output=True)

    def item(self, key):
        return next((i for i in api("GET", "/watch")["items"] if i["key"] == key), None)

    def test_app_buttons(self):
        port = APP
        wf = f"on: push\njobs:\n  ship:\n    deploy: {{type: static, folder: ., port: {port}}}\n"
        mark = self.tmp / "pressed"
        yml = f"""
apps:
  butt:
    buttons:
      - name: Say hello
        run: |
          echo "hello from $NOOK_REPO $(cat word.txt)" | tee '{mark}'
          echo "key $(cat token.txt)"
      - name: Fail
        confirm: Are you sure?
        run: echo "no luck" >&2; exit 3
      - {{name: Slow, run: sleep 2}}
"""
        d = self.make("butt", {".nook/workflows/w.yml": wf, ".nook/apps.yml": yml, "index.html": "hi", "word.txt": "one", "token.txt": "s3cr3t-value"}, mac=False)
        api("PUT", "/repos/butt/secrets", {"name": "K", "value": "s3cr3t-value"})
        item = lambda: next((i for i in api("GET", "/watch")["items"] if i["kind"] == "nook" and i["name"] == "butt"), None)
        wait(lambda: (i := item()) and i["state"] == "up", 30, "for the app")
        seen = lambda: next(r for r in api("GET", "/overview")["repos"] if r["name"] == "butt")["apps"][0]["seen"]
        wait(lambda: seen() == "up", 5, "for the home page to know")
        # Off until allowed, whatever is asked
        self.assertEqual(item()["buttons"], [])
        self.assertEqual(item()["locked"], [{"repo": "butt", "names": ["Say hello", "Fail", "Slow"], "own": False}])
        sha = self.git("rev-parse", "HEAD", cwd=d).stdout.strip()
        ask = lambda b, s=None, ok=True: api("POST", "/watch/do", {"key": item()["key"], "action": "button", "repo": "butt", "sha": s or sha, "button": b}, ok=ok)
        code, text = ask("Say hello", ok=False)
        self.assertEqual(code, 400)
        self.assertIn("aren't allowed", text)
        api("PATCH", "/repos/butt", {"allow_buttons": True})
        wait(lambda: len(item()["buttons"]) == 3, 10)

        def press(b):
            ask(b)
            return wait(lambda: (i := item()) and not i["busy"] and i["result"], 20, b)
        self.assertEqual(press("Say hello")["ok"], True)
        self.assertEqual(mark.read_text(), "hello from butt one\n")
        shown = api("GET", f"/watch/output?key={item()['key']}")["text"]
        self.assertIn("key ***", shown)
        self.assertNotIn("s3cr3t", shown)
        r = press("Fail")
        self.assertEqual((r["ok"], r["text"]), (False, "no luck"))
        # One at a time, and never a button that changed after it was shown
        ask("Slow")
        self.assertEqual(ask("Say hello", ok=False)[0], 400)
        wait(lambda: not item()["busy"], 10)
        self.push(d, {"word.txt": "two"})
        self.assertIn("just been changed", ask("Say hello", ok=False)[1])
        # A broken file says what is wrong, and takes the buttons away
        self.push(d, {".nook/apps.yml": "apps:\n  butt:\n    buttons:\n      - {name: X, runs: y}\n"})
        wait(lambda: "name, run and confirm" in (api("GET", "/repos/butt/buttons")["error"] or ""), 10)
        wait(lambda: item()["buttons"] == [], 10)

    @unittest.skipUnless(HAS_DOCKER, "needs Docker")
    def test_docker_apps(self):
        web, job, sql = (f"nooktest-{PORT}-{n}" for n in ("web", "job", "postgres"))
        img = "python:3.13-alpine"

        def run(*a):
            p = subprocess.run(["docker", *a], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout

        def state(n):
            return (self.watched(n) or {}).get("state")
        try:
            run("run", "-d", "--label", f"nook.test={PORT}", "--name", web, "--restart", "unless-stopped", "--stop-timeout", "1", "-p", f"127.0.0.1:{APP2}:80",
                "-e", "PASSWORD=hunter2", img, "python", "-m", "http.server", "80")
            run("run", "-d", "--label", f"nook.test={PORT}", "--name", job, "--stop-timeout", "1", img, "sh", "-c", "rm -f /tmp/die; echo hello; while [ ! -f /tmp/die ]; do sleep .2; done; exit 3")
            # Stands in for a database: it writes a line whenever something connects
            run("run", "-d", "--label", f"nook.test={PORT}", "--name", sql, "--stop-timeout", "1", "-p", f"127.0.0.1:{APP3}:5432", img, "python", "-c",
                "import socket\ns=socket.create_server(('',5432))\nwhile 1:\n  s.accept()[0].close(); print('visited',flush=True)")
            wait(lambda: (i := self.watched(web)) and i["state"] == "up" and i["ports"] == [APP2], 20, "for the web app")
            wait(lambda: state(job) == "up" and state(sql) == "up", 10)
            wait(lambda: self.watched(web)["mem"], 25, "for its memory")
            self.assertGreaterEqual(self.watched(web)["mem"], 10_000_000)
            self.assertNotIn("hunter2", json.dumps(api("GET", "/watch")))
            key = self.watched(job)["key"]
            self.assertIn("hello", api("GET", f"/watch/log?key={key}&container={job}")["text"])
            self.assertEqual(api("GET", f"/watch/log?key={key}&container={web}", ok=False)[0], 404)
            # Stopped on purpose: no alarm. Crashed: an alarm, with the reason.
            run("stop", web)
            run("exec", job, "touch", "/tmp/die")
            wait(lambda: state(job) == "down", 15, "for the crash")
            self.assertIn("error code 3", self.watched(job)["note"])
            wait(lambda: state(web) == "stopped", 10)
            wait(lambda: self.notes(job) == [f"{job} is down"], 5)
            run("start", job, web)
            wait(lambda: state(job) == "up" and state(web) == "up", 15)
            wait(lambda: self.notes(job) == [f"{job} is down", f"{job} is back"], 5)
            self.assertEqual(self.notes(web), [])
            self.assertEqual(run("logs", sql), "")
            run("rm", "-f", job)
            wait(lambda: not self.watched(job), 10)
        finally:
            subprocess.run(["docker", "rm", "-f", web, job, sql], capture_output=True)
