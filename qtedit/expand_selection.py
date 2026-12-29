"""Expand Selection and Shrink Selection: each Expand grows the selection
to the next larger piece of code around it (the word, a string's
contents, the string, the contents of the brackets around it, the
brackets, the line's text, the line, the enclosing fold block, the
document); Shrink goes back the same way.

Komodo had Select Block (the fold block) and Select Delimited Block
(the text in quotes or brackets); this does both and more, step by
step, in any language: strings and comments are told by their styles,
so brackets inside them don't count.
"""
STRING_STYLES = frozenset({2, 16})  # editor.TOKEN_STYLES: strings, regexes
COMMENT_STYLES = frozenset({1})
OPENERS = {"(": ")", "[": "]", "{": "}"}
CLOSERS = {v: k for k, v in OPENERS.items()}
QUOTES = "'\"`"
FOLDLEVELHEADERFLAG = 0x2000
MAX_SCAN = 200000  # bytes looked through for brackets each way


def _char(editor, pos):
    return chr(editor.charAt(pos) & 0xFF)


def _is_word_char(ch):
    return ch.isalnum() or ch == "_" or ord(ch) >= 0x80


def word_range(editor, pos):
    start = editor.wordStartPosition(pos, True)
    end = editor.wordEndPosition(pos, True)
    return (start, end) if end > start else None


def style_run(editor, pos, styles):
    """(start, end) of the run of the given styles around pos, or None."""
    length = editor.length()
    if pos >= length or editor.styleAt(pos) not in styles:
        if pos > 0 and editor.styleAt(pos - 1) in styles:
            pos -= 1
        else:
            return None
    start = pos
    while start > 0 and editor.styleAt(start - 1) in styles:
        start -= 1
    end = pos
    while end < length and editor.styleAt(end) in styles:
        end += 1
    return start, end


def string_ranges(editor, start, end):
    """The string around [start, end): its contents and the whole string."""
    run = style_run(editor, start, STRING_STYLES)
    if run is None or run[1] < end:
        return []
    s, e = run
    result = []
    # Prefixes (r"", f'', b"") and the quotes themselves.
    inner_s = s
    while inner_s < e and _char(editor, inner_s).isalpha():
        inner_s += 1
    quote = _char(editor, inner_s) if inner_s < e else ""
    if quote in QUOTES:
        q = inner_s
        while q < e and _char(editor, q) == quote and q - inner_s < 3:
            q += 1
        width = q - inner_s
        if e - width >= q and all(_char(editor, i) == quote for i in range(e - width, e)):
            result.append((q, e - width))
    result.append((s, e))
    return result


def _code(editor, pos):
    return editor.styleAt(pos) not in STRING_STYLES | COMMENT_STYLES


def bracket_pair(editor, start, end):
    """The innermost brackets in code around [start, end): (open, close)
    positions, or None."""
    depth = {c: 0 for c in CLOSERS}
    pos = start - 1
    lowest = max(0, start - MAX_SCAN)
    while pos >= lowest:
        ch = _char(editor, pos)
        if ch in CLOSERS and _code(editor, pos):
            depth[ch] += 1
        elif ch in OPENERS and _code(editor, pos):
            closer = OPENERS[ch]
            if depth[closer]:
                depth[closer] -= 1
            else:
                match = editor.braceMatch(pos, 0)
                if match >= end - 1 and match >= start:
                    return pos, match
        pos -= 1
    return None


def line_ranges(editor, start, end):
    first, last = editor.lineFromPosition(start), editor.lineFromPosition(end)
    line_start, line_end = editor.positionFromLine(first), editor.lineEndPosition(last)
    text_start = editor.lineIndentPosition(first)
    result = []
    if text_start < line_end:
        trimmed_end = line_end
        while trimmed_end > text_start and _char(editor, trimmed_end - 1) in " \t":
            trimmed_end -= 1
        result.append((text_start, trimmed_end))
    full_end = editor.positionFromLine(last + 1) if last + 1 < editor.lineCount() else editor.length()
    result.append((line_start, full_end))
    return result


