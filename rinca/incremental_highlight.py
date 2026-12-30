"""Highlighting after an edit in a large document without lexing all of
it again: Pygments lexes from a line above the change that starts
outside a string or comment, and stops once the styles it produces at
line starts agree again with the ones Scintilla kept (Scintilla moves a
document's styles along with inserted and deleted text). A full pass on
a thread, once typing pauses, puts right anything the shortcut got
wrong and brings the fold levels up to date.

Komodo's Scintilla lexers were incremental; Rinca Edit's Pygments ones lex
the whole document, which took half a second per keystroke in a file of
7500 lines.
"""
import threading

# Documents smaller than this (bytes) are lexed whole after each edit.
THRESHOLD = 30000
# Styles a line may not start with to be a restart point: comments,
# strings, regular expressions, preprocessor lines (editor.TOKEN_STYLES).
UNSAFE_STYLES = frozenset({1, 2, 16, 18})
RESYNC_LINES = 3  # line starts that must agree before stopping
MAX_LINES = 4000  # lines restyled at most; the full pass does the rest
FULL_PASS_DELAY = 600  # ms of quiet before the full pass


def restart_line(editor, line):
    """A line at or above the one before `line` whose first character
    is styled as code (not as a string or comment continuing from
    above): Pygments, starting fresh there, is in its root state. Inside
    a long string or comment that may be far up, or the first line."""
    candidate = max(line - 1, 0)
    while candidate > 0:
        start = editor.positionFromLine(candidate)
        if editor.lineEndPosition(candidate) > start and editor.styleAt(start) not in UNSAFE_STYLES:
            return candidate
        candidate -= 1
    return 0


def restyle(editor, lexer, style_for, position, edit_end):
    """Restyle from a restart point above `position` until the styles
    agree again past `edit_end` (byte positions after the edit).
    Returns whether they did (False: the full pass has to finish)."""
    length = editor.length()
    first = restart_line(editor, editor.lineFromPosition(position))
    start = editor.positionFromLine(first)
    end_line = editor.lineFromPosition(min(edit_end, length))
    sync_from = editor.positionFromLine(end_line + 1) if end_line + 1 < editor.lineCount() else length
    last_line = end_line + MAX_LINES
    text = editor.textRange(start, length)
    pos = start
    at_line_start = True
    agreeing = 0
    for token_type, value in lexer.get_tokens(text):
        size = len(value.encode("utf-8"))
        if not size:
            continue
        if pos >= length:
            break
        style = style_for(token_type)
        if at_line_start and pos >= sync_from:
            if editor.styleAt(pos) == style:
                agreeing += 1
                if agreeing >= RESYNC_LINES:
                    return True
            else:
                agreeing = 0
            if editor.lineFromPosition(pos) > last_line:
                return False
        size = min(size, length - pos)
        editor.startStyling(pos, 0)
        editor.setStyling(size, style)
        pos += size
        at_line_start = value.endswith("\n")
    return True


def full_pass(lexer, style_for, text, fold_levels):
    """(runs of (byte length, style), fold levels) for the whole text;
    safe to run on a thread."""
    tokens = list(lexer.get_tokens(text))
    runs = []
    for token_type, value in tokens:
        size = len(value.encode("utf-8"))
        if size:
            runs.append((size, style_for(token_type)))
    levels = fold_levels(text, tokens) if fold_levels is not None else None
    return runs, levels


def start_full_pass(lexer, style_for, text, fold_levels, done):
    """full_pass on a thread; done(runs, levels) from that thread (or
    done(None, None) when lexing failed)."""
    def run():
        try:
            result = full_pass(lexer, style_for, text, fold_levels)
        except Exception:  # noqa: BLE001 - a lexer bug must not take the editor down
            result = (None, None)
        done(*result)
    thread = threading.Thread(target=run, name="highlight", daemon=True)
    thread.start()
    return thread
