"""A real language server in the window: jedi-language-server, where it
is installed (on PATH, or named by $QTEDIT_TEST_JEDI_LS)."""
import os
import shutil
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from qtedit.lsp import servers  # noqa: E402
from qtedit.prefs import get_global_prefs  # noqa: E402

_app = QApplication.instance() or QApplication([])
JEDI = os.environ.get("QTEDIT_TEST_JEDI_LS") or shutil.which("jedi-language-server")
TEXT = '''import os


def double(value):
    """Twice the value."""
    return value * 2


result = double(21)
print(os.path.join("a", "b"), result)
'''


def wait_for(predicate, timeout=60):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        _app.processEvents()
        time.sleep(0.02)
    return True


@unittest.skipUnless(JEDI and os.path.exists(JEDI), "jedi-language-server is not installed")
class JediTestCase(unittest.TestCase):
    def setUp(self):
        from qtedit.main_window import MainWindow
        self.tmp = tempfile.mkdtemp(prefix="qtedit-lsp-jedi-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        open(os.path.join(self.tmp, "pyproject.toml"), "w").close()
        self.path = os.path.join(self.tmp, "prog.py")
        with open(self.path, "w") as f:
            f.write(TEXT)
        prefs = get_global_prefs()
        disabled = [s.id for s in servers.DEFAULT_SERVERS if s.id != "jedi"]
        for name, value in (("lsp_enabled", True), (servers.PREF_DISABLED, disabled),
                            (servers.PREF_SERVERS, [dict(servers.ServerSpec(
                                "jedi", "jedi-language-server", [[JEDI]], servers.PY, {".py": "python"},
                                servers.PY_ROOTS).to_dict())])):
            prefs.set(name, value)
            self.addCleanup(prefs.delete, name)
        self.window = MainWindow(restore=False)
        self.addCleanup(lambda: (self.window.close_without_asking(), self.window.deleteLater(),
                                 _app.processEvents()))
        self.window.open_file(self.path)
        self.editor = self.window._editor()
        self.lsp = self.window.lsp()
        self.assertTrue(wait_for(lambda: self.lsp.handles(self.editor)
                                 and self.lsp.manager.doc_of(self.editor).opened))

    def pos_of(self, text, offset=0):
        current = self.editor.current_text()
        return len(current[:current.index(text) + offset].encode("utf-8"))

    def collect(self, call, *args):
        box = []
        call(*args, lambda *result: box.append(result))
        self.assertTrue(wait_for(lambda: box))
        return box[0]

    def test_completion_hover_definition_rename(self):
        manager = self.lsp.manager
        items, _incomplete = self.collect(manager.completion, self.editor, self.pos_of("path.join", 2))
        self.assertIn("path", [i["label"] for i in items])

        contents = self.collect(manager.hover, self.editor, self.pos_of("double(21)", 2))[0]
        from qtedit.lsp import protocol
        self.assertIn("Twice the value", protocol.markup_to_text(contents))

        self.editor.gotoPos(self.pos_of("double(21)", 1))
        self.window.go_to_definition(self.editor)
        self.assertTrue(wait_for(lambda: self.editor.lineFromPosition(self.editor.currentPos()) == 3))

        self.editor.gotoPos(self.pos_of("result =", 1))
        self.lsp.rename(self.editor, ask=lambda placeholder: "total")
        self.assertTrue(wait_for(lambda: "total = double(21)" in self.editor.current_text()))
        self.assertIn('"b"), total)', self.editor.current_text())

    def test_syntax_error_diagnostic(self):
        get_global_prefs().set("editUseLinting", True)
        self.addCleanup(get_global_prefs().delete, "editUseLinting")
        self.editor.insertText(self.editor.length(), "def broken(:\n")
        self.assertTrue(wait_for(lambda: self.editor.lint.results is not None
                                 and self.editor.lint.results.num_errors() >= 1))


if __name__ == "__main__":
    unittest.main()
