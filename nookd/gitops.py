"""All git access. Repos are ordinary bare repositories, so nothing is locked into Nook."""
import contextlib
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import config
from .cache import Cache

ZERO = "0" * 40
HEX = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


class GitError(Exception):
    pass


def valid_name(name):
    return bool(NAME_RE.fullmatch(name or "")) and not name.lower().endswith((".git", ".lock", ".")) and ".." not in name


def path(repo):
    return config.REPOS / f"{repo}.git"


def env(**extra):
    e = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    e.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="en_US.UTF-8", **extra)
    return e


def run(repo, *args, stdin=None, extra_env=None, check=True, limit=None):
    cmd = [config.GIT, "-c", "core.quotepath=off", "--git-dir", str(path(repo)), *args]
    p = subprocess.run(cmd, input=stdin, capture_output=True, env=env(**(extra_env or {})))
    if check and p.returncode:
        raise GitError(p.stderr.decode("utf-8", "replace").strip() or "Git could not do that.")
    return p.stdout if limit is None else p.stdout[:limit]


def text(repo, *args, **kw):
    return run(repo, *args, **kw).decode("utf-8", "replace")


HOOK = """#!/bin/sh
# Tells Nook about pushed commits. Works even if Nook is closed: it catches up on start.
spool={spool}
name=$(basename "$PWD" .git)
tmp=$(mktemp "$spool/.tmp.XXXXXXXX") || exit 0
{{ echo "$name"; cat; }} > "$tmp"
mv "$tmp" "$spool/$(date +%s)-$(basename "$tmp" | cut -c6-).push"
"""


def hook():
    return HOOK.format(spool=shlex.quote(str(config.SPOOL)))


def setup(repo):
    file = path(repo) / "hooks" / "post-receive"
    file.parent.mkdir(exist_ok=True)
    for sample in file.parent.glob("*.sample"):
        sample.unlink()
    file.write_text(hook())
    file.chmod(0o755)
    # A global core.hooksPath would otherwise silently disable our hook.
    run(repo, "config", "core.hooksPath", "hooks")
    run(repo, "config", "http.receivepack", "true")


def create(repo):
    p = subprocess.run([config.GIT, "init", "-q", "--bare", "-b", "main", str(path(repo))], capture_output=True, env=env())
    if p.returncode:
        raise GitError(p.stderr.decode())
    setup(repo)


def check_import_url(url):
    url = (url or "").strip()
    if re.match(r"^(https?|ssh)://[^\s-]", url) or re.match(r"^[\w.]+@[\w.-]+:[^\s-]\S*$", url):
        return url
    local = Path(url).expanduser()
    if url and local.is_absolute() and local.is_dir():
        return str(local)
    raise GitError("Use an https:// or git@ address, or the full path of a folder on this Mac.")


def import_from(repo, url):
    p = subprocess.run([config.GIT, "clone", "-q", "--bare", "--", url, str(path(repo))],
                       capture_output=True, env=env(GIT_SSH_COMMAND="ssh -oBatchMode=yes"))
    if p.returncode:
        shutil.rmtree(path(repo), ignore_errors=True)
        msg = p.stderr.decode("utf-8", "replace").strip()
        raise GitError(re.sub(r"://[^/@\s]+@", "://", msg) or "The import failed.")
    # Standalone copy: forget where it came from, so nothing can be pushed back by accident.
    run(repo, "remote", "remove", "origin", check=False)
    setup(repo)


def to_trash(repo):
    if path(repo).exists():
        shutil.move(path(repo), config.TRASH / f"{repo}-{int(time.time())}.git")


# ---------- reading ----------

_kept = Cache(4000)  # answers about one commit
_refs = {}            # repo -> (what its files looked like, what they said)


def identity_of(repo):
    """Tells a repo apart from an earlier one with the same name."""
    st = os.stat(path(repo))
    return repo, st.st_ino, getattr(st, "st_birthtime", 0)


