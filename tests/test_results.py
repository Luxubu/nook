"""Reading test totals out of logs. The samples are the tools' real output, shortened."""
import unittest

from nookd.results import broke, read

RULE = "─" * 40


class Results(unittest.TestCase):
    def said(self, text, passed, failed, skipped=0, names=()):
        self.assertEqual(read(text.split("\n")), {"passed": passed, "failed": failed, "skipped": skipped, "names": list(names)}, text)

    def test_cargo_adds_up_every_part(self):
        self.said("test a ... ok\ntest db::saves ... FAILED\ntest db::stops - should panic ... FAILED\ntest result: FAILED. 3 passed; 2 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.04s\n"
                  "test result: ok. 20 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.01s\n", 23, 2, 2, ["db::saves", "db::stops"])

    def test_plain(self):
        self.said("765 examples ok, 0 failed\nFAIL lumegen tests\n    < 2 tests: 2 passed, 0 failed\n1838 passed, 1 failed", 1838, 1, 0, ["lumegen tests"])
        self.said("221 tests: 221 passed, 0 failed\n\x1b[32m27 passed, 0 failed, 3 skipped\x1b[0m\n", 248, 0, 3)

    def test_python(self):
        for line in ("============ 2 failed, 9 passed, 1 skipped in 0.05s ============", "2 failed, 9 passed, 1 skipped, 3 warnings in 75.20s (0:01:15)", "9 passed, 1 skipped, 1 failed, 1 error in 0.05s"):
            self.said(f"FAILED test_x.py::test_breaks - assert 1 == 2\nERROR test_x.py::test_e - ValueError: 3\n{line}", 9, 2, 1, ["test_x.py::test_breaks", "test_x.py::test_e"])
        self.said("ERROR: test_d (test_u.T.test_d)\nFAIL: test_b (test_u.T.test_b)\nRan 4 tests in 0.001s\n\nFAILED (failures=1, errors=1, skipped=1)", 1, 2, 1, ["test_d (test_u.T.test_d)", "test_b (test_u.T.test_b)"])
        self.said("Ran 1 test in 0.000s\n\nOK", 1, 0)

    def test_javascript(self):
        self.said(" FAIL  a.test.js > sum > breaks here\n Test Files  1 failed | 2 passed (3)\n      Tests  1 failed | 9 passed | 1 skipped (11)", 9, 1, 1, ["a.test.js > sum > breaks here"])
        self.said("FAIL j/a.test.js\n  ● sum › breaks here\n\nTest Suites: 1 failed, 1 total\nTests:       1 failed, 1 skipped, 4 passed, 6 total", 4, 1, 1, ["sum › breaks here"])
        self.said("  sum\n    ✔ adds\n    1) breaks here\n\n  1 passing (2ms)\n  1 failing\n\n  1) sum\n       breaks here:\n", 1, 1, 0, ["breaks here"])
        self.said("✔ adds (0.4ms)\n  ✖ breaks here (0.5ms)\n✖ group (0.6ms)\nℹ tests 3\nℹ pass 1\nℹ fail 1\nℹ cancelled 0\nℹ skipped 1\nℹ todo 0\n\n✖ failing tests:\n\n✖ breaks here (0.5ms)", 1, 1, 1, ["breaks here"])
        self.said("ok 1 - adds\nnot ok 2 - breaks here\n# pass 1\n# fail 1", 1, 1, 0, ["breaks here"])

    def test_playwright(self):
        self.said(f"  1 failed\n    [chromium] › t/a.spec.ts:1:72 › breaks here {RULE}\n  1 flaky\n    [chromium] › t/a.spec.ts:9:1 › wobbles {RULE}\n  2 skipped\n  18 passed (24.4s)", 19, 1, 2, ["[chromium] › t/a.spec.ts:1:72 › breaks here"])
        self.said(f"  1 failed\n    t/a.spec.ts:1:72 › breaks here {RULE}\n", 0, 1, 0, ["t/a.spec.ts:1:72 › breaks here"])   # nothing passed
        self.said("18 passed (1.2m)", 18, 0)

    def test_others(self):
        self.said("--- PASS: TestA (0.00s)\n--- FAIL: TestB (0.01s)\n--- SKIP: TestC (0.00s)\nFAIL", 1, 1, 1, ["TestB"])
        self.said("10 examples, 1 failure, 2 pending\nrspec ./spec/a_spec.rb:3 # Sum adds", 7, 1, 2, ["Sum adds"])

    def test_says_nothing_when_unsure(self):
        for text in ("", "Compiling\nFinished in 3s", "3 warnings in 2 files", "test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured", "we passed 3 checks and failed 2", "0 vulnerabilities"):
            self.assertIsNone(read(text.split("\n")), text)

    def test_what_broke_a_job(self):
        spec = {"steps": [{"soft": True}, {"soft": False}, {"soft": False}]}
        rows = [{"name": n, "status": s} for n, s in (("Set up", "success"), ("Lint", "failed"), ("Test", "failed"), ("Report", "success"))]
        self.assertEqual(broke(rows, spec), "Test")
        self.assertEqual(broke([{"name": "Set up", "status": "failed"}, *rows[1:]], spec), "Set up")
