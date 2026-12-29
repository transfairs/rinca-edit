"""The integrated terminal: a real /bin/sh on a pseudo terminal, its
output on the pyte screen, resizing, colors, keys, bracketed paste, and
the pane's tabs and commands."""
import os
import shutil
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from qtedit.terminal import view as term_view  # noqa: E402
from qtedit.terminal.pane import TerminalPane, insert_menu  # noqa: E402

_app = QApplication.instance() or QApplication([])

POSIX = not sys.platform.startswith("win")
SHELL_ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PS1": "$ ", "HOME": tempfile.gettempdir(),
             "ENV": "", "LANG": "C.UTF-8"}


def wait_for(predicate, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        _app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    _app.processEvents()
    return predicate()


class KeyBytesTestCase(unittest.TestCase):
    def test_keys(self):
        none = Qt.KeyboardModifier.NoModifier
        ctrl = Qt.KeyboardModifier.ControlModifier
        alt = Qt.KeyboardModifier.AltModifier
        kb = term_view.key_bytes
        self.assertEqual(kb(Qt.Key.Key_A, none, "a"), b"a")
        self.assertEqual(kb(Qt.Key.Key_C, ctrl, "\x03"), b"\x03")
        self.assertEqual(kb(Qt.Key.Key_X, alt, "x"), b"\x1bx")
        self.assertEqual(kb(Qt.Key.Key_Up, none, ""), b"\x1b[A")
        self.assertEqual(kb(Qt.Key.Key_Up, none, "", app_cursor=True), b"\x1bOA")
        self.assertEqual(kb(Qt.Key.Key_Left, ctrl, ""), b"\x1b[1;5D")
        self.assertEqual(kb(Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier, ""), b"\x1b[Z")
        self.assertEqual(kb(Qt.Key.Key_Return, none, "\r"), b"\r")
        self.assertEqual(kb(Qt.Key.Key_F5, none, ""), b"\x1b[15~")
        self.assertEqual(kb(Qt.Key.Key_Shift, Qt.KeyboardModifier.ShiftModifier, ""), b"")

    def test_colors(self):
        default = QColor("#123456")
        self.assertEqual(term_view._color("default", default), default)
        self.assertEqual(term_view._color("ff8000", default), QColor("#ff8000"))
        self.assertNotEqual(term_view._color("red", default), default)


@unittest.skipUnless(POSIX and os.path.exists("/bin/sh"), "needs a POSIX shell")
class TerminalViewTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="qtedit-term-")
        self.view = term_view.TerminalView(argv=["/bin/sh"], cwd=self.dir, env=SHELL_ENV)
        self.view.resize(640, 400)
        self.view.show()
        self.assertTrue(wait_for(lambda: "$" in self.view.text()), self.view.text())

    def tearDown(self):
        self.view.close_process()
        self.view.deleteLater()
        _app.processEvents()
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_line(self, line):
        self.view.send((line + "\r").encode())

    def test_echo_and_cwd(self):
        self.run_line("echo hello-$((40+2)); pwd")
        self.assertTrue(wait_for(lambda: "hello-42" in self.view.text()), self.view.text())
        self.assertTrue(wait_for(lambda: os.path.realpath(self.dir) in self.view.text()
                                 or self.dir in self.view.text()), self.view.text())

    def test_resize_reaches_the_program(self):
        self.view.resize(900, 500)
        _app.processEvents()
        cols, rows = self.view.cols, self.view.rows
        self.run_line("stty size")
        self.assertTrue(wait_for(lambda: f"{rows} {cols}" in self.view.text()),
                        (rows, cols, self.view.text()))

    def test_colors_on_the_screen(self):
        self.run_line(r"printf '\033[31mRED\033[0m\n'")
        self.assertTrue(wait_for(lambda: "RED" in self.view.text().replace("printf", "")
                                 and any("RED" in "".join(c.data for c in row) and
                                         any(c.fg == "red" for c in row) for row in self.view.lines())))
        self.view.grab()  # paints without errors

    def test_title_and_exit(self):
        titles = []
        codes = []
        self.view.title_changed.connect(titles.append)
        self.view.finished.connect(codes.append)
        self.run_line(r"printf '\033]0;my title\007'")
        self.assertTrue(wait_for(lambda: "my title" in titles), titles)
        self.run_line("exit 3")
        self.assertTrue(wait_for(lambda: codes == [3]), codes)
        self.assertIn("exited with code 3", self.view.text())

    def test_paste_and_selection(self):
        self.view.paste("echo one\necho two\n")
        self.assertTrue(wait_for(lambda: "two" in self.view.text().split("echo two", 1)[-1]), self.view.text())
        sent = []
        self.view.process.write = sent.append
        self.view.feed(b"\x1b[?2004h")
        self.view.paste("x")
        self.assertEqual(sent[-1], b"\x1b[200~x\x1b[201~")
        self.view.feed(b"\x1b[?2004l")
        lines = self.view.lines()
        row = next(i for i, line in enumerate(lines) if "one" in "".join(c.data for c in line))
        col = "".join(c.data for c in lines[row]).index("one")
        self.view.selection = ((row, col), (row, col + 3))
        self.assertEqual(self.view.selected_text(), "one")

    def test_ctrl_c_interrupts(self):
        self.run_line("sleep 30; echo after")
        time.sleep(0.2)
        self.view.send(b"\x03")
        self.run_line("echo interrupted")
        self.assertTrue(wait_for(lambda: "interrupted" in self.view.text().split("echo interrupted")[-1],
                                 timeout=10), self.view.text())