def _stamp(repo):
    """Changes whenever a branch, a tag or HEAD does: git replaces those files, it never edits them."""
    root, out = path(repo), []

    def add(f):
        try:
            st = os.stat(f)
            out.append((str(f), st.st_mtime_ns, st.st_ino, st.st_size))
            return True
        except OSError:
            return False
    for f in ("", "HEAD", "packed-refs", "reftable/tables.list"):
        add(root / f)
    folders = [root / "refs"]
    while folders:
        f = folders.pop()
        if add(f):
            with contextlib.suppress(OSError), os.scandir(f) as entries:
                for e in entries:
                    if e.is_dir(follow_symlinks=False):
                        folders.append(e.path)
                    else:
                        add(e.path)
    return sorted(out)


def refs(repo):
    """{"head": full name of the default branch, "ids": {full name: commit}, "branches": [...], "tags": [...]}"""
    stamp = _stamp(repo)  # taken before reading, so a change in between is noticed next time
    old = _refs.get(repo)
    if old and old[0] == stamp:
        return old[1]
    out = text(repo, "for-each-ref", "--sort=-committerdate", "--format=%(refname)%1f%(objectname)%1f%(objecttype)%1f"
               "%(*objectname)%1f%(*objecttype)%1f%(committerdate:unix)%1f%(subject)", check=False)
    res = {"head": text(repo, "symbolic-ref", "--quiet", "HEAD", check=False).strip(), "ids": {}, "branches": [], "tags": []}
    for line in out.splitlines():
        ref, oid, kind, inner, inner_kind, when, subject = line.split("\x1f", 6)
        sha = oid if kind == "commit" else inner if inner_kind == "commit" else None
        if sha:
            res["ids"][ref] = sha
        for name, start in (("branches", "refs/heads/"), ("tags", "refs/tags/")):
            if ref.startswith(start):
                res[name].append(dict(name=ref[len(start):], sha=sha or oid, time=int(when or 0), subject=subject))
    _refs[repo] = (stamp, res)
    return res


def head(repo):
    name = refs(repo)["head"]
    if not name:
        raise GitError("This repo has no default branch.")
    return name.removeprefix("refs/heads/")


