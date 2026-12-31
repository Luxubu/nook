"""Paths and settings. Everything Nook stores lives under one folder (default ~/.nook)."""
import hashlib
import os
import shutil
from pathlib import Path

HOST = "127.0.0.1"
PORT = int(os.environ.get("NOOK_PORT", "4600"))
PHONE = PORT + 4        # where Tailscale brings your phone (see phone.py)
DATA = Path(os.environ.get("NOOK_DATA", "~/.nook")).expanduser().resolve()
PARALLEL_JOBS = int(os.environ.get("NOOK_PARALLEL", "3"))
CHECK = float(os.environ.get("NOOK_CHECK", "15"))     # seconds between looks at your apps
NOTIFY = os.environ.get("NOOK_NOTIFY")               # "off", or a file to write to instead of notifying (for tests)
OPEN = os.environ.get("NOOK_OPEN")                   # a file to write to instead of opening folders (for tests)
PROGRAMS = os.environ.get("NOOK_PROGRAMS", "/Applications:~/Applications").split(":")   # where your editors are
KEYCHAIN = os.environ.get("NOOK_KEYCHAIN")           # a file to use instead of the Mac's Keychain (for tests)
CLOUDFLARE = os.environ.get("NOOK_CLOUDFLARE", "https://api.cloudflare.com/client/v4")
CLOUDFLARED = os.environ.get("NOOK_CLOUDFLARED")     # another cloudflared than the installed one (for tests)
OUTSIDE = os.environ.get("NOOK_OUTSIDE")             # an address to ask instead of the public one (for tests)
TEST = os.environ.get("NOOK_TEST")                   # only see test containers that carry this mark
STATIC = Path(__file__).resolve().parent.parent / "web" / "dist"   # built by web/build.sh

REPOS = DATA / "repos"
SPOOL = DATA / "spool"
LOGS = DATA / "logs"
WORK = DATA / "work"
APPS = DATA / "apps"
TRASH = DATA / "trash"
DB = DATA / "nook.db"

# Names for Docker containers, images and volumes. A second Nook with other data gets its own.
_default = DATA == Path("~/.nook").expanduser().resolve()
PREFIX = "nook" if _default else "nook-" + hashlib.sha1(str(DATA).encode()).hexdigest()[:6]

# The app can be started from places with a bare PATH, so add the usual tool folders.
_extra = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
_path = os.environ.get("PATH", "").split(":")
os.environ["PATH"] = ":".join([p for p in _path if p] + [p for p in _extra if p not in _path])

GIT = shutil.which("git") or "git"
DOCKER = shutil.which("docker") or "docker"
TAILSCALE = os.environ.get("NOOK_TAILSCALE") or shutil.which("tailscale") or shutil.which("/Applications/Tailscale.app/Contents/MacOS/Tailscale")   # another one for tests


def ensure_dirs():
    DATA.mkdir(parents=True, exist_ok=True)
    os.chmod(DATA, 0o700)
    for d in (REPOS, SPOOL, LOGS, WORK, APPS, TRASH):
        d.mkdir(exist_ok=True)
