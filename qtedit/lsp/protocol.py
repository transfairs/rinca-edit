"""The Language Server Protocol's wire format and data conversions.

- encode / FrameReader: JSON-RPC messages with a Content-Length header.
- Positions: LSP counts lines from 0 and columns in code units of the
  negotiated encoding (UTF-16 unless the server picked UTF-8 or UTF-32);
  Scintilla counts bytes of UTF-8.
- uri_from_path / path_from_uri: file: URIs.
- snippet_to_live_text: an LSP snippet as Komodo's tabstop live text.
- markup_to_text / markup_to_html: hover and documentation contents.
"""
import json
import os
import re
import sys
from urllib.parse import quote, unquote, urlparse

UTF8, UTF16, UTF32 = "utf-8", "utf-16", "utf-32"


def encode(message):
    body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


class FrameReader:
    """Splits a byte stream into messages; feed() returns those complete."""

    def __init__(self):
        self._buf = b""
        self._length = None

    def feed(self, data):
        self._buf += data
        messages = []
        while True:
            if self._length is None:
                end = self._buf.find(b"\r\n\r\n")
                if end < 0:
                    return messages
                length = None
                for line in self._buf[:end].split(b"\r\n"):
                    name, _, value = line.partition(b":")
                    if name.strip().lower() == b"content-length":
                        try:
                            length = int(value.strip())
                        except ValueError:
                            length = None
                self._buf = self._buf[end + 4:]
                if length is None:
                    continue  # a header without a length: skip it
                self._length = length
            if len(self._buf) < self._length:
                return messages
            body, self._buf = self._buf[:self._length], self._buf[self._length:]
            self._length = None
            try:
                messages.append(json.loads(body.decode("utf-8")))
            except ValueError:
                pass


# URIs ------------------------------------------------------------------------

def uri_from_path(path):
    path = os.path.abspath(path)
    if sys.platform == "win32":
        path = "/" + path.replace("\\", "/")
    return "file://" + quote(path, safe="/:")


def path_from_uri(uri):
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    path = unquote(parsed.path)
    if sys.platform == "win32":
        path = path.lstrip("/").replace("/", "\\")
    elif parsed.netloc:
        path = f"//{parsed.netloc}{path}"
    return path


# Positions -------------------------------------------------------------------

def units(text, encoding):
    """The length of text in code units of the encoding."""
    if encoding == UTF8:
        return len(text.encode("utf-8"))
    if encoding == UTF32:
        return len(text)
    return len(text.encode("utf-16-le")) // 2


def char_index(line_text, column, encoding):
    """The character index in line_text of a column in code units
    (clamped to the line)."""
    if encoding == UTF32:
        return max(0, min(column, len(line_text)))
    count = 0
    for i, ch in enumerate(line_text):
        if count >= column:
            return i
        count += len(ch.encode("utf-8")) if encoding == UTF8 else (2 if ord(ch) > 0xFFFF else 1)
    return len(line_text)


def _line_text(ed, line):
    start = ed.positionFromLine(line)
    end = ed.lineEndPosition(line)
    return ed.textRange(start, end) if end > start else ""


def lsp_position(ed, pos, encoding=UTF16):
    """{line, character} of the Scintilla byte position pos."""
    line = ed.lineFromPosition(pos)
    start = ed.positionFromLine(line)
    before = ed.textRange(start, pos) if pos > start else ""
    return {"line": line, "character": units(before, encoding)}


def editor_position(ed, position, encoding=UTF16):
    """The Scintilla byte position of an LSP position (clamped)."""
    line = int(position.get("line", 0))
    if line >= ed.lineCount():
        return ed.length()
    if line < 0:
        return 0
    text = _line_text(ed, line)
    index = char_index(text, int(position.get("character", 0)), encoding)
    return ed.positionFromLine(line) + len(text[:index].encode("utf-8"))


def lsp_range(ed, start, end, encoding=UTF16):
    return {"start": lsp_position(ed, start, encoding), "end": lsp_position(ed, end, encoding)}


def editor_range(ed, rng, encoding=UTF16):
    return editor_position(ed, rng["start"], encoding), editor_position(ed, rng["end"], encoding)


def text_offset(text, position, encoding=UTF16):
    """The str index in text of an LSP position (files not open)."""
    line = int(position.get("line", 0))
    lines = text.splitlines(True)
    if line >= len(lines):
        return len(text)
    offset = sum(len(lines[i]) for i in range(line))
    line_text = lines[line].rstrip("\r\n")
    return offset + char_index(line_text, int(position.get("character", 0)), encoding)


def apply_text_edits(text, edits, encoding=UTF16):
    """TextEdit[] applied to str text (from the end, as they don't overlap)."""
    spans = []
    for edit in edits:
        rng = edit["range"]
        spans.append((text_offset(text, rng["start"], encoding), text_offset(text, rng["end"], encoding),
                      edit.get("newText", "")))
    for start, end, new in sorted(spans, key=lambda s: (s[0], s[1]), reverse=True):
        text = text[:start] + new + text[end:]
    return text


# Snippets --------------------------------------------------------------------

def _escape_live(text):
    return text.replace("[[%", "[ [%")


