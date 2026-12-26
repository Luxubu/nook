"""Which starters Nook offers for a repo, and in which order."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="nook starters ")).resolve()

os.environ["NOOK_DATA"] = str(TMP / "data")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nookd import config, gitops, templates, workflow  # noqa: E402

VITE = {"scripts": {"dev": "vite", "build": "tsc -b && vite build"}, "devDependencies": {"vite": "^8.0.0"}}
HEAD = """name: {}

# Runs when you push to main, or when you press Run.
on:
  push:
    branches: [main]
  workflow_dispatch:

jobs:
"""
NODE_TEST = """  test:
    runs-on: docker
    container: node:22-slim
    steps:
      - run: npm install
      - run: npm test
"""
GENERIC_TEST = """  test:
    runs-on: docker
    container: debian:12-slim
    steps:
      - run: echo 'Replace this with your test command'
"""
DOCKER = """
  deploy:
    needs: test
    deploy:
      type: docker
      port: 3000
      container-port: 8000   # the port your app listens on inside the container
      health: /
"""
SITE = """  deploy:
    deploy:
      type: static
      port: 3000
      folder: .
"""


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


class Starters(unittest.TestCase):
    def setUp(self):
        if config.DATA == Path("~/.nook").expanduser().resolve():
            self.fail("These tests delete repos, so they must not run on the real ~/.nook.")
        config.ensure_dirs()
        shutil.rmtree(gitops.path("r"), ignore_errors=True)
        gitops.create("r")

    def starters(self, *names, package=None):
        files = {n: b"x" for n in names}
        if package is not None:
            files["package.json"] = package if isinstance(package, bytes) else json.dumps(package).encode()
        sha = gitops.write_files("r", "main", files, "files")[1]
        items = templates.suggest("r", sha, "main", 3000)
        for i in items:
            workflow.parse(i["yaml"])  # Nook must accept everything it offers
        return items

    def vite(self, *names, package=VITE):
        """The starter for a Vite project, and the commands it runs."""
        items = self.starters("index.html", *names, package=package)
        self.assertEqual([i["title"] for i in items], ["Build and publish", "Test", "Test and deploy"])
        self.assertEqual([i["match"] for i in items], [True, False, False])
        job = workflow.parse(items[0]["yaml"])["jobs"]["deploy"]
        self.assertEqual((job["deploy"]["type"], job["deploy"]["folder"], job["deploy"]["port"]), ("static", "dist", 3000))
        return items[0], [s["run"] for s in job["steps"]]

    def unchanged(self, items, test, order):
        """Exactly the starters from before Vite projects had their own."""
        bodies = {"Test": test, "Test and deploy": test + DOCKER, "Publish site": SITE}
        self.assertEqual([i["title"] for i in items], order)
        self.assertEqual([i["match"] for i in items], [True, False, False])
        for i in items:
            self.assertEqual(i["yaml"], HEAD.format(i["title"]) + bodies[i["title"]])

    def test_vite_is_built_before_it_is_published(self):
        item, runs = self.vite()
        self.assertEqual(runs, ["npm install", "npm run build"])
        self.assertEqual(item["text"], "Build your Vite project and serve the result on this Mac.")

    def test_vite_with_tests_and_a_lockfile(self):
        item, runs = self.vite("package-lock.json", package={**VITE, "scripts": {**VITE["scripts"], "test": "vitest"}})
        self.assertEqual(runs, ["npm ci", "npm test", "npm run build"])
        self.assertEqual(item["text"], "Run your tests, then build your Vite project and serve the result on this Mac.")

    def test_npms_placeholder_is_not_a_test(self):
        placeholder = 'echo "Error: no test specified" && exit 1'
        _, runs = self.vite(package={**VITE, "scripts": {**VITE["scripts"], "test": placeholder}})
        self.assertEqual(runs, ["npm install", "npm run build"])

    def test_vite_without_a_build_script(self):
        _, runs = self.vite(package={"dependencies": {"vite": "^8.0.0"}})
        self.assertEqual(runs, ["npm install", "npx vite build"])

    def test_plain_html_is_unchanged(self):
        self.unchanged(self.starters("index.html"), GENERIC_TEST, ["Publish site", "Test", "Test and deploy"])

    def test_plain_html_with_npm_tools_is_unchanged(self):
        for package in ({"devDependencies": {"prettier": "^3.0.0"}}, {"devDependencies": {"vitest": "^4.0.0"}}):
            self.unchanged(self.starters("index.html", "vite.config.js", package=package), NODE_TEST, ["Publish site", "Test", "Test and deploy"])

    def test_dockerfile_is_unchanged_even_with_vite(self):
        order = ["Test and deploy", "Test", "Publish site"]
        self.unchanged(self.starters("Dockerfile"), GENERIC_TEST, order)
        self.unchanged(self.starters("Dockerfile", "index.html", package=VITE), NODE_TEST, order)

    def test_vite_without_a_root_page_is_unchanged(self):
        self.unchanged(self.starters(package=VITE), NODE_TEST, ["Test", "Test and deploy", "Publish site"])

    def test_a_broken_package_file_is_not_vite(self):
        for package in (b"{", b"\xff\xfe\x00", b"[]", b"null", b'{"devDependencies": ["vite"], "scripts": 1}'):
            with self.subTest(package):
                self.unchanged(self.starters("index.html", package=package), NODE_TEST, ["Publish site", "Test", "Test and deploy"])


if __name__ == "__main__":
    unittest.main()