@unittest.skipUnless(POSIX and os.path.exists("/bin/sh"), "needs a POSIX shell")
class TerminalPaneTestCase(unittest.TestCase):
    def test_tabs(self):
        folder = tempfile.mkdtemp(prefix="qtedit-term-")
        self.addCleanup(shutil.rmtree, folder, True)
        pane = TerminalPane(lambda: folder)
        first = pane.new_terminal(argv=["/bin/sh"])
        second = pane.new_terminal(argv=["/bin/sh"])
        self.assertEqual(pane.tabs.count(), 2)
        self.assertIs(pane.current(), second)
        self.assertEqual(first.cwd, folder)
        self.assertEqual(pane.tabs.tabText(0), "Terminal 1")
        first.title_changed.emit("vim notes.txt")
        self.assertEqual(pane.tabs.tabText(0), "vim notes.txt")
        pane.close_tab(0)
        self.assertEqual(pane.terminals(), [second])
        pane.shutdown()
        pane.deleteLater()

    def test_menu(self):
        nodes = [{"type": "menu", "id": "menu_view", "children": [
            {"type": "menuitem", "id": "x"}, {"type": "separator", "id": "view_menu_splitview_menuseparator"}]}]
        ids = [c["id"] for c in insert_menu(nodes)[0]["children"]]
        self.assertEqual(ids[0], "x")
        self.assertIn("menu_terminal_cmd_terminalToggle", ids)
        self.assertEqual(ids[-1], "view_menu_splitview_menuseparator")


@unittest.skipUnless(POSIX and os.path.exists("/bin/sh"), "needs a POSIX shell")
class TerminalWindowTestCase(unittest.TestCase):
    def setUp(self):
        from qtedit.main_window import MainWindow
        self.tmp = tempfile.mkdtemp(prefix="qtedit-term-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "run.sh")
        with open(self.path, "w") as f:
            f.write("echo from-$((6*7))\n")
        self.window = MainWindow(restore=False)
        self.addCleanup(lambda: (self.window.close_without_asking(), self.window.deleteLater(),
                                 _app.processEvents()))
        self.window.open_file(self.path)

    def test_commands(self):
        terminal = self.window.terminal()
        view = terminal.show()
        self.assertEqual(terminal.pane.tabs.count(), 1)
        self.assertEqual(view.argv, ["/bin/sh"])
        self.assertEqual(view.cwd, self.tmp)  # the file's folder without a project
        self.assertTrue(wait_for(lambda: view.text().strip()), view.text())
        editor = self.window._editor()
        editor.gotoPos(0)
        terminal.run_selection()
        self.assertTrue(wait_for(lambda: "from-42" in view.text()), view.text())
        terminal.new()
        self.assertEqual(terminal.pane.tabs.count(), 2)
        for name in ("cmd_terminalToggle", "cmd_terminalNew", "cmd_terminalRunSelection", "cmd_terminalOpenHere"):
            self.assertIn(name, terminal.commands())


if __name__ == "__main__":
    unittest.main()