class _SnippetParser:
    """The LSP snippet grammar: $1, ${1}, ${1:placeholder}, ${1|a,b|},
    $name, ${name:default}, with \\$ \\} \\\\ escapes."""

    def __init__(self, text):
        self.text = text
        self.i = 0
        self.has_stops = False

    def parse(self, closing=False):
        out = []
        text = self.text
        while self.i < len(text):
            ch = text[self.i]
            if ch == "\\" and self.i + 1 < len(text) and text[self.i + 1] in "$}\\,|":
                out.append(_escape_live(text[self.i + 1]))
                self.i += 2
            elif closing and ch == "}":
                self.i += 1
                return "".join(out)
            elif ch == "$":
                out.append(self._dollar())
            else:
                out.append(_escape_live(ch))
                self.i += 1
        return "".join(out)

    def _dollar(self):
        text = self.text
        self.i += 1
        m = re.match(r"\d+", text[self.i:])
        if m:
            self.i += m.end()
            return self._stop(int(m.group()), "")
        m = re.match(r"[A-Za-z_]\w*", text[self.i:])
        if m:
            self.i += m.end()
            return variable_value(m.group())
        if self.i < len(text) and text[self.i] == "{":
            self.i += 1
            m = re.match(r"(\d+)|([A-Za-z_]\w*)", text[self.i:])
            if not m:
                return "${"
            self.i += m.end()
            rest = text[self.i:self.i + 1]
            if rest == "}":
                self.i += 1
                return self._stop(int(m.group(1)), "") if m.group(1) else variable_value(m.group(2))
            if rest == ":":
                self.i += 1
                inner = self.parse(closing=True)
                if m.group(1):
                    return self._stop(int(m.group(1)), inner)
                return variable_value(m.group(2)) or inner
            if rest == "|" and m.group(1):
                end = text.find("|}", self.i + 1)
                if end < 0:
                    end = len(text)
                choices = text[self.i + 1:end].split(",")
                self.i = end + 2
                return self._stop(int(m.group(1)), choices[0] if choices else "")
            if rest == "/":  # a transform: keep only the plain value
                end = text.find("}", self.i)
                self.i = len(text) if end < 0 else end + 1
                return variable_value(m.group(2)) if m.group(2) else self._stop(int(m.group(1)), "")
            return ""
        return "$"

    def _stop(self, number, placeholder):
        self.has_stops = True
        if number == 0:
            # The final caret: an unnumbered empty tabstop, visited last.
            return "[[%tabstop:" + placeholder + "]]" if placeholder else "[[%tabstop]]"
        return f"[[%tabstop{number}:{placeholder}]]" if placeholder else f"[[%tabstop{number}]]"


def variable_value(name):
    """The snippet variables a server can use (TM_*, CURRENT_*): those
    without editor context are empty."""
    import datetime
    now = datetime.datetime.now()
    return {
        "CURRENT_YEAR": f"{now.year}", "CURRENT_YEAR_SHORT": f"{now.year % 100:02d}",
        "CURRENT_MONTH": f"{now.month:02d}", "CURRENT_DATE": f"{now.day:02d}",
        "CURRENT_HOUR": f"{now.hour:02d}", "CURRENT_MINUTE": f"{now.minute:02d}",
        "CURRENT_SECOND": f"{now.second:02d}",
    }.get(name, "")


def snippet_to_live_text(snippet):
    """(live text, whether it has tabstops)."""
    parser = _SnippetParser(snippet)
    text = parser.parse()
    return text, parser.has_stops


def snippet_to_plain(snippet):
    """The snippet's text with placeholders and without stops."""
    text, _ = snippet_to_live_text(snippet)
    return re.sub(r"\[\[%tabstop\d*:?(.*?)\]\]", r"\1", text)


# Markup ----------------------------------------------------------------------

def markup_to_markdown(contents):
    """Hover contents (MarkupContent, MarkedString or a list) as markdown."""
    if contents is None:
        return ""
    if isinstance(contents, str):
        return contents
    if isinstance(contents, list):
        return "\n\n---\n\n".join(filter(None, (markup_to_markdown(c) for c in contents)))
    if "kind" in contents:
        value = contents.get("value") or ""
        if contents["kind"] == "plaintext":
            return "```\n" + value + "\n```" if "\n" in value else value
        return value
    if "language" in contents:
        return f"```{contents['language']}\n{contents.get('value', '')}\n```"
    return str(contents.get("value", ""))


def markup_to_text(contents):
    """Hover contents as plain text: fences and emphasis dropped."""
    text = markup_to_markdown(contents)
    text = re.sub(r"^```\w*\n?|^```$", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n?---\n?", "\n", text)
    text = re.sub(r"(\*\*|__|`)", "", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def markup_to_html(contents):
    """Hover contents as HTML for a rich tooltip."""
    from PySide6.QtGui import QTextDocument
    doc = QTextDocument()
    doc.setMarkdown(markup_to_markdown(contents))
    return doc.toHtml()


# Kinds -----------------------------------------------------------------------

COMPLETION_KINDS = {
    1: "text", 2: "method", 3: "function", 4: "constructor", 5: "field", 6: "variable", 7: "class",
    8: "interface", 9: "module", 10: "property", 11: "unit", 12: "value", 13: "enum", 14: "keyword",
    15: "snippet", 16: "color", 17: "file", 18: "reference", 19: "folder", 20: "enum member",
    21: "constant", 22: "struct", 23: "event", 24: "operator", 25: "type parameter",
}

SYMBOL_KINDS = {
    1: "file", 2: "module", 3: "namespace", 4: "package", 5: "class", 6: "method", 7: "property",
    8: "field", 9: "constructor", 10: "enum", 11: "interface", 12: "function", 13: "variable",
    14: "constant", 15: "string", 16: "number", 17: "boolean", 18: "array", 19: "object", 20: "key",
    21: "null", 22: "enum member", 23: "struct", 24: "event", 25: "operator", 26: "type parameter",
}


def locations(result):
    """Location | Location[] | LocationLink[] | None as [(uri, range)]."""
    if not result:
        return []
    if isinstance(result, dict):
        result = [result]
    found = []
    for loc in result:
        if "targetUri" in loc:
            found.append((loc["targetUri"], loc.get("targetSelectionRange") or loc.get("targetRange")))
        elif "uri" in loc:
            found.append((loc["uri"], loc.get("range")))
    return found
