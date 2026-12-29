"""Highlighting after edits in large documents: the styles after each
edit are the ones a full lex gives, small documents are lexed whole,
and the full pass on a thread brings fold levels up to date."""
import os
import random
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from qtedit import incremental_highlight  # noqa: E402
from qtedit.editor import CodeEditor, _style_id_for  # noqa: E402

_app = QApplication.instance() or QApplication([])

BLOCK = '''

class Thing{n}(object):
    """A docstring
    over lines {n}."""

    def method(self, value="text {n}"):
        # a comment
        if value:
            return [value, {n}, 'quoted']
        return None
'''


def full_styles(editor):
    out = bytearray()
    for token_type, value in editor._lexer.get_tokens(editor.current_text()):
        out += bytes([_style_id_for(token_type)]) * len(value.encode("utf-8"))
    return bytes(out[:editor.length()])


def current_styles(editor):
    return bytes(editor.styleAt(i) for i in range(editor.length()))


class IncrementalTestCase(unittest.TestCase):
    def setUp(self):
        self.editor = CodeEditor()
        self.addCleanup(self.editor.deleteLater)
        self.editor.set_komodo_language("Python3")
        self.editor.setText("".join(BLOCK.format(n=n) for n in range(300)))
        self.assertGreater(self.editor.length(), incremental_highlight.THRESHOLD)
        self.assertTrue(self.editor._incremental_highlighting())

    def test_edits_style_like_a_full_lex(self):
        rng = random.Random(4)
        for edit in ['"""\n', "x", "'", "#", "\n", '"""', "(", "  "] * 3:
            line = rng.randrange(self.editor.lineCount())
            pos = min(self.editor.positionFromLine(line) + rng.randrange(8), self.editor.length())
            self.editor.insertText(pos, edit)
            self.assertEqual(current_styles(self.editor), full_styles(self.editor), (edit, line))
        # Deleting what was typed.
        for _ in range(10):
            pos = rng.randrange(self.editor.length() - 4)
            self.editor.setTargetRange(pos, pos + 3)
            self.editor.replaceTarget("")
            self.assertEqual(current_styles(self.editor), full_styles(self.editor))

    def test_fast(self):
        start = time.perf_counter()
        for i in range(10):
            self.editor.insertText(5000 + i, "x")
        self.assertLess((time.perf_counter() - start) / 10, 0.05)

    def test_full_pass_updates_folding(self):
        pos = self.editor.length()
        self.editor.insertText(pos, "\ndef added():\n    return 1\n")
        line = self.editor.lineFromPosition(pos) + 1
        self.assertTrue(self.editor._full_pass_timer.isActive())
        self.editor._full_pass_timer.stop()
        self.editor._start_full_pass()
        end = time.monotonic() + 10
        while time.monotonic() < end and not (self.editor.foldLevel(line) & 0x2000):
            _app.processEvents()
            time.sleep(0.01)
        self.assertTrue(self.editor.foldLevel(line) & 0x2000)  # SC_FOLDLEVELHEADERFLAG

    def test_stale_full_pass_is_dropped(self):
        before = current_styles(self.editor)
        self.editor._apply_full_pass(self.editor.edit_generation - 1, self.editor._lexer, [(10, 2)], None)
        self.assertEqual(current_styles(self.editor), before)

    def test_small_documents_are_lexed_whole(self):
        editor = CodeEditor()
        self.addCleanup(editor.deleteLater)
        editor.set_komodo_language("Python3")
        editor.setText("x = 1\n")
        self.assertFalse(editor._incremental_highlighting())
        editor.insertText(0, '"""')
        self.assertEqual(current_styles(editor), full_styles(editor))


if __name__ == "__main__":
    unittest.main()
