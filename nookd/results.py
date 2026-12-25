"""Finds how many tests passed and failed in what a step printed.

There is no standard for this, so each common test tool's own last lines are looked for. If none is
found, nothing is said: a wrong number would be worse than none."""
import re

from . import runner
from .cache import Cache

NAMES = 100     # enough to read; the count is always the real one
_kept = Cache(4000)     # a finished step's log never changes
_COLOR = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_MAYBE = re.compile(r"pass|fail|FAIL|skip|pending|flaky|interrupted|did not run|^\s+\d+\) |ERROR|Ran \d|^OK|examples?,|Tests|›|●|✖|not ok|^rspec |^--- ")
_COUNT = re.compile(r"(\d+) (passed|failed|failures?|errors?|skipped|ignored|pending|todo|flaky|interrupted|did not run|cancelled|expected failures|unexpected successes)")
_KIND = {"passed": "passed", "flaky": "passed", "failed": "failed", "failure": "failed", "failures": "failed", "error": "failed", "errors": "failed",
         "interrupted": "failed", "cancelled": "failed", "skipped": "skipped", "ignored": "skipped", "pending": "skipped", "todo": "skipped", "did not run": "skipped"}

CARGO = re.compile(r"test result: \w+\. (\d+ passed; \d+ failed; \d+ ignored);")
CARGO_NAME = re.compile(r"test (.+?)(?: - should panic)? \.\.\. FAILED$")
PLAIN = re.compile(r"(?:\d+ tests?: )?(\d+ passed, \d+ failed(?:, \d+ skipped)?)\.?$")
PYTEST = re.compile(r"=*\s*((?:\d+ [a-z]+(?:, )?)+) in [\d.]+s\b[^a-z]*$")
PYTEST_NAME = re.compile(r"(?:FAILED|ERROR) (\S+\.py(?:::.+?)?)(?: - .*)?$")
VITEST = re.compile(r"\s*Tests\s+((?:\d+ [a-z]+(?: \| )?)+) \(\d+\)$")
JEST = re.compile(r"Tests:\s+(.*), \d+ total$")
JEST_NAME = re.compile(r"\s*● (.+ › .+)$")
RSPEC = re.compile(r"(\d+) examples?, (\d+) failures?(?:, (\d+) pending)?")
RSPEC_NAME = re.compile(r"rspec \S+ # (.+)$")
RAN = re.compile(r"Ran (\d+) tests? in [\d.]+s$")
RAN_END = re.compile(r"(?:OK|FAILED)(?: \((.*)\))?$")
RAN_NAME = re.compile(r"(?:FAIL|ERROR): (.+)$")
PLAY = re.compile(r"\s*(\d+ (?:failed|flaky|skipped|interrupted|did not run))$")
PLAY_END = re.compile(r"\s*(\d+ passed) \([\d.]+\s?m?[smh]\)$")
PLAY_NAME = re.compile(r"\s+((?:\[[^\]]+\] › )?\S+:\d+:\d+ › .+?)[\s─]*$")
NODE = re.compile(r"(?:#|ℹ) (pass|fail|cancelled|skipped|todo) (\d+)$")
NODE_NAME = re.compile(r"\s*(?:✖|not ok \d+ -) (.+?)(?: \([\d.]+ms\))?$")
GO = re.compile(r"--- (PASS|FAIL|SKIP): (\S+) \(")
MOCHA = re.compile(r"\s+(\d+) (passing \(|failing$|pending$)")
MOCHA_NAME = re.compile(r"\s+\d+\) (.+?):?$")
OTHER_NAME = re.compile(r"\s{0,2}FAIL:?\s+(.+)$")


