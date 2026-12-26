"""Runs the whole suite, with the end-to-end tests in parallel (each gets its own server and ports)."""
import fcntl
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import textwrap
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
HOME = Path(f"/private/tmp/nook-tests-{os.getuid()}")     # everything the tests write, so it can be found again
PORT, STEP = 4700, 5


def alone():
    """Wait for another run of this suite on this Mac, since both would use the same ports. Let go of when this program ends."""
    f = open(f"{HOME}.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Waiting for another run of these tests to finish", flush=True)
        fcntl.flock(f, fcntl.LOCK_EX)
    return f


def tidy(groups):
    """Remove what tests that were stopped halfway left behind. Only call this while holding the lock."""
    def docker(*args):
        try:
            return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60).stdout.split("\n")
        except (OSError, subprocess.TimeoutExpired):
            return []
    ports = [str(PORT + i * STEP) for i in range(groups)]
    # each test server names its containers after its data folder (see PREFIX in nookd/config.py)
    ours = [f"nook-{hashlib.sha1(str(d / 'data').encode()).hexdigest()[:6]}-" for d in HOME.glob("nook test *")]
    ours += [f"{kind}-{p}" for p in ports for kind in ("nooktest", "nook-test-db")]
    mine = tuple(ours)
    for p in ports:
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/nook-test-{p}"], capture_output=True)
    for what, remove in ((("ps", "-a", "--format", "{{.Names}}"), ("rm", "-f", "-v")), (("volume", "ls", "-q"), ("volume", "rm", "-f")),
                         (("images", "--format", "{{.Repository}}:{{.Tag}}"), ("rmi", "-f"))):
        if found := [n for n in docker(*what) if n.startswith(mine)]:
            docker(*remove, *found)
    shutil.rmtree(HOME, ignore_errors=True)


def count(out):
    """(tests, failed, skipped) from the end of what unittest printed."""
    ran, end = re.search(r"^Ran (\d+) tests? in", out, re.M), re.search(r"^(?:OK|FAILED)(?: \((.*)\))?$", out, re.M)
    if not ran or not end:
        return 1, 1, 0    # it broke before it could say
    said = {k: int(n) for k, n in re.findall(r"(\w+)=(\d+)", end[1] or "")}
    bad = said.get("failures", 0) + said.get("errors", 0)
    return max(int(ran[1]), bad), bad, said.get("skipped", 0)


def main():
    lock = alone()  # noqa: F841 (kept open until the end)
    import tests
    from tests.test_server import Server
    from tests.test_full import Full
    from tests.test_watch import Watch
    names = [f"{c.__module__}.{c.__name__}.{n}" for c in (Server, Watch, Full) for n in unittest.TestLoader().getTestCaseNames(c)]
    names.sort(key=lambda n: "deploy" not in n and "docker" not in n)  # the slow ones first
    groups = ["tests.test_workflow", "tests.test_gitops", "tests.test_results", "tests.test_databases", "tests.test_first_run", "tests.test_cloudflare", "tests.test_links", "tests.test_callers", "tests.test_templates"] + names
    tidy(len(groups))
    HOME.mkdir(mode=0o700)
    began = time.time()

    def stopped(*_):     # cancelled in Nook, or Ctrl-C: the tests got the same signal
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, signal.SIG_IGN)
        time.sleep(3)    # their servers are closing
        tidy(len(groups))
        shutil.rmtree(tests._tmp, ignore_errors=True)
        os._exit(1)
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, stopped)

    def go(item):
        i, target = item
        t = time.time()
        p = subprocess.run([sys.executable, "-m", "unittest", target], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "NOOK_TEST_PORT": str(PORT + i * STEP), "TMPDIR": str(HOME)})
        name = target.split(".")[-1]
        print(f"FAIL {name}" if p.returncode else f"ok   {name} ({time.time() - t:.1f}s)", flush=True)
        return p.returncode, target, p.stderr
    with ThreadPoolExecutor(5) as pool:
        done = list(pool.map(go, enumerate(groups)))
    tidy(len(groups))
    bad = [r for r in done if r[0]]
    for _, target, err in bad:
        print(f"\n===== {target}\n{textwrap.indent(err, '    ')}")
    ran, failed, skipped = map(sum, zip(*(count(err) for _, _, err in done)))
    print(f"\nIt took {time.time() - began:.0f}s")
    print(f"{ran - failed - skipped} passed, {failed} failed" + (f", {skipped} skipped" if skipped else ""))
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
