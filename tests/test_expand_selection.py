"""Expand Selection and Shrink Selection: the steps from a word out to
the document and back, brackets inside strings and comments ignored."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from qtedit import expand_selection  # noqa: E402
from qtedit.editor import CodeEditor  # noqa: E402

_app = QApplication.instance() or QApplication([])

TEXT = '''def main():
    x = foo(bar("hello (world"), [1, 2])  # call (it)
    return x
'''


class ExpandTestCase(unittest.TestCase):
    def setUp(self):
        self.editor = CodeEditor()
        self.addCleanup(self.editor.deleteLater)
        self.editor.set_komodo_language("Python3")
        self.editor.setText(TEXT)

    def selected(self):
        return self.editor.getSelText()

    def steps(self, needle, offset=1):
        self.editor.gotoPos(TEXT.index(needle) + offset)
        result = []
        while expand_selection.expand(self.editor):
            result.append(self.selected())
            if self.selected() == TEXT:
                break
        return result

    def test_from_a_word_in_a_string(self):
        steps = self.steps("world")
        self.assertEqual(steps[:6], ["world", "hello (world", '"hello (world"', '("hello (world")',
                                     'bar("hello (world"), [1, 2]', 'foo(bar("hello (world"), [1, 2])'[3:]])
        self.assertIn('x = foo(bar("hello (world"), [1, 2])  # call (it)', steps)
        self.assertIn('    x = foo(bar("hello (world"), [1, 2])  # call (it)\n', steps)
        self.assertEqual(steps[-1], TEXT)

    def test_list_and_comment(self):
        steps = self.steps("2]", 0)
        self.assertEqual(steps[:3], ["2", "1, 2", "[1, 2]"])
        steps = self.steps("it)", 0)
        self.assertEqual(steps[:2], ["it", "# call (it)"])

    def test_shrink_goes_back(self):
        self.steps("world")
        before = []
        while expand_selection.shrink(self.editor):
            before.append(self.selected())
        self.assertEqual(before[-1], "")
        self.assertEqual(before[-2], "world")
        self.assertFalse(expand_selection.shrink(self.editor))

    def test_a_new_selection_starts_over(self):
        self.steps("world")
        self.editor.setSel(0, 3)
        self.assertTrue(expand_selection.expand(self.editor))
        self.assertEqual(self.selected(), "def main():")


if __name__ == "__main__":
    unittest.main()


class MenuTestCase(unittest.TestCase):
    def test_insert_menu(self):
        nodes = [{"type": "menu", "id": "m", "children": [
            {"type": "menuitem", "id": "menu_selectToMatchingBrace", "command": "cmd_selectToMatchingBrace"},
            {"type": "menuitem", "id": "other", "command": "cmd_other"}]}]
        children = expand_selection.insert_menu(nodes)[0]["children"]
        self.assertEqual([c["command"] for c in children],
                         ["cmd_selectToMatchingBrace", expand_selection.EXPAND, expand_selection.SHRINK, "cmd_other"])

    def test_window(self):
        import tempfile
        from qtedit.main_window import MainWindow
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "a.py")
            with open(path, "w") as handle:
                handle.write(TEXT)
            window = MainWindow(restore=False)
            self.addCleanup(window.deleteLater)
            window.open_file(path)
            commands = window._komodo_commands()
            editor = window._editor()
            editor.gotoPos(TEXT.index("hello") + 1)
            commands[expand_selection.EXPAND].run()
            self.assertEqual(editor.getSelText(), "hello")
            commands[expand_selection.EXPAND].run()
            commands[expand_selection.SHRINK].run()
            self.assertEqual(editor.getSelText(), "hello")
            from PySide6.QtGui import QAction
            labels = [a.text().replace("&", "").split("\t")[0] for a in window.menuBar().findChildren(QAction)]
            self.assertIn("Expand Selection", labels)
            from qtedit import keybindings
            self.assertIn("Ctrl+Shift+Up", keybindings.current().active_keys(expand_selection.EXPAND))
            editor.document_modified = False
            window.close()
