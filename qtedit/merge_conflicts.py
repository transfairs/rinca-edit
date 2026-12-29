"""Merge conflicts in the editor: the blocks git left in a file
(conflicts.py) get line backgrounds (the current change, the common
ancestor's lines, the incoming change, the marker lines), and commands
take one side, the other, both or the ancestor's lines for the block at
the caret, or move to the next or previous block, without opening the
Resolve Conflicts window.
"""
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QColor

from qtedit import conflicts

# Marker numbers no other margin or feature uses (editor.py, editor_commands'
# bookmarks 6-18, trackchanges 22-24, the profiler's 20).
MARK_OURS = 10
MARK_THEIRS = 13
MARK_BASE = 21
MARK_HEADER = 19
MARKERS = (MARK_OURS, MARK_THEIRS, MARK_BASE, MARK_HEADER)
SC_MARK_BACKGROUND = 22
COLORS = {MARK_OURS: ("#2e9d4b", 48), MARK_THEIRS: ("#2f6fd0", 48), MARK_BASE: ("#888888", 40),
          MARK_HEADER: ("#7a7a7a", 90)}
DELAY = 300

BASE = "base"  # the common ancestor's lines (a fifth choice next to conflicts')


@dataclass
class Block:
    """One conflict's lines (0-based, end exclusive)."""
    start: int  # the <<<<<<< line
    ours: tuple
    base: tuple  # None without a base section
    separator: int  # the ======= line
    theirs: tuple
    end: int  # the >>>>>>> line
    conflict: conflicts.Conflict

    def contains(self, line):
        return self.start <= line <= self.end


def _count(text):
    return len(text.splitlines(True))


def blocks(text):
    """[Block] of a text, in order."""
    result = []
    line = 0
    for part in conflicts.parse(text):
        if not isinstance(part, conflicts.Conflict):
            line += _count(part)
            continue
        start = line
        ours = (start + 1, start + 1 + _count(part.ours))
        pos = ours[1]
        base = None
        if part.base is not None:
            base = (pos + 1, pos + 1 + _count(part.base))
            pos = base[1]
        separator = pos
        theirs = (separator + 1, separator + 1 + _count(part.theirs))
        end = theirs[1]
        result.append(Block(start, ours, base, separator, theirs, end, part))
        line = end + 1
    return result


def block_at(editor, line=None):
    if line is None:
        line = editor.lineFromPosition(editor.currentPos())
    return next((b for b in blocks(editor.current_text()) if b.contains(line)), None)


def resolve(editor, block, choice):
    """Put the chosen lines (conflicts.OURS, THEIRS, OURS_THEN_THEIRS or
    BASE) in place of the block, as one undo step."""
    if choice == BASE:
        text = block.conflict.base or ""
    else:
        text = block.conflict.text_for(choice)
    start = editor.positionFromLine(block.start)
    end = editor.positionFromLine(block.end + 1) if block.end + 1 < editor.lineCount() else editor.length()
    if end == editor.length() and not block.conflict.original.endswith(("\n", "\r")):
        text = text.rstrip("\r\n")
    editor.beginUndoAction()
    try:
        editor.setTargetRange(start, end)
        editor.replaceTarget(text)
    finally:
        editor.endUndoAction()
    editor.gotoPos(start)


def next_block(editor, direction):
    """The line of the next (direction 1) or previous (-1) block's start
    from the caret, wrapping; None without blocks."""
    found = blocks(editor.current_text())
    if not found:
        return None
    line = editor.lineFromPosition(editor.currentPos())
    if direction > 0:
        after = [b.start for b in found if b.start > line]
        return after[0] if after else found[0].start
    before = [b.start for b in found if b.start < line and not b.contains(line)]
    return before[-1] if before else found[-1].start


class ConflictMarks(QObject):
    """The backgrounds of one editor's conflict blocks, kept up to date
    while it is edited."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.count = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DELAY)
        self._timer.timeout.connect(self.update)
        for marker, (color, alpha) in COLORS.items():
            editor.markerDefine(marker, SC_MARK_BACKGROUND)
            editor.markerSetBack(marker, QColor(color))
            editor.markerSetAlpha(marker, alpha)
        editor.modified.connect(self._modified)
        self.update()

    def _modified(self, mod_type, *_rest):
        if mod_type & 0x3:  # SC_MOD_INSERTTEXT | SC_MOD_DELETETEXT
            self._timer.start()

    def update(self):
        editor = self.editor
        for marker in MARKERS:
            editor.markerDeleteAll(marker)
        found = blocks(editor.current_text())
        self.count = len(found)
        for block in found:
            for line in (block.start, block.separator, block.end):
                editor.markerAdd(line, MARK_HEADER)
            sections = [(block.ours, MARK_OURS), (block.base, MARK_BASE), (block.theirs, MARK_THEIRS)]
            for (first, end), marker in [(lines, m) for lines, m in sections if lines is not None]:
                for line in range(first, end):
                    editor.markerAdd(line, marker)
            if block.base is not None:
                editor.markerAdd(block.base[0] - 1, MARK_HEADER)
        return found


def marks_for(editor, create=True):
    """The editor's ConflictMarks: made the first time its text has a
    conflict (create), None while it never had one."""
    marks = getattr(editor, "_conflict_marks", None)
    if marks is None and create and hasattr(editor, "current_text") and conflicts.has_conflicts(
            editor.current_text()):
        marks = editor._conflict_marks = ConflictMarks(editor)
    return marks
