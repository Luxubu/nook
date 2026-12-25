"""Runs the whole suite, with the end-to-end tests in parallel (each gets its own server and ports)."""
import os
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main():
    from tests.test_server import Server
    from tests.test_full import Full
    from tests.test_watch import Watch
    names = [f"{c.__module__}.{c.__name__}.{n}" for c in (Server, Watch, Full) for n in unittest.TestLoader().getTestCaseNames(c)]
    names.sort(key=lambda n: "deploy" not in n and "docker" not in n)  # the slow ones first
    groups = ["tests.test_workflow", "tests.test_gitops", "tests.test_results", "tests.test_databases"] + names
    began = time.time()

    def go(item):
        i, target = item
        t = time.time()
        p = subprocess.run([sys.executable, "-m", "unittest", target], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "NOOK_TEST_PORT": str(4700 + i * 5)})
        print(f"{'ok  ' if not p.returncode else 'FAIL'} {time.time() - t:5.1f}s  {target.split('.')[-1]}", flush=True)
        return p.returncode, target, p.stderr
    with ThreadPoolExecutor(5) as pool:
        bad = [r for r in pool.map(go, enumerate(groups)) if r[0]]
    for _, target, err in bad:
        print(f"\n===== {target}\n{err}")
    print(f"\n{len(groups) - len(bad)} of {len(groups)} groups passed in {time.time() - began:.0f}s")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