def read(lines):
    """{'passed', 'failed', 'skipped', 'names'} from the lines of a log, or None."""
    total, names, others = {"passed": 0, "failed": 0, "skipped": 0}, {}, {}
    play, node, node_names, mocha_names, mocha, ran, listing = [], {}, [], [], False, None, False

    def add(text):
        for n, word in _COUNT.findall(text):
            if word in _KIND:
                total[_KIND[word]] += int(n)

    for line in lines:
        line = _COLOR.sub("", line).rstrip().rsplit("\r", 1)[-1]
        if not _MAYBE.search(line):
            listing = listing and not line     # an empty line doesn't end a list
            continue
        if listing and (m := PLAY_NAME.match(line)):
            names[m[1]] = 1
            continue
        listing = False
        if m := CARGO.match(line) or PLAIN.match(line) or VITEST.match(line) or JEST.match(line):
            add(m[1])
        elif (m := PYTEST.match(line)) and _COUNT.search(m[1]):
            add(m[1])
        elif m := RSPEC.match(line):
            total["passed"] += int(m[1]) - int(m[2]) - int(m[3] or 0)
            total["failed"] += int(m[2])
            total["skipped"] += int(m[3] or 0)
        elif m := RAN.match(line):
            ran = int(m[1])
        elif ran is not None and (m := RAN_END.match(line)):
            said = {k: int(n) for k, n in re.findall(r"(\w+)=(\d+)", m[1] or "")}
            bad, skipped = said.get("failures", 0) + said.get("errors", 0), said.get("skipped", 0)
            total["passed"] += max(0, ran - bad - skipped)
            total["failed"] += bad
            total["skipped"] += skipped
            ran = None
        elif m := PLAY_END.match(line):
            for text in (*play, m[1]):
                add(text)
            play = []
        elif m := PLAY.match(line):
            play.append(m[1])
            listing = m[1].endswith("failed")
        elif m := NODE.match(line):
            node[m[1]] = node.get(m[1], 0) + int(m[2])
        elif m := GO.match(line):
            total[{"PASS": "passed", "FAIL": "failed", "SKIP": "skipped"}[m[1]]] += 1
            if m[1] == "FAIL":
                names[m[2]] = 1
        elif m := CARGO_NAME.match(line) or PYTEST_NAME.match(line) or JEST_NAME.match(line) or RSPEC_NAME.match(line) or RAN_NAME.match(line):
            names[m[1]] = 1
        elif m := MOCHA.match(line):
            total["passed" if m[2].startswith("pass") else "failed" if m[2] == "failing" else "skipped"] += int(m[1])
            if m[2] == "failing":
                names.update((n, 1) for n in mocha_names)
            mocha = True
        elif not mocha and (m := MOCHA_NAME.match(line)):
            mocha_names.append(m[1])
        elif m := NODE_NAME.match(line):
            node_names = [] if m[1] == "failing tests:" else [*node_names, m[1]]     # said once more at the end, without their groups
        elif m := OTHER_NAME.match(line):
            others[m[1]] = 1
    for text in play:      # nothing passed, so there was no last line
        add(text)
    if node:
        total["passed"] += node.get("pass", 0)
        total["failed"] += node.get("fail", 0) + node.get("cancelled", 0)
        total["skipped"] += node.get("skipped", 0) + node.get("todo", 0)
        names.update((n, 1) for n in node_names)
    found = [n.strip()[:300] for n in names or others][:NAMES]
    return {**total, "names": found} if any(total.values()) or found else None


def step(run_id, step_id):
    def look():
        try:
            with open(runner.step_log(run_id, step_id), encoding="utf-8", errors="replace") as f:
                return read(f)
        except OSError:
            return None
    return _kept.get(step_id, look)


def job(run_id, rows, spec):
    """The totals of one job, from its steps' rows. A step that only runs after a failure repeats what
    others printed, so its numbers don't count, but it may be the one that names the failed tests."""
    total, names, late = None, {}, {}
    for i, s in enumerate(rows):
        own = spec["steps"][i - 1] if 0 < i <= len(spec["steps"]) else {}
        if not own.get("run") or s["status"] not in ("success", "failed") or not (r := step(run_id, s["id"])):
            continue
        if "failure" in (own.get("cond") or ""):
            late.update((n, 1) for n in r["names"])
            continue
        names.update((n, 1) for n in r["names"])
        if r["passed"] or r["failed"] or r["skipped"]:
            total = total or {"passed": 0, "failed": 0, "skipped": 0}
            for k in total:
                total[k] += r[k]
    return {**total, "names": list(names or late)[:NAMES] if total["failed"] else []} if total else None


def broke(rows, spec):
    """The step that made a job fail."""
    for i, s in enumerate(rows):
        own = spec["steps"][i - 1] if 0 < i <= len(spec["steps"]) else {}
        if s["status"] == "failed" and not own.get("soft"):
            return s["name"]
    return None