def set_head(repo, branch):
    resolve(repo, f"refs/heads/{branch}")
    run(repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")


def resolve(repo, ref):
    """Return the commit id for a branch, tag or id; raises if there is none."""
    known = refs(repo)
    names = [known["head"]] if ref == "HEAD" else [ref] if ref.startswith("refs/") else [f"refs/tags/{ref}", f"refs/heads/{ref}"]
    if not HEX.fullmatch(ref):
        for name in names:
            if name in known["ids"]:
                return known["ids"][name]
        return _ask(repo, ref)
    return _kept.get(("id", identity_of(repo), ref), lambda: _ask(repo, ref))


def _ask(repo, ref):
    out = text(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}", check=False).strip()
    if not HEX.fullmatch(out):
        raise GitError(f"There is no branch, tag or commit called “{ref}”.")
    return out


def try_resolve(repo, ref):
    try:
        return resolve(repo, ref)
    except GitError:
        return None


FMT = "%H%x1f%an%x1f%ae%x1f%at%x1f%s%x1f%b%x1f%P%x1e"


def _commits(out):
    rows = []
    for rec in out.split("\x1e"):
        rec = rec.strip("\n")
        if rec:
            h, an, ae, at, s, b, p = rec.split("\x1f")
            rows.append(dict(sha=h, author=an, time=int(at), subject=s, body=b.strip(), parents=p.split()))
    return rows


def log(repo, ref, file=None, skip=0, count=30):
    sha = resolve(repo, ref)
    rows = _kept.get(("log", identity_of(repo), sha, file, int(skip), int(count)), lambda: _log(repo, sha, file, skip, count))
    return [dict(r) for r in rows]


def _log(repo, sha, file, skip, count):
    args = ["log", f"--format={FMT}", f"--skip={int(skip)}", f"-n{int(count)}", sha, "--"]
    if file:
        args.append(f":(literal){file}")
    return _commits(text(repo, *args))


def branches(repo):
    known = refs(repo)
    return {k: [dict(b) for b in known[k]] for k in ("branches", "tags")}


def delete_branch(repo, name, seen=None):
    if name == head(repo):
        raise GitError("The default branch can't be deleted.")
    resolve(repo, f"refs/heads/{name}")
    run(repo, "update-ref", "-d", f"refs/heads/{name}", *([seen] if seen else []))


def clean_path(p):
    p = (p or "").strip("/")
    if p and any(part in ("", ".", "..") for part in p.split("/")) or "\0" in p:
        raise GitError("That path isn't valid.")
    return p


def tree(repo, ref, folder=""):
    sha, folder = resolve(repo, ref), clean_path(folder)
    return [dict(i) for i in _kept.get(("tree", identity_of(repo), sha, folder), lambda: _tree(repo, sha, folder))]


def _tree(repo, sha, folder):
    spec = f"{sha}:{folder}" if folder else f"{sha}^{{tree}}"
    out = run(repo, "ls-tree", "-z", "-l", "--end-of-options", spec)
    items = []
    for rec in out.split(b"\0"):
        if rec:
            meta, name = rec.split(b"\t", 1)
            mode, kind, _, size = meta.split()
            items.append(dict(name=name.decode("utf-8", "replace"), type=kind.decode(), mode=mode.decode(),
                              size=int(size) if size != b"-" else None))
    items.sort(key=lambda i: (i["type"] != "tree", i["name"].lower()))
    return items


def files(repo, sha, folder):
    """Names of the files directly inside a folder ([] if the folder doesn't exist)."""
    try:
        return [i["name"] for i in tree(repo, sha, folder) if i["type"] == "blob"]
    except GitError:
        return []


def last_changes(repo, ref, folder, names):
    """Latest commit for each entry in a folder, from one walk of recent history."""
    folder = clean_path(folder)
    prefix = folder + "/" if folder else ""
    args = ["log", "-n1500", "--format=%x1e%H%x1f%at%x1f%s", "--name-only", "-m", "--first-parent", resolve(repo, ref), "--"]
    if folder:
        args.append(f":(literal){folder}")
    found, want = {}, set(names)
    for rec in text(repo, *args).split("\x1e")[1:]:
        lines = rec.split("\n")
        sha, at, subject = lines[0].split("\x1f", 2)
        for f in lines[1:]:
            if f.startswith(prefix):
                top = f[len(prefix):].split("/", 1)[0]
                if top in want and top not in found:
                    found[top] = dict(sha=sha, time=int(at), subject=subject)
        if len(found) == len(want):
            break
    return found


def blob(repo, ref, file, limit=None):
    sha = resolve(repo, ref)
    file = clean_path(file)
    if text(repo, "cat-file", "-t", f"{sha}:{file}", check=False).strip() != "blob":
        raise GitError(f"There is no file called “{file}” here.")
    return run(repo, "cat-file", "blob", f"{sha}:{file}", limit=limit)


def count_commits(repo, ref):
    sha = resolve(repo, ref)
    return _kept.get(("count", identity_of(repo), sha), lambda: int(text(repo, "rev-list", "--count", sha).strip()))


MAX_FILE_LINES, MAX_TOTAL_LINES = 1500, 12000


def commit(repo, sha):
    sha = resolve(repo, sha)
    info = _commits(text(repo, "log", "-n1", f"--format={FMT}", sha))[0]
    out = text(repo, "show", "--format=", "--patch", "--no-color", "--no-ext-diff", "--no-textconv", "-M", "-m",
               "--first-parent", sha)
    info["files"] = parse_diff(out)
    return info


def merge_base(repo, a, b):
    """The newest commit both have, or None if they share no history."""
    return _kept.get(("base", identity_of(repo), a, b), lambda: text(repo, "merge-base", a, b, check=False).split("\n")[0] or None)


def distance(repo, base, sha):
    """(commits only in sha, commits only in base)."""
    def ask():
        behind, ahead = text(repo, "rev-list", "--left-right", "--count", f"{base}...{sha}").split()
        return int(ahead), int(behind)
    return _kept.get(("distance", identity_of(repo), base, sha), ask)


def commits_between(repo, base, sha, count):
    return [dict(c) for c in _kept.get(("between", identity_of(repo), base, sha, count),
                                       lambda: _commits(text(repo, "log", f"--format={FMT}", f"-n{int(count)}", sha, f"^{base}", "--")))]


def diff(repo, a, b):
    return parse_diff(text(repo, "diff-tree", "-r", "-p", "--no-color", "--no-ext-diff", "--no-textconv", "-M", a, b))


def changed_files(repo, branch, old, new):
    """Every file a push changed, added or removed, or None if that can't be told. A new branch is compared
    with where it left the default branch."""
    if set(old) == {"0"}:
        top = try_resolve(repo, "HEAD") if branch != head(repo) else None
        old = merge_base(repo, top, new) if top else None
        if not old:
            return None
    try:
        return [f for f in text(repo, "diff-tree", "-r", "-z", "--name-only", "--no-renames", old, new).split("\0") if f]
    except GitError:
        return None


def try_merge(repo, into, sha):
    """(the merged files as a tree, []) or (None, the files that conflict). Changes no branch."""
    def ask():
        p = subprocess.run([config.GIT, "--git-dir", str(path(repo)), "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", into, sha],
                           capture_output=True, env=env())
        names = p.stdout.decode("utf-8", "replace").split("\0")
        if p.returncode == 0:
            return names[0].strip(), []
        if p.returncode == 1:
            return None, sorted({n for n in names[1:] if n})
        raise GitError(p.stderr.decode("utf-8", "replace").strip() or "Git couldn't compare these branches.")
    return _kept.get(("merge", identity_of(repo), into, sha), ask)


def preview(repo, into, sha, merged):
    """A commit with what a merge would give, on no branch, so its files can be read. Same input, same id."""
    who = dict(GIT_AUTHOR_NAME="Nook", GIT_AUTHOR_EMAIL="nook@localhost", GIT_COMMITTER_NAME="Nook", GIT_COMMITTER_EMAIL="nook@localhost",
               GIT_AUTHOR_DATE="@0 +0000", GIT_COMMITTER_DATE="@0 +0000")
    return _kept.get(("preview", identity_of(repo), into, sha),
                     lambda: text(repo, "commit-tree", merged, "-p", into, "-p", sha, stdin=b"What a merge would give", extra_env=who).strip())


def parse_diff(out):
    files_, cur, total, in_hunk = [], None, 0, False
    old = new = 0
    for line in out.split("\n"):
        if line.startswith("diff --git "):
            m = re.match(r'diff --git "?a/(.*?)"? "?b/(.*?)"?$', line)
            cur = dict(path=m.group(2) if m else "", old=None, status="modified", adds=0, dels=0, lines=[], binary=False, cut=False)
            files_.append(cur)
            in_hunk = False
        elif cur is None:
            continue
        elif not in_hunk and not line.startswith("@@"):
            if line.startswith("new file"):
                cur["status"] = "added"
            elif line.startswith("deleted file"):
                cur["status"] = "deleted"
            elif line.startswith("rename from "):
                cur["status"], cur["old"] = "renamed", line[12:]
            elif line.startswith("rename to "):
                cur["path"] = line[10:]
            elif line.startswith("+++ b/"):
                cur["path"] = line[6:].rstrip("\t")
            elif line.startswith("Binary files"):
                cur["binary"] = True
        elif line.startswith("@@"):
            in_hunk = True
            m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)", line)
            old, new = int(m.group(1)), int(m.group(2))
            cur["lines"].append(["@", None, None, m.group(3).strip()])
        else:
            kind = line[:1]
            if kind == "+":
                cur["adds"] += 1
            elif kind == "-":
                cur["dels"] += 1
            elif kind != " ":
                continue  # "\ No newline at end of file" and the final blank
            total += 1
            if len(cur["lines"]) >= MAX_FILE_LINES or total > MAX_TOTAL_LINES:
                cur["cut"] = True
            else:
                cur["lines"].append([kind, old if kind != "+" else None, new if kind != "-" else None, line[1:]])
            old += kind != "+"
            new += kind != "-"
    return files_


