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
