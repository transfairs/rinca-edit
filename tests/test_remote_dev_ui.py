"""Tools > Remote Development in a window: the terminals get the ssh,
devcontainer or docker command lines (no process is started here)."""
import os
import stat
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from qtedit import remote_dev, remote_dev_ui  # noqa: E402
from qtedit.terminal import pane as terminal_pane  # noqa: E402

_app = QApplication.instance() or QApplication([])


class FakeView(QWidget):
    title_changed = Signal(str)
    made = []

    def __init__(self, argv=None, cwd=None, env=None, parent=None):
        super().__init__(parent)
        self.argv, self.cwd = argv, cwd
        FakeView.made.append(self)

    def close_process(self):
        pass


class RemoteDevWindowTestCase(unittest.TestCase):
    def setUp(self):
        from qtedit.main_window import MainWindow
        from qtedit.prefs import get_global_prefs
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        config = os.path.join(self.root, "ssh_config")
        with open(config, "w") as handle:
            handle.write("Host build\nHost *.wild\n")
        for patcher in (mock.patch.object(remote_dev, "SSH_CONFIG", config),
                        mock.patch.object(terminal_pane, "TerminalView", FakeView)):
            patcher.start()
            self.addCleanup(patcher.stop)
        FakeView.made = []
        self.prefs = get_global_prefs()
        saved = self.prefs.get(remote_dev_ui.RECENT_PREF)
        self.addCleanup(self.prefs.set, remote_dev_ui.RECENT_PREF, saved)
        self.prefs.set(remote_dev_ui.RECENT_PREF, [])
        self.window = MainWindow(restore=False)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close_without_asking)
        self.commands = self.window._komodo_commands()
        self.remote = self.window.remote_dev()

    def test_menu(self):
        from PySide6.QtGui import QAction
        labels = [a.text().split("\t")[0] for a in self.window.menuBar().findChildren(QAction)]
        self.assertIn("New SSH Terminal...", labels)
        self.assertIn("Open Terminal in Dev Container", labels)
        self.assertFalse(self.commands[remote_dev_ui.CONTAINER_START].enabled())

    def test_ssh_terminal(self):
        labels = [label for label, _target in self.remote.host_choices()]
        self.assertIn("build", labels)
        self.assertNotIn("*.wild", labels)
        view = self.remote.ssh_terminal("me@box")
        self.assertEqual(view.argv[:3], ["ssh", "-t", "me@box"])
        self.assertEqual(self.prefs.get(remote_dev_ui.RECENT_PREF), ["me@box"])
        self.assertEqual(self.remote.host_choices()[0][0], "me@box")
        tabs = self.window.terminal().pane.tabs
        self.assertEqual(tabs.tabText(tabs.indexOf(view)), "me@box")

    def test_devcontainer(self):
        project = os.path.join(self.root, "proj")
        os.makedirs(os.path.join(project, ".devcontainer"))
        with open(os.path.join(project, ".devcontainer", "devcontainer.json"), "w") as handle:
            handle.write('{"image": "x", // comment\n}')
        with mock.patch.object(self.window, "project_environment_folder", return_value=project):
            self.assertTrue(self.commands[remote_dev_ui.CONTAINER_START].enabled())
            with mock.patch.object(remote_dev, "find_cli", return_value=None), \
                    mock.patch.object(remote_dev, "find_engine", return_value=None):
                self.assertIsNone(self.remote.start_container())
                self.assertIsNone(self.remote.container_terminal())
            tool = os.path.join(self.root, "devcontainer")
            with open(tool, "w") as handle:
                handle.write("#!/bin/sh\n")
            os.chmod(tool, os.stat(tool).st_mode | stat.S_IXUSR)
            with mock.patch.object(remote_dev, "find_cli", return_value=tool):
                view = self.remote.start_container(rebuild=True)
                self.assertEqual(view.argv, [tool, "up", "--workspace-folder", project,
                                             "--remove-existing-container"])
                view = self.remote.container_terminal()
                self.assertEqual(view.argv[:4], [tool, "exec", "--workspace-folder", project])
            with mock.patch.object(remote_dev, "find_cli", return_value=None), \
                    mock.patch.object(remote_dev, "find_engine", return_value="docker"), \
                    mock.patch.object(remote_dev, "running_container", return_value="c0ffee"):
                view = self.remote.container_terminal()
                self.assertEqual(view.argv[:6], ["docker", "exec", "-it", "-w", "/workspaces/proj", "c0ffee"])

    def test_remote_file_terminal(self):
        with mock.patch.object(self.remote, "_current_remote",
                               return_value=("me@box", 2200, "/srv/app/x.py", None)):
            view = self.window.terminal().open_here()
        self.assertEqual(view.argv[:5], ["ssh", "-t", "-p", "2200", "me@box"])
        self.assertIn("/srv/app", view.argv[-1])
