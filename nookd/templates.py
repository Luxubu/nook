"""Starter pipelines and the example project."""
import json

from . import gitops

_HEAD = """name: {name}

# Runs when you push to {branch}, or when you press Run.
on:
  push:
    branches: [{branch}]
  workflow_dispatch:

jobs:
"""

_TESTS = {
    "node": ("Node.js", "node:22-slim", ["npm ci", "npm test"]),
    "node-nolock": ("Node.js", "node:22-slim", ["npm install", "npm test"]),
    "python": ("Python", "python:3.13-slim", ["pip install -r requirements.txt pytest", "python -m pytest"]),
    "python-project": ("Python", "python:3.13-slim", ["pip install . pytest", "python -m pytest"]),
    "go": ("Go", "golang:1.25", ["go test ./..."]),
    "rust": ("Rust", "rust:1-slim", ["cargo test"]),
    "generic": ("Commands", "debian:12-slim", ["echo 'Replace this with your test command'"]),
}


def _test_job(kind):
    _, image, cmds = _TESTS[kind]
    steps = "".join(f"      - run: {c}\n" for c in cmds)
    return f"  test:\n    runs-on: docker\n    container: {image}\n    steps:\n{steps}"


def _deploy_job(kind, port, needs):
    out = "\n  deploy:\n" if needs else "  deploy:\n"
    if needs:
        out += "    needs: test\n"
    out += f"    deploy:\n      type: {kind}\n      port: {port}\n"
    if kind == "docker":
        out += "      container-port: 8000   # the port your app listens on inside the container\n      health: /\n"
    elif kind == "static":
        out += "      folder: .\n"
    return out


def _package(repo, sha):
    """(dependencies, scripts) from package.json. Both are empty if Nook can't read it."""
    try:
        d = json.loads(gitops.blob(repo, sha, "package.json"))
    except (ValueError, RecursionError, gitops.GitError):
        return {}, {}

    def part(key):
        v = d.get(key) if isinstance(d, dict) else None
        return v if isinstance(v, dict) else {}
    return {**part("dependencies"), **part("devDependencies")}, part("scripts")


def _build_job(install, scripts, port):
    """Build a Vite project and publish the result. It's one job, because jobs don't share files."""
    test = scripts.get("test")
    has_test = bool(test) and "no test specified" not in str(test)  # what npm init writes
    cmds = [install, *(["npm test"] if has_test else []), "npm run build" if scripts.get("build") else "npx vite build"]
    steps = "".join(f"      - run: {c}\n" for c in cmds)
    return has_test, (f"  deploy:\n    runs-on: docker\n    container: {_TESTS['node'][1]}\n    steps:\n{steps}"
                      f"    deploy:\n      type: static\n      port: {port}\n"
                      "      folder: dist   # change this if your build writes to another folder\n")


def suggest(repo, sha, branch, port):
    """Starter pipelines for a repo, best match first."""
    names = set(gitops.files(repo, sha, "")) if sha else set()
    lang = None
    if "package.json" in names:
        lang = "node" if "package-lock.json" in names else "node-nolock"
    elif "requirements.txt" in names:
        lang = "python"
    elif "pyproject.toml" in names or "setup.py" in names:
        lang = "python-project"
    elif "go.mod" in names:
        lang = "go"
    elif "Cargo.toml" in names:
        lang = "rust"
    has_docker, has_site = "Dockerfile" in names, "index.html" in names
    test, label = _test_job(lang or "generic"), _TESTS[lang or "generic"][0]

    def item(id_, title, text, body, good):
        return dict(id=id_, title=title, text=text, yaml=_HEAD.format(name=title, branch=branch) + body, match=good)
    items = [
        item("test", "Test", f"Run your {label} tests on every push." if lang else "Run your own commands on every push.",
             test, bool(lang) and not has_docker and not has_site),
        item("docker", "Test and deploy", "Run tests, then build your Dockerfile and run it on this Mac.",
             test + _deploy_job("docker", port, True), has_docker),
        item("static", "Publish site", "Serve a folder of web pages on this Mac.", _deploy_job("static", port, False),
             has_site and not has_docker),
    ]
    if has_site and not has_docker and "package.json" in names:
        deps, scripts = _package(repo, sha)
        if "vite" in deps:  # its files only work in a browser once they're built
            has_test, body = _build_job(_TESTS[lang][2][0], scripts, port)
            what = "Run your tests, then build your Vite project" if has_test else "Build your Vite project"
            items[-1] = item("build", "Build and publish", f"{what} and serve the result on this Mac.", body, True)
    items.sort(key=lambda i: not i["match"])
    return items


def example(name, port):
    return {
        "README.md": f"""# {name}

A tiny website with a test and a pipeline, so you can see how Nook works.

1. Every push to `main` runs `tests/test_site.py` in Docker.
2. If the test passes, the site goes live at http://localhost:{port}.

**Try it:** open `index.html`, change the heading and save. The site updates by itself.
Then remove the `<h1>` line and save again. The test fails and the old site stays up.
""",
        "index.html": f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{name}</title>
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <main>
    <h1>Hello from {name}</h1>
    <p>Change this page and push. It updates by itself.</p>
  </main>
</body>
</html>
""",
        "style.css": """body {
  margin: 0;
  min-height: 100vh;
  display: grid;
  place-items: center;
  background: #14203a;
  color: #f3f6fc;
  font: 20px/1.5 "Avenir Next", system-ui, sans-serif;
}

main {
  padding: 2rem;
}

h1 {
  margin: 0;
  font-size: clamp(2rem, 7vw, 4.5rem);
  line-height: 1.1;
}
""",
        "tests/test_site.py": """import unittest
from pathlib import Path

PAGE = Path(__file__).parent.parent / "index.html"


class SiteTest(unittest.TestCase):
    def test_has_a_heading(self):
        self.assertIn("<h1>", PAGE.read_text())

    def test_has_a_title(self):
        self.assertIn("<title>", PAGE.read_text())


if __name__ == "__main__":
    unittest.main()
""",
        ".nook/workflows/pipeline.yml": f"""name: Test and publish

# Runs when you push to main, or when you press Run.
on:
  push:
    branches: [main]
  workflow_dispatch:

jobs:
  test:
    runs-on: docker
    container: python:3.13-alpine
    steps:
      - name: Run tests
        run: python -m unittest discover -s tests -v

  deploy:
    needs: test
    deploy:
      type: static
      port: {port}
      folder: .
""",
    }
