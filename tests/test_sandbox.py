"""Programs started on the host from inside a Flatpak."""
import unittest
from unittest import mock

from rinca import sandbox


class SandboxTestCase(unittest.TestCase):
    def test_in_flatpak(self):
        self.assertFalse(sandbox.in_flatpak({}))
        with mock.patch("os.path.exists", lambda path: path == "/.flatpak-info"):
            self.assertTrue(sandbox.in_flatpak({"FLATPAK_ID": "io.github.transfairs.RincaEdit"}))

    def test_host_argv(self):
        argv = sandbox.host_argv(["git", "status"], "/home/u/p",
                                 {"TERM": "xterm-256color", "GIT_EDITOR": "true", "SECRET": "x", "PATH": "/app/bin"})
        self.assertEqual(argv, ["flatpak-spawn", "--host", "--watch-bus", "--directory=/home/u/p",
                                "--env=GIT_EDITOR=true", "--env=TERM=xterm-256color", "git", "status"])

    def test_terminal_shell_on_the_host(self):
        from rinca.terminal import pty_process
        with mock.patch.object(sandbox, "in_flatpak", lambda env=None: True):
            self.assertEqual(pty_process.default_shell(), sandbox.HOST_SHELL)
        with mock.patch.object(sandbox, "in_flatpak", lambda env=None: False), \
                mock.patch.dict("os.environ", {"SHELL": "/bin/zsh"}):
            self.assertEqual(pty_process.default_shell(), ["/bin/zsh"])


if __name__ == "__main__":
    unittest.main()
