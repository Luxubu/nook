"""Copies a repo's default branch to GitHub (or another git host). One way, and never by force."""
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import config, db, gitops

RETRY = 900      # how often to try again what didn't work, in seconds
LIMIT = 1800     # the longest one push may take
_wake, _stop = threading.Event(), threading.Event()
_asked = set()   # repos whose "Back up now" was clicked
SSH = "ssh -oBatchMode=yes -oConnectTimeout=20"


def check_url(url):
    url = gitops.check_import_url(url)
    if url.startswith("http://"):
        raise gitops.GitError("Use an https:// or git@ address, so your code is encrypted on its way.")
    if re.match(r"https://[^/]*@", url):
        raise gitops.GitError("Leave the user name and password out of the address. Nook uses this Mac's own GitHub sign-in.")
    if url.startswith("/") and config.DATA in (Path(url).resolve(), *Path(url).resolve().parents):
        raise gitops.GitError("That is one of Nook's own folders. Choose a place outside Nook.")
    return url


def is_public(url):
    """True if anyone can read the repo at this address without signing in."""
    if not url.startswith("https://"):
        return False
    try:
        return subprocess.run([config.GIT, "-c", "credential.helper=", "ls-remote", "--", url, "HEAD"], timeout=20, cwd="/",
                              capture_output=True, stdin=subprocess.DEVNULL, env=gitops.env(GIT_ASKPASS="/usr/bin/false")).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def explain(said):
    said = re.sub(r"://[^/@\s]+@", "://", said).strip()
    for pattern, words in (
        (r"non-fast-forward|fetch first|stale info", "The backup has commits that aren't in Nook, so Nook left it alone. Pull them into your working copy, push to Nook, then back up again."),
        (r"Could not resolve host|Failed to connect|Couldn't connect|timed out|Connection (refused|reset)|unable to access.*(50\d|SSL)", "Nook couldn't reach the backup. It will try again by itself."),
        (r"Repository not found|does not appear to be a git repository|repository .* not found|does not exist", "There is no repo at that address, or this Mac's sign-in can't see it."),
        (r"Authentication failed|could not read (Username|Password)|Permission denied|terminal prompts disabled|Permission to .* denied|error: 403", "This Mac's sign-in wasn't accepted. In a terminal, run “gh auth login”, then “gh auth setup-git”."),
    ):
        if re.search(pattern, said, re.I):
            return words
    lines = [x for x in said.splitlines() if x.strip()]
    return "\n".join(lines[-6:])[:800] or "The backup didn't work."


def head(repo):
    branch = gitops.head(repo)
    return branch, gitops.try_resolve(repo, f"refs/heads/{branch}")


def push(repo, url, branch, sha):
    """Raises GitError if it didn't work."""
    p = subprocess.Popen([config.GIT, "--git-dir", str(gitops.path(repo)), "push", "--no-verify", "--", url, f"{sha}:refs/heads/{branch}"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                         env=gitops.env(GIT_SSH_COMMAND=SSH, GIT_ASKPASS="/usr/bin/false"))
    try:
        out = p.communicate(timeout=LIMIT)[0].decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        raise gitops.GitError("The backup took too long. Nook will try again by itself.")
    if p.returncode:
        raise gitops.GitError(explain(out))


def _save(b, **fields):
    # Not if the address was changed, or the backup turned off, in the meantime.
    db.ex(f"UPDATE backups SET {', '.join(k + '=?' for k in fields)} WHERE repo_id=? AND url=?", *fields.values(), b["repo_id"], b["url"])


def sync(b):
    branch, sha = head(b["name"])
    if not sha:
        return _save(b, status="failed", error="This repo has no commits yet.", tried=time.time())
    _save(b, status="running", error=None, tried=time.time())
    try:
        push(b["name"], b["url"], branch, sha)
        _save(b, status="ok", sha=sha, branch=branch, saved=time.time())
    except Exception as e:
        _save(b, status="failed", error=str(e))


def look():
    for b in db.q("SELECT b.*,r.name FROM backups b JOIN repos r ON r.id=b.repo_id WHERE r.status='ready'"):
        try:
            asked = b["repo_id"] in _asked
            _asked.discard(b["repo_id"])
            branch, sha = head(b["name"])
            if asked or b["auto"] and sha and (sha, branch) != (b["sha"], b["branch"]):
                sync(b)
        except Exception as e:  # one broken repo must not stop the others
            print(f"backup of {b['name']}: {e!r}", file=sys.stderr)


def _loop():
    while not _stop.is_set():
        _wake.clear()
        try:
            look()
        except Exception as e:
            print(f"backup: {e!r}", file=sys.stderr)
        _wake.wait(RETRY)


def ask(repo_id):
    _asked.add(repo_id)
    db.ex("UPDATE backups SET status='running', error=NULL WHERE repo_id=?", repo_id)
    _wake.set()


def changed():
    """Something was pushed: back up whatever is behind."""
    _wake.set()


def info(repo):
    b = db.one("SELECT url,auto,status,error,sha,branch,saved FROM backups WHERE repo_id=?", repo["id"])
    if b:
        b["auto"] = bool(b["auto"])
        branch, sha = head(repo["name"])
        b["behind"] = bool(sha) and (sha, branch) != (b["sha"], b["branch"])
        b["target"] = branch
    return b


def start():
    _stop.clear()
    db.ex("UPDATE backups SET status='waiting' WHERE status='running'")
    threading.Thread(target=_loop, daemon=True).start()


def shutdown():
    _stop.set()
    _wake.set()
