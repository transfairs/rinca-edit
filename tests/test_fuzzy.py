import os
import subprocess
import tempfile
import unittest

from qtedit import fuzzy


class MatchTestCase(unittest.TestCase):
    def test_subsequence(self):
        self.assertTrue(fuzzy.score("mwin", "qtedit/main_window.py"))
        self.assertEqual(fuzzy.match("acb", "abc"), (0, None))
        self.assertEqual(fuzzy.score("", "abc"), 0)

    def test_positions(self):
        _score, positions = fuzzy.match("mw", "main_window")
        self.assertEqual(positions, [0, 5])

    def test_case(self):
        self.assertTrue(fuzzy.score("fb", "FooBar"))
        self.assertTrue(fuzzy.score("FB", "FooBar"))
        self.assertFalse(fuzzy.score("FB", "foobar"))

    def test_word_starts_and_runs_win(self):
        self.assertGreater(fuzzy.score("abc", "abc"), fuzzy.score("abc", "xaxbxc"))
        self.assertGreater(fuzzy.score("fb", "foo_bar"), fuzzy.score("fb", "xfxbx"))
        self.assertGreater(fuzzy.score("win", "main_window"), fuzzy.score("win", "twixtinn"))

    def test_spaces_ignored(self):
        self.assertEqual(fuzzy.score("main win", "main_window"), fuzzy.score("mainwin", "main_window"))

    def test_path_score_prefers_the_name(self):
        self.assertGreater(fuzzy.path_score("mwin", "qtedit/main_window.py"),
                           fuzzy.path_score("mwin", "qtedit/menus/window_items.py"))
        self.assertEqual(fuzzy.path_score("zzz", "qtedit/main_window.py"), 0)
        self.assertLessEqual(fuzzy.path_score("abc", "abc"), 1.0)


class IgnoredPathsTestCase(unittest.TestCase):
    def test_ignored(self):
        with tempfile.TemporaryDirectory() as root:
            env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            subprocess.run(["git", "init", "-q", root], check=True, env=env)
            with open(os.path.join(root, ".gitignore"), "w") as handle:
                handle.write("build/\n*.log\n")
            os.makedirs(os.path.join(root, "build", "out"))
            os.makedirs(os.path.join(root, "src"))
            for name in ("build/out/a.o", "src/main.c", "src/run.log"):
                open(os.path.join(root, name), "w").close()
            paths = fuzzy.IgnoredPaths()
            top, ignored = paths.for_root(os.path.join(root, "src"), env=env)
            self.assertEqual(os.path.realpath(top), os.path.realpath(root))
            check = fuzzy.IgnoredPaths.is_ignored
            self.assertTrue(check(top, ignored, os.path.join(top, "build"), True))
            self.assertTrue(check(top, ignored, os.path.join(top, "src", "run.log"), False))
            self.assertFalse(check(top, ignored, os.path.join(top, "src", "main.c"), False))
            self.assertTrue(check(top, ignored, os.path.join(top, ".git"), True))
            self.assertIs(paths.for_root(root, env=env)[1], ignored)  # cached

    def test_outside_a_work_tree(self):
        with tempfile.TemporaryDirectory() as root:
            if fuzzy.IgnoredPaths.work_tree(root) is None:
                self.assertEqual(fuzzy.IgnoredPaths().for_root(root), (None, frozenset()))
