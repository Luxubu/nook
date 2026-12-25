"""What the code pages show. A commit never changes, so each answer is worked out once and kept ready to send."""
import json
import os
import re
import sys
import threading

from . import gitops, render
from .cache import Cache

IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
          ".svg": "image/svg+xml", ".ico": "image/x-icon", ".avif": "image/avif"}
_pages = Cache(64_000_000, len)


def _keep(kind, repo, sha, path, make):
    return _pages.get((kind, gitops.identity_of(repo), sha, path),
                      lambda: json.dumps(make(), ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"))


def tree(repo, sha, folder):
    folder = gitops.clean_path(folder)

    def make():
        items = gitops.tree(repo, sha, folder)
        changes = gitops.last_changes(repo, sha, folder, [i["name"] for i in items])
        for i in items:
            i["change"] = changes.get(i["name"])
        out = {"items": items, "sha": sha, "commit": gitops.log(repo, sha, count=1)[0], "readme": None}
        readme = next((i["name"] for i in items if i["type"] == "blob" and re.fullmatch(r"readme(\.md|\.markdown|\.txt)?", i["name"], re.I)), None)
        if readme:
            text = gitops.blob(repo, sha, f"{folder}/{readme}" if folder else readme, render.MAX).decode("utf-8", "replace")
            md = readme.lower().endswith(("md", "markdown"))
            out["readme"] = {"name": readme, "html": render.markdown(text) if md else None, "text": None if md else text}
        return out
    return _keep("tree", repo, sha, folder, make)


def file(repo, sha, path):
    def make():
        data = gitops.blob(repo, sha, path)
        ext = os.path.splitext(path)[1].lower()
        out = {"path": path, "sha": sha, "size": len(data), "kind": "text", "commit": next(iter(gitops.log(repo, sha, path, count=1)), None)}
        if ext in IMAGES and ext != ".svg":
            out["kind"] = "image"
        elif b"\0" in data[:8000]:
            out["kind"] = "binary"
        elif len(data) > 2 * render.MAX:
            out["kind"] = "large"
        else:
            text = data.decode("utf-8", "replace")
            out.update(lines=render.code_lines(path, text), text=text, editable=_utf8(data))
            if ext in (".md", ".markdown"):
                out["html"] = render.markdown(text)
            if ext == ".svg":
                out["image"] = True
        return out
    return _keep("file", repo, sha, path, make)


def _utf8(data):
    try:
        data.decode("utf-8")
        return b"\r\n" not in data  # the browser editor would change Windows line endings
    except UnicodeDecodeError:
        return False


def commit(repo, sha, runs):
    """The runs are the one part that changes, so they are added to the kept answer each time."""
    kept = _keep("commit", repo, sha, "", lambda: gitops.commit(repo, sha))
    return kept[:-1] + b',"runs":' + json.dumps(runs, ensure_ascii=False).encode() + b"}"


def changes(repo, a, b):
    """Everything that differs between two commits."""
    return _keep("changes", repo, b, a, lambda: {"files": gitops.diff(repo, a, b)})


def warm(repo, sha=None):
    """Get a repo's front page ready before anyone opens it."""
    def go():
        try:
            at = sha or gitops.try_resolve(repo, "HEAD")
            if at:
                tree(repo, at, "")
        except Exception as e:
            print(f"warm {repo}: {e!r}", file=sys.stderr)
    threading.Thread(target=go, daemon=True).start()
