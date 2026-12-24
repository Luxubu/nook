"""./nook install and ./nook uninstall: start Nook at each login, and again if it stops."""
import os
import plistlib
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from . import config

LABEL = "local.nook"
AGENT = Path.home() / f"Library/LaunchAgents/{LABEL}.plist"
ROOT = Path(__file__).resolve().parent.parent
LOG = config.DATA / "nook.log"
ME = f"gui/{os.getuid()}"


def shell_path():
    """The PATH of a new Terminal window, so Mac jobs find the same tools as you do."""
    shell = os.environ.get("SHELL", "/bin/zsh")
    try:
        out = subprocess.run([shell, "-lic", 'printf "\\nNOOKPATH=%s\\n" "$PATH"'], capture_output=True, timeout=20, stdin=subprocess.DEVNULL,
                             env={"HOME": str(Path.home()), "USER": os.environ.get("USER", ""), "SHELL": shell, "TERM": "dumb", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
        found = re.findall(r"^NOOKPATH=(.+)$", out.stdout.decode("utf-8", "replace"), re.M)
    except (OSError, subprocess.TimeoutExpired):
        found = []
    return found[-1] if found else "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


def answers():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{config.PORT}/api/status", timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


def loaded():
    return subprocess.run(["launchctl", "print", f"{ME}/{LABEL}"], capture_output=True).returncode == 0


def bootout():
    subprocess.run(["launchctl", "bootout", f"{ME}/{LABEL}"], capture_output=True)
    for _ in range(60):   # it finishes what it is doing first
        if not loaded():
            return
        time.sleep(0.5)


def install():
    if loaded():
        bootout()
    elif answers():
        sys.exit("Nook is already running. Stop it first (Ctrl-C where you started it), then run this again.")
    config.ensure_dirs()
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    with open(AGENT, "wb") as f:
        plistlib.dump({
            "Label": LABEL, "ProgramArguments": ["/bin/bash", str(ROOT / "nook")], "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
            "ExitTimeOut": 40, "ProcessType": "Interactive", "StandardOutPath": str(LOG), "StandardErrorPath": str(LOG),
            "EnvironmentVariables": {"PATH": shell_path(), "LANG": "en_US.UTF-8"},
        }, f)
    p = subprocess.run(["launchctl", "bootstrap", ME, str(AGENT)], capture_output=True, text=True)
    if p.returncode:
        sys.exit(f"macOS refused it: {p.stderr.strip()}")
    for _ in range(60):
        if answers():
            print(f"Nook is running at http://localhost:{config.PORT}, and will start at each login.")
            return
        time.sleep(0.5)
    sys.exit(f"Nook didn't start. The reason is in {LOG}")


def uninstall():
    bootout()
    AGENT.unlink(missing_ok=True)
    print("Nook has stopped and no longer starts at login. Start it yourself with ./nook")


if __name__ == "__main__":
    {"install": install, "uninstall": uninstall}[sys.argv[1]]()
