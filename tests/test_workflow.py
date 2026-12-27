import time
import unittest

from nookd import gitops, render, workflow as w

BASE = "on: push\njobs:\n  a:\n    runs-on: mac\n    steps:\n      - run: echo hi\n"


class Parse(unittest.TestCase):
    def bad(self, text, part):
        with self.assertRaises(w.WorkflowError) as e:
            w.parse(text)
        self.assertIn(part, str(e.exception))

    def test_basic(self):
        wf = w.parse(BASE)
        self.assertTrue(w.matches_push(wf, "any/branch"))
        self.assertEqual(wf["jobs"]["a"]["steps"][0]["run"], "echo hi")

    def test_branch_filter(self):
        wf = w.parse(BASE.replace("on: push", "on:\n  push:\n    branches: [main, 'release/**']"))
        self.assertTrue(w.matches_push(wf, "main"))
        self.assertTrue(w.matches_push(wf, "release/1/2"))
        self.assertFalse(w.matches_push(wf, "dev"))

    def test_path_filter(self):
        wf = w.parse(BASE.replace("on: push", "on:\n  push:\n    paths: ['app/**', '*.md', '**/x.py', 'a+b/?.c']"))
        for f, yes in {"app/a": 1, "app/b/c.txt": 1, "apple/a": 0, "R.md": 1, "docs/R.md": 0, "x.py": 1, "a/b/x.py": 1,
                       "a/ax.py": 0, "a+b/1.c": 1, "a+b/12.c": 0, "aab/1.c": 0}.items():
            self.assertEqual(w.matches_paths(wf, [f]), bool(yes), f)
        self.assertTrue(w.matches_paths(wf, ["no", "app/a"]))
        self.assertFalse(w.matches_paths(wf, []))
        self.assertTrue(w.matches_paths(wf, None))
        self.assertTrue(w.matches_paths(w.parse(BASE), []))
        for p in ("!app/a", "/app", "./app"):
            self.bad(BASE.replace("on: push", f"on:\n  push:\n    paths: ['{p}']"), "isn't supported")
            self.bad(BASE.replace("on: push", f"on:\n  push:\n    paths-ignore: ['{p}']"), "“paths-ignore” isn't supported")

    def test_ignored_paths(self):
        wf = w.parse(BASE.replace("on: push", "on:\n  push:\n    paths-ignore: ['phone/**', '*.md']"))
        self.assertFalse(w.matches_paths(wf, ["phone/a"]))
        self.assertFalse(w.matches_paths(wf, ["phone/a/b.txt", "R.md"]))
        self.assertTrue(w.matches_paths(wf, ["phone/a", "app/a"]))      # one other file is enough
        self.assertTrue(w.matches_paths(wf, ["phones/a"]))
        self.assertTrue(w.matches_paths(wf, []))                        # not known to be only those
        self.assertTrue(w.matches_paths(wf, None))
        self.bad(BASE.replace("on: push", "on:\n  push:\n    paths: [a]\n    paths-ignore: [b]"), "can't have both")

    def test_clear_errors(self):
        self.bad("", "empty")
        self.bad("a: [", "can't be read")
        self.bad(BASE + "    strategy: {}\n", "strategy")
        self.bad(BASE.replace("mac", "ubuntu-latest"), "Docker image")
        self.bad(BASE.replace("run: echo hi", "uses: foo/bar@v1"), "Marketplace")
        self.bad(BASE + "    needs: b\n", "no job")
        self.bad(BASE + "    needs: a\n", "circle")
        self.bad(BASE + "    if: contains(x)\n", "isn't supported")
        self.bad(BASE + "    deploy: {type: docker, port: 80}\n", "1024")
        self.bad(BASE + "    deploy: {type: static, port: 3000, folder: ../x}\n", "inside the repo")
        self.bad(BASE + "    deploy: {type: docker, port: 3000, volumes: ['/etc:/x']}\n", "data:/app/data")

    def test_conditions(self):
        ctx = {"nook": {"branch": "main"}}
        self.assertTrue(w.check("", True, ctx))
        self.assertFalse(w.check("", False, ctx))
        self.assertTrue(w.check("always()", False, ctx))
        self.assertTrue(w.check("failure()", False, ctx))
        self.assertFalse(w.check("failure()", True, ctx))
        self.assertTrue(w.check("github.ref_name == 'main'", True, ctx))
        self.assertFalse(w.check("always() && nook.branch != 'main'", False, ctx))

    def test_fill(self):
        ctx = {"secrets": {"A": "1"}, "nook": {"sha": "abc"}, "env": {}}
        self.assertEqual(w.fill("${{ secrets.A }}-${{github.sha}}", ctx), "1-abc")
        with self.assertRaises(w.WorkflowError):
            w.fill("${{ secrets.B }}", ctx)

    def test_cron(self):
        at = lambda s: time.mktime(time.strptime(s, "%Y-%m-%d %H:%M"))
        self.assertTrue(w.cron_due("0 3 * * *", at("2026-12-23 03:00")))
        self.assertFalse(w.cron_due("0 3 * * *", at("2026-12-23 03:01")))
        self.assertTrue(w.cron_due("*/15 9-17 * * 1-5", at("2026-12-23 10:45")))  # a Wednesday
        self.assertTrue(w.cron_due("0 0 * * 7", at("2026-12-27 00:00")))          # Sunday as 7
        self.assertTrue(w.cron_due("0 0 1 * 3", at("2026-12-23 00:00")))          # either day matches
        for bad in ("", "* * * *", "61 * * * *", "*/0 * * * *", "a * * * *"):
            with self.assertRaises(w.WorkflowError):
                w.parse_cron(bad)


class Misc(unittest.TestCase):
    def test_names(self):
        for ok in ("a", "my-app", "x.y_z"):
            self.assertTrue(gitops.valid_name(ok))
        for bad in ("", ".", "..", "-a", "a/b", "a.git", "a b", "a..b", "a.lock", "x\n"):
            self.assertFalse(gitops.valid_name(bad), bad)

    def test_import_urls(self):
        for ok in ("https://github.com/a/b.git", "git@github.com:a/b.git", "ssh://git@h/x"):
            self.assertEqual(gitops.check_import_url(ok), ok)
        for bad in ("ext::sh -c id", "--upload-pack=x", "file:///etc", "", "ssh://-oProxyCommand=x"):
            with self.assertRaises(gitops.GitError):
                gitops.check_import_url(bad)

    def test_markdown_is_cleaned(self):
        out = render.markdown("# Hi\n<script>alert(1)</script><img src=x onerror=alert(1)>[a](javascript:alert(1))\n\n```py\nx=1\n```")
        for bad in ("<script", "onerror", "href=\"javascript"):
            self.assertNotIn(bad, out)
        self.assertIn('class="y-n"', out)
        self.assertNotIn("toast", render.markdown('<span class="toast">x</span>'))

    def test_diff_lines_that_look_like_headers(self):
        files = gitops.parse_diff("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n--- old\n+++ new\n same\n")
        self.assertEqual([l[0] for l in files[0]["lines"]], ["@", "-", "+", " "])
        self.assertEqual(files[0]["path"], "x")