def fold_ranges(editor, start, end):
    """The fold blocks around [start, end), innermost first."""
    result = []
    line = editor.lineFromPosition(start)
    end_line = editor.lineFromPosition(max(start, end - 1))
    header = line if editor.foldLevel(line) & FOLDLEVELHEADERFLAG else editor.foldParent(line)
    while header >= 0:
        last = editor.lastChild(header, -1)
        if last >= end_line:
            block_end = editor.positionFromLine(last + 1) if last + 1 < editor.lineCount() else editor.length()
            result.append((editor.positionFromLine(header), block_end))
        header = editor.foldParent(header)
    return result


def candidates(editor, start, end):
    """Ranges around [start, end), any order."""
    found = []
    if start == end:
        word = word_range(editor, start)
        if word:
            found.append(word)
    elif all(_is_word_char(_char(editor, i)) for i in range(start, end)):
        word = word_range(editor, start)
        if word:
            found.append(word)
    found += string_ranges(editor, start, end)
    comment = style_run(editor, start, COMMENT_STYLES)
    if comment is not None and comment[1] >= end:
        found.append(comment)
    pair = bracket_pair(editor, start, end)
    while pair is not None:
        open_pos, close_pos = pair
        found += [(open_pos + 1, close_pos), (open_pos, close_pos + 1)]
        if open_pos == 0:
            break
        pair = bracket_pair(editor, open_pos, close_pos + 1)
        if len(found) > 40:
            break
    found += line_ranges(editor, start, end)
    found += fold_ranges(editor, start, end)
    found.append((0, editor.length()))
    return found


def next_range(editor, start, end):
    """The smallest candidate that holds [start, end) and is larger."""
    bigger = [(s, e) for s, e in candidates(editor, start, end)
              if s <= start and e >= end and (s, e) != (start, end)]
    return min(bigger, key=lambda r: (r[1] - r[0], -r[0])) if bigger else None


def expand(editor):
    start, end = editor.selectionStart(), editor.selectionEnd()
    stack = getattr(editor, "_expand_stack", None)
    if not stack or stack[-1] != (start, end):
        stack = editor._expand_stack = [(start, end)]
    found = next_range(editor, start, end)
    if found is None:
        return False
    stack.append(found)
    editor.setSel(found[0], found[1])
    return True


def shrink(editor):
    start, end = editor.selectionStart(), editor.selectionEnd()
    stack = getattr(editor, "_expand_stack", None)
    if not stack or stack[-1] != (start, end) or len(stack) < 2:
        return False
    stack.pop()
    s, e = stack[-1]
    editor.setSel(s, e)
    if s == e:
        editor._expand_stack = None
    return True


# Commands and the menu --------------------------------------------------------

EXPAND = "cmd_expandSelection"
SHRINK = "cmd_shrinkSelection"
COMMANDS = [
    (EXPAND, "Expand Selection", "Expand the selection to the next larger syntax unit", "Ctrl+Shift+Up"),
    (SHRINK, "Shrink Selection", "Shrink the selection back to the previous unit", "Ctrl+Shift+Down"),
]
MENU_ANCHOR = "menu_selectToMatchingBrace"
_registered = False


def register():
    global _registered
    if _registered:
        return
    _registered = True
    from qtedit import keybindings
    for command, _label, description, keys in COMMANDS:
        keybindings.register_description(command, "Editor: " + description)
        keybindings.set_addon_keys(command, [keys])


def insert_menu(nodes):
    """Edit > Select (and the editor context menu's Select): the two
    items after Select to Matching Brace."""
    def walk(children):
        result = []
        for child in children:
            if child.get("children"):
                child = dict(child, children=walk(child["children"]))
            result.append(child)
            if child.get("command") == "cmd_selectToMatchingBrace":
                prefix = child.get("id", MENU_ANCHOR)
                result += [{"type": "menuitem", "id": f"{prefix}_{command}", "label": label,
                            "command": command, "children": []}
                           for command, label, _description, _keys in COMMANDS]
        return result
    return walk(nodes)
