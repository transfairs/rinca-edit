"""Inline blame: the current line's last commit at the end of the line,
in grey (author, how long ago, the commit's subject), once the caret
rests on a line of a file in a git work tree. The Blame margin
(blame.py) shows every line's; this is the quieter view.

The buffer is blamed as it is (git blame --contents -), so a line
changed and not committed says so.
"""
import datetime
import os
import threading

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QColor

from qtedit import vcs

PREF = "blame_inline"
DELAY = 450
STYLE_DEFAULT = 32
EOL_ANNOTATION_STANDARD = 1
NOT_COMMITTED = "You, not committed yet"


def age(timestamp, now=None):
    """'3 days ago' and the like."""
    now = now or datetime.datetime.now(datetime.timezone.utc).timestamp()
    seconds = max(0, int(now - timestamp))
    for size, unit in ((365 * 86400, "year"), (30 * 86400, "month"), (7 * 86400, "week"), (86400, "day"),
                       (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = seconds // size
            return f"{count} {unit}{'s' if count != 1 else ''} ago"
    return "just now"


def describe(line, now=None):
    if not line.committed:
        return NOT_COMMITTED
    summary = line.summary if len(line.summary) <= 60 else line.summary[:59] + "…"
    return f"{line.author}, {age(line.author_time, now)} \u2022 {summary}"


class InlineBlame(QObject):
    _result = Signal(object, int, int, object)  # editor, edit generation, line, BlameLine or None

    def __init__(self, window, enabled):
        super().__init__(window)
        self.window = window
        self.enabled = enabled  # () -> bool
        self.editor = None
        self.shown = None  # (editor, line, text)
        self._line = -1
        self._roots = {}  # directory -> work tree root or None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DELAY)
        self._timer.timeout.connect(self.query)
        self._result.connect(self._show)

    def set_editor(self, editor):
        if editor is self.editor:
            return
        self.clear()
        if self.editor is not None:
            try:
                self.editor.updateUi.disconnect(self._caret_moved)
                self.editor.modified.disconnect(self._modified)
            except (RuntimeError, TypeError):
                pass
        self.editor = editor if hasattr(editor, "current_text") else None
        self._line = -1
        if self.editor is not None:
            self.editor.updateUi.connect(self._caret_moved)
            self.editor.modified.connect(self._modified)
            self._caret_moved()

    def refresh(self):
        """After the pref changed."""
        self.clear()
        self._line = -1
        if self.editor is not None:
            self._caret_moved()

    def _caret_moved(self, *_args):
        if self.editor is None or not self.enabled():
            return
        line = self.editor.lineFromPosition(self.editor.currentPos())
        if line != self._line:
            self._line = line
            self.clear()
            self._timer.start()

    def _modified(self, mod_type, *_rest):
        if mod_type & 0x3:
            self.clear()
            self._timer.start()

    def root(self, path):
        directory = os.path.dirname(path)
        if directory not in self._roots:
            self._roots[directory] = vcs.repo_root(path)
        return self._roots[directory]

    def query(self):
        editor = self.editor
        if editor is None or not self.enabled() or editor.selectionStart() != editor.selectionEnd():
            return
        path = getattr(editor, "filepath", None)
        if not path or "://" in path or not os.path.isfile(path):
            return
        root = self.root(path)
        if root is None:
            return
        line = editor.lineFromPosition(editor.currentPos())
        generation, text, rel = editor.edit_generation, editor.current_text(), vcs.relative_path(root, path)

        def run():
            code, out, _err = vcs._run(root, ["blame", "--porcelain", "-L", f"{line + 1},{line + 1}",
                                              "--contents", "-", "--", rel], input=text)
            found = vcs.parse_blame(out) if code == 0 else []
            try:
                self._result.emit(editor, generation, line, found[0] if found else None)
            except RuntimeError:
                pass
        threading.Thread(target=run, name="inline blame", daemon=True).start()

    def _style(self, editor):
        base = getattr(editor, "_inline_blame_style", None)
        if base is None:
            base = editor._inline_blame_style = editor.allocateExtendedStyles(1)
        editor.styleSetFont(base, editor.styleFont(STYLE_DEFAULT))
        editor.styleSetSize(base, editor.styleSize(STYLE_DEFAULT))
        editor.styleSetBack(base, editor.styleBack(STYLE_DEFAULT))
        fore, back = QColor(editor.styleFore(STYLE_DEFAULT)), QColor(editor.styleBack(STYLE_DEFAULT))
        editor.styleSetFore(base, QColor((fore.red() + back.red() * 2) // 3, (fore.green() + back.green() * 2) // 3,
                                         (fore.blue() + back.blue() * 2) // 3))
        editor.styleSetItalic(base, True)
        return base

    def _show(self, editor, generation, line, blame):
        if (blame is None or editor is not self.editor or not self.enabled()
                or editor.edit_generation != generation
                or editor.lineFromPosition(editor.currentPos()) != line
                or editor.eOLAnnotationText(line)):  # an AI suggestion or another note is there
            return
        text = "    " + describe(blame)
        base = self._style(editor)
        editor.eOLAnnotationSetStyleOffset(base)
        editor.eOLAnnotationSetText(line, text)
        editor.eOLAnnotationSetStyle(line, 0)
        editor.eOLAnnotationSetVisible(EOL_ANNOTATION_STANDARD)
        self.shown = (editor, line, text)

    def clear(self):
        if self.shown is None:
            return
        editor, line, text = self.shown
        self.shown = None
        try:
            # Lines inserted or deleted above moved it: look around, then everywhere.
            count = editor.lineCount()
            near = range(max(0, line - 50), min(count, line + 51))
            for candidate in list(near) + [n for n in range(count) if n not in near]:
                if editor.eOLAnnotationText(candidate) == text:
                    editor.eOLAnnotationSetText(candidate, "")
                    return
        except RuntimeError:
            pass