# ---------- writing ----------

def identity():
    def get(key, default):
        p = subprocess.run([config.GIT, "config", "--global", "--get", key], capture_output=True, env=env())
        return p.stdout.decode().strip() or default
    return get("user.name", "Nook"), get("user.email", "nook@localhost")


def write_files(repo, branch, changes, message, expect=None):
    """Commit {path: bytes or None (delete)} on a branch. Returns (old sha, new sha)."""
    if subprocess.run([config.GIT, "check-ref-format", f"refs/heads/{branch}"], capture_output=True).returncode or branch.startswith("-"):
        raise GitError(f"“{branch}” isn't a valid branch name.")
    parent = try_resolve(repo, f"refs/heads/{branch}")
    if parent is None and branches(repo)["branches"]:
        raise GitError(f"There is no branch called “{branch}”.")
    if expect and parent != expect:
        raise GitError("This branch changed while you were editing. Copy your text, reload the page and try again.")
    name, email = identity()
    with tempfile.TemporaryDirectory(dir=config.DATA) as tmp:
        e = dict(GIT_INDEX_FILE=f"{tmp}/index", GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email,
                 GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email)
        if parent:
            run(repo, "read-tree", parent, extra_env=e)
        for file, content in changes.items():
            file = clean_path(file)
            if not file or ".git" in file.lower().split("/"):
                raise GitError("That file name isn't valid.")
            if content is None:
                if not parent or not text(repo, "ls-tree", parent, "--", f":(literal){file}", check=False).strip():
                    raise GitError(f"There is no file called “{file}” here.")
                # mode 0 means remove; "--force-remove" would need a checked-out folder
                run(repo, "update-index", "-z", "--index-info", stdin=f"0 {ZERO}\t{file}\0".encode(), extra_env=e)
                continue
            mode = "100644"
            if parent:
                cur = text(repo, "ls-tree", parent, "--", f":(literal){file}", check=False).split()
                if cur and cur[0] in ("100755",):
                    mode = cur[0]
            oid = text(repo, "hash-object", "-w", "--stdin", stdin=content).strip()
            run(repo, "update-index", "--add", "--cacheinfo", f"{mode},{oid},{file}", extra_env=e)
        new_tree = text(repo, "write-tree", extra_env=e).strip()
        if parent and new_tree == text(repo, "rev-parse", f"{parent}^{{tree}}").strip():
            raise GitError("Nothing changed, so there is nothing to save.")
        args = ["commit-tree", new_tree] + (["-p", parent] if parent else [])
        new = text(repo, *args, stdin=message.encode(), extra_env=e).strip()
    run(repo, "update-ref", f"refs/heads/{branch}", new, parent or ZERO)
    return parent or ZERO, new


