"""Incremental UDL colouring: after random edits the spans (and in an
editor, Scintilla's styles) are the ones a full run gives."""
import os
import random
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from qtedit import incremental_highlight  # noqa: E402
from qtedit.editor import CodeEditor  # noqa: E402
from qtedit.udl.incremental import UdlColoring  # noqa: E402
from qtedit.udl.interpreter import UDLInterpreter  # noqa: E402
from qtedit.udl.lexres import find_lexres_for_language, parse_lexres  # noqa: E402

_app = QApplication.instance() or QApplication([])

PHP = """<html>
<body>
<?php
// comment
$x = "str $y {$z}";
/* block
 comment */
function f($a) {
    return <<<EOT
heredoc $a ü
EOT;
}
echo 'q';
?>
<p class="c">text</p>
<script>
var s = 'x'; // js
</script>
<style>p { color: red; }</style>
"""
DJANGO = """{% extends 'a' %}
<div>{{ x|f }}</div>
{# c #}
{% for i in l %}<p>{{ i }}</p>{% endfor %}
<script>var q = "{{ v }}";</script>
"""
PIECES = ["a", " ", "$", "<", ">", "{", "}", "'", '"', "\n", "/*", "*/", "<?php ", "?>", "<!--", "-->",
          "{{", "}}", "{%", "%}", "<<<EOT\n", "\nEOT;\n", "ü"]


def merged(spans):
    result = []
    for start, end, style in spans:
        if start == end:
            continue
        if result and result[-1][2] == style and result[-1][1] == start:
            result[-1] = (result[-1][0], end, style)
        else:
            result.append((start, end, style))
    return result


class ColoringTestCase(unittest.TestCase):
    def check(self, language, sample, edits=150):
        interpreter = UDLInterpreter(parse_lexres(find_lexres_for_language(language)))
        rng = random.Random(language)
        text = sample * 15
        coloring = UdlColoring.full(interpreter, text)
        self.assertGreater(len(coloring.checkpoints), text.count("\n") // 2)
        for _ in range(edits):
            position = rng.randrange(len(text) + 1)
            removed = min(rng.choice([0, 0, 1, 3]), len(text) - position)
            inserted = rng.choice(PIECES) if rng.random() < 0.8 else ""
            text = text[:position] + inserted + text[position + removed:]
            start, end = coloring.recolor(interpreter, text, position, removed, len(inserted))
            self.assertLessEqual(start, position)
            self.assertEqual(merged(coloring.spans), merged(interpreter.colorize(text)))

    def test_php(self):
        self.check("PHP", PHP)

    def test_django(self):
        self.check("Django", DJANGO)


class EditorTestCase(unittest.TestCase):
    def test_styles_after_edits(self):
        editor = CodeEditor()
        self.addCleanup(editor.deleteLater)
        editor.set_komodo_language("PHP")
        text = PHP * 140
        self.assertGreater(len(text.encode("utf-8")), incremental_highlight.THRESHOLD)
        editor.setText(text)
        self.assertTrue(editor._incremental_udl())
        rng = random.Random(7)
        for _ in range(40):
            position = rng.randrange(editor.length())
            if rng.random() < 0.7:
                editor.insertText(position, rng.choice(PIECES))
            else:
                # whole characters only (ü is two bytes)
                end = editor.positionAfter(position)
                editor.deleteRange(position, end - position)
        incremental = [editor.styleAt(i) for i in range(editor.length())]
        runs = editor._udl_runs
        editor._rehighlight()
        self.assertEqual(incremental, [editor.styleAt(i) for i in range(editor.length())])
        self.assertEqual(runs, editor._udl_runs)
        levels = [editor.foldLevel(line) for line in range(editor.lineCount())]
        editor._udl_fold_pass()
        self.assertEqual(levels, [editor.foldLevel(line) for line in range(editor.lineCount())])
