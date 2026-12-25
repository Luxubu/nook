"""The kept answers must never be out of date: every way a branch can change is noticed at once."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="nook git ")).resolve()

os.environ["NOOK_DATA"] = str(TMP / "data")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nookd import code, config, gitops  # noqa: E402
from nookd.cache import Cache  # noqa: E402


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


class Fresh(unittest.TestCase):
    def setUp(self):
        if config.DATA == Path("~/.nook").expanduser().resolve():
            self.fail("These tests delete repos, so they must not run on the real ~/.nook.")
        config.ensure_dirs()
        shutil.rmtree(gitops.path("r"), ignore_errors=True)
        gitops.create("r")

    def save(self, text, branch="main", name="a.txt"):
        return gitops.write_files("r", branch, {name: text.encode()}, text)[1]

    def git(self, *args):
        p = subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@t", "--git-dir", str(gitops.path("r")), *args], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def same(self):
        """What Nook says matches what git says, for every name."""
        for ref in self.git("for-each-ref", "--format=%(refname)").splitlines():
            real = self.git("rev-parse", f"{ref}^{{commit}}")
            self.assertEqual(gitops.resolve("r", ref), real)
            self.assertEqual(gitops.resolve("r", ref.split("/", 2)[2]), self.git("rev-parse", f"{ref.split('/', 2)[2]}^{{commit}}"))
        self.assertEqual(gitops.resolve("r", "HEAD"), self.git("rev-parse", "HEAD"))
        self.assertEqual(f"refs/heads/{gitops.head('r')}", self.git("symbolic-ref", "HEAD"))
        self.assertEqual({b["name"] for b in gitops.branches("r")["branches"]}, set(self.git("for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").split()))

    def test_every_change_is_noticed(self):
        self.assertIsNone(gitops.try_resolve("r", "HEAD"))
        one = self.save("one")
        self.same()
        for i in range(30):  # quick changes, one straight after another
            self.save(f"n{i}")
            self.same()
        two = gitops.resolve("r", "main")
        self.git("update-ref", "refs/heads/main", one)              # moved back
        self.same()
        self.git("branch", "side/deep/x", two)                      # new, in new folders
        self.same()
        self.git("pack-refs", "--all")                              # moved into one file
        self.same()
        self.git("update-ref", "refs/heads/side/deep/x", one)       # and out again
        self.same()
        self.git("symbolic-ref", "HEAD", "refs/heads/side/deep/x")
        self.assertEqual(gitops.head("r"), "side/deep/x")
        self.same()
        self.git("tag", "light", two)
        self.git("tag", "-a", "-m", "note", "heavy", two)
        self.assertEqual({t["sha"] for t in gitops.branches("r")["tags"]}, {two})
        self.same()
        self.git("tag", "main", two)                                # a tag with a branch's name
        self.same()
        self.git("update-ref", "-d", "refs/heads/side/deep/x")
        self.assertIsNone(gitops.try_resolve("r", "HEAD"))
        self.assertIsNone(gitops.try_resolve("r", "refs/heads/side/deep/x"))

    def test_other_names_still_work(self):
        one, two = self.save("one"), self.save("two")
        self.assertEqual(gitops.resolve("r", "main~1"), one)
        self.assertEqual(gitops.resolve("r", two[:9]), two)
        for bad in ("nope", "refs/heads/nope", "0" * 40, "--all", "", "a..b"):
            self.assertIsNone(gitops.try_resolve("r", bad), bad)

    def test_new_repo_with_an_old_name(self):
        old = self.save("old")
        self.assertIn(b'"a.txt"', code.tree("r", old, ""))
        shutil.rmtree(gitops.path("r"))
        self.assertIsNone(gitops.try_resolve("r", "HEAD"))
        gitops.create("r")
        self.assertIsNone(gitops.try_resolve("r", old))
        self.save("new", name="b.txt")
        self.assertNotIn(b'"a.txt"', code.tree("r", gitops.resolve("r", "HEAD"), ""))

    def test_delete_and_rename(self):
        self.save("one")
        self.save("two", name="deep/odd näme \"x\".txt")
        gitops.write_files("r", "main", {"a.txt": None}, "gone")
        self.assertEqual([i["name"] for i in gitops.tree("r", "main")], ["deep"])
        gitops.write_files("r", "main", {"deep/odd näme \"x\".txt": None, "b.txt": b"two"}, "renamed")
        self.assertEqual([i["name"] for i in gitops.tree("r", "main")], ["b.txt"])
        with self.assertRaises(gitops.GitError):
            gitops.write_files("r", "main", {"nope.txt": None}, "nothing there")
        self.git("fsck", "--strict")

    def branch(self, name, at):
        self.git("update-ref", f"refs/heads/{name}", at)

    def tip(self, name="main"):
        return gitops.try_resolve("r", f"refs/heads/{name}")

    def merge(self, name, sha=None, into_sha=None):
        return gitops.merge("r", name, sha or self.tip(name), "main", into_sha or self.tip())

    def test_merge(self):
        base = self.save("1\n2\n3\n4\n5\n6\n7\n8\n9\n")
        # Only the branch moved on: main gets the very same commits.
        self.branch("ahead", base)
        a = self.save("new", "ahead", "b.txt")
        self.assertEqual(gitops.distance("r", base, a), (1, 0))
        self.assertEqual(self.merge("ahead"), a)
        self.assertEqual(self.tip(), a)
        with self.assertRaisesRegex(gitops.GitError, "already has everything"):
            self.merge("ahead")
        # Both moved on, in different places of the same file.
        self.branch("both", base)
        b = self.save("one\n2\n3\n4\n5\n6\n7\n8\n9\n", "both")
        m = self.save("1\n2\n3\n4\n5\n6\n7\n8\nnine\n")
        self.assertEqual(gitops.distance("r", m, b), (1, 2))
        self.assertEqual([c["sha"] for c in gitops.commits_between("r", m, b, 9)], [b])
        self.assertEqual([(f["path"], f["adds"], f["dels"]) for f in gitops.diff("r", gitops.merge_base("r", m, b), b)], [("a.txt", 1, 1)])
        new = self.merge("both")
        self.assertEqual(gitops.blob("r", "main", "a.txt"), b"one\n2\n3\n4\n5\n6\n7\n8\nnine\n")
        self.assertEqual(gitops.blob("r", "main", "b.txt"), b"new")
        self.assertEqual(self.git("rev-list", "--parents", "-n1", new).split(), [new, m, b])
        self.assertEqual(self.git("log", "-1", "--format=%s", new), "Merge branch 'both'")
        self.git("fsck", "--strict")

    def test_merge_that_must_not_happen(self):
        base = self.save("start\n")
        self.branch("side", base)
        s, m = self.save("theirs\n", "side"), self.save("ours\n")
        self.save("x", "main", "é \"q\".txt")
        m = self.tip()
        self.assertEqual(gitops.try_merge("r", m, s), (None, ["a.txt"]))
        with self.assertRaisesRegex(gitops.GitError, "by hand"):
            self.merge("side")
        # A file deleted on one side and changed on the other
        self.branch("gone", base)
        gitops.write_files("r", "gone", {"a.txt": None, "z": b"z"}, "gone")
        self.assertEqual(gitops.try_merge("r", m, self.tip("gone")), (None, ["a.txt"]))
        # Someone pushed since the page was opened, to either side
        self.branch("late", base)
        seen = self.save("l", "late", "l.txt")
        self.save("l2", "late", "l.txt")
        with self.assertRaisesRegex(gitops.GitError, "late changed since"):
            self.merge("late", sha=seen)
        with self.assertRaisesRegex(gitops.GitError, "main changed since"):
            self.merge("late", into_sha=base)
        # No history in common
        tree = self.git("rev-parse", f"{base}^{{tree}}")
        self.branch("alien", self.git("commit-tree", tree, "-m", "alien"))
        with self.assertRaisesRegex(gitops.GitError, "no history in common"):
            self.merge("alien")
        self.assertEqual(self.tip(), m)    # after all that, main never moved
        with self.assertRaises(gitops.GitError):
            gitops.delete_branch("r", "late", seen)
        self.assertTrue(self.tip("late"))

    def test_answers_are_not_shared(self):
        """A caller that changes its copy doesn't change anyone else's."""
        sha = self.save("one")
        for ask in (lambda: gitops.tree("r", sha), lambda: gitops.log("r", sha), lambda: gitops.branches("r")["branches"]):
            ask()[0]["name"] = "changed"
            self.assertNotEqual(ask()[0].get("name"), "changed")

    def test_cache_stays_small(self):
        c = Cache(100, len)
        for i in range(50):
            c.get(i, lambda: b"x" * 10)
        self.assertLessEqual(c.used, 100)
        self.assertEqual(c.used, 10 * len(c.items))
        c.get("huge", lambda: b"x" * 90)
        self.assertNotIn("huge", c.items)


if __name__ == "__main__":
    unittest.main()