def merge(repo, source, sha, into, into_sha):
    """Put one branch's commits on another. The ids are what the person looked at: if either moved since, nothing happens.
    Returns the new commit of the branch that was merged into."""
    for name, seen in ((source, sha), (into, into_sha)):
        if try_resolve(repo, f"refs/heads/{name}") != seen:
            raise GitError(f"The branch {name} changed since you opened this page. Look at it again, then merge.")
    base = merge_base(repo, into_sha, sha)
    if base == sha:
        raise GitError(f"{into} already has everything in {source}.")
    if base is None:
        raise GitError("These branches have no history in common, so they can't be merged here.")
    if base == into_sha:
        new = sha    # nothing happened on the other side: the same commits, which are already tested
    else:
        tree_, conflicts = try_merge(repo, into_sha, sha)
        if tree_ is None:
            raise GitError("Both branches changed the same lines, so this has to be merged by hand.")
        name, email = identity()
        said = f"Merge branch '{source}'" + ("" if into == head(repo) else f" into {into}")
        new = text(repo, "commit-tree", tree_, "-p", into_sha, "-p", sha, stdin=said.encode(),
                   extra_env=dict(GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email)).strip()
    p = subprocess.run([config.GIT, "--git-dir", str(path(repo)), "update-ref", f"refs/heads/{into}", new, into_sha], capture_output=True, env=env())
    if p.returncode:    # a push arrived in this very moment
        raise GitError(f"The branch {into} changed since you opened this page. Look at it again, then merge.")
    return new


def checkout(repo, sha, dest):
    """A private copy for one job. --no-hardlinks keeps jobs away from the hosted repo's own files."""
    steps = [
        [config.GIT, "clone", "-q", "--no-hardlinks", "--no-checkout", str(path(repo)), str(dest)],
        [config.GIT, "-C", str(dest), "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", sha],
        [config.GIT, "-C", str(dest), "remote", "set-url", "origin", f"http://localhost:{config.PORT}/{repo}.git"],
    ]
    for cmd in steps:
        p = subprocess.run(cmd, capture_output=True, env=env())
        if p.returncode:
            raise GitError(p.stderr.decode("utf-8", "replace").strip())
