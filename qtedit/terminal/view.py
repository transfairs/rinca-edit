"""A terminal view: pyte keeps the screen (an xterm-256color terminal with
scrollback), this widget draws it and turns keys into what a terminal
sends. Mouse wheel scrolls back, a drag selects, Ctrl+Shift+C copies,
Ctrl+Shift+V pastes (bracketed when the program asked for that)."""
from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QGuiApplication, QPainter, QPalette
from PySide6.QtWidgets import QWidget

from qtedit.terminal.pty_process import PtyError, PtyProcess, default_shell

SCROLLBACK = 10000
BRACKETED_PASTE = 2004 << 5  # pyte keeps private modes shifted by 5
APP_CURSOR = 1 << 5  # DECCKM

ANSI_COLORS = {
    "black": "#2e3436", "red": "#cc0000", "green": "#4e9a06", "brown": "#c4a000", "blue": "#3465a4",
    "magenta": "#75507b", "cyan": "#06989a", "white": "#d3d7cf",
    "brightblack": "#555753", "brightred": "#ef2929", "brightgreen": "#8ae234", "brightbrown": "#fce94f",
    "brightblue": "#729fcf", "brightmagenta": "#ad7fa8", "bfightmagenta": "#ad7fa8", "brightcyan": "#34e2e2",
    "brightwhite": "#eeeeec",
}

_KEYS = {
    Qt.Key.Key_Return: b"\r", Qt.Key.Key_Enter: b"\r", Qt.Key.Key_Backspace: b"\x7f", Qt.Key.Key_Tab: b"\t",
    Qt.Key.Key_Escape: b"\x1b", Qt.Key.Key_Insert: b"\x1b[2~", Qt.Key.Key_Delete: b"\x1b[3~",
    Qt.Key.Key_PageUp: b"\x1b[5~", Qt.Key.Key_PageDown: b"\x1b[6~",
    Qt.Key.Key_F1: b"\x1bOP", Qt.Key.Key_F2: b"\x1bOQ", Qt.Key.Key_F3: b"\x1bOR", Qt.Key.Key_F4: b"\x1bOS",
    Qt.Key.Key_F5: b"\x1b[15~", Qt.Key.Key_F6: b"\x1b[17~", Qt.Key.Key_F7: b"\x1b[18~",
    Qt.Key.Key_F8: b"\x1b[19~", Qt.Key.Key_F9: b"\x1b[20~", Qt.Key.Key_F10: b"\x1b[21~",
    Qt.Key.Key_F11: b"\x1b[23~", Qt.Key.Key_F12: b"\x1b[24~",
}
_CURSOR_KEYS = {Qt.Key.Key_Up: "A", Qt.Key.Key_Down: "B", Qt.Key.Key_Right: "C", Qt.Key.Key_Left: "D",
                Qt.Key.Key_Home: "H", Qt.Key.Key_End: "F"}


def key_bytes(key, modifiers, text, app_cursor=False):
    """What a terminal sends for a key press (b"" for none)."""
    ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
    alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
    shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
    if key in _CURSOR_KEYS:
        letter = _CURSOR_KEYS[key]
        mod = 1 + (1 if shift else 0) + (2 if alt else 0) + (4 if ctrl else 0)
        if mod > 1:
            return f"\x1b[1;{mod}{letter}".encode()
        return f"\x1bO{letter}".encode() if app_cursor else f"\x1b[{letter}".encode()
    if key == Qt.Key.Key_Backtab:
        return b"\x1b[Z"
    if key in _KEYS:
        data = _KEYS[key]
        if key == Qt.Key.Key_Backspace and ctrl:
            data = b"\x08"
        return (b"\x1b" + data) if alt and key != Qt.Key.Key_Escape else data
    if ctrl and Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
        data = bytes([key - Qt.Key.Key_A + 1])
        return (b"\x1b" + data) if alt else data
    if ctrl and key in (Qt.Key.Key_BracketLeft, Qt.Key.Key_Backslash, Qt.Key.Key_BracketRight,
                        Qt.Key.Key_AsciiCircum, Qt.Key.Key_Underscore, Qt.Key.Key_Space, Qt.Key.Key_At):
        return {Qt.Key.Key_BracketLeft: b"\x1b", Qt.Key.Key_Backslash: b"\x1c", Qt.Key.Key_BracketRight: b"\x1d",
                Qt.Key.Key_AsciiCircum: b"\x1e", Qt.Key.Key_Underscore: b"\x1f", Qt.Key.Key_Space: b"\x00",
                Qt.Key.Key_At: b"\x00"}[key]
    if text:
        data = text.encode("utf-8")
        return (b"\x1b" + data) if alt and not ctrl else data
    return b""


def _color(name, default):
    if not name or name == "default":
        return default
    if name in ANSI_COLORS:
        return QColor(ANSI_COLORS[name])
    if len(name) == 6:
        try:
            int(name, 16)
            return QColor("#" + name)
        except ValueError:
            pass
    return default


class TerminalView(QWidget):
    title_changed = Signal(str)
    finished = Signal(int)

    def __init__(self, argv=None, cwd=None, env=None, parent=None, start=True):
        super().__init__(parent)
        self.setObjectName("terminal-view")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setStyleHint(QFont.StyleHint.TypeWriter)
        self.setFont(font)
        self.argv = argv or default_shell()
        self.cwd = cwd
        self.env = env
        self.cols, self.rows = 80, 24
        import pyte  # here: pyte and wcwidth take 20 ms to import, and most windows show no terminal
        self.screen = pyte.HistoryScreen(self.cols, self.rows, history=SCROLLBACK, ratio=0.5)
        self.stream = pyte.ByteStream(self.screen)
        self.scroll = 0  # lines scrolled back into the history
        self.selection = None  # (start (line, col), end (line, col)) in absolute lines
        self._selecting = False
        self.title = ""
        self.process = PtyProcess(self)
        self.process.data.connect(self.feed)
        self.process.finished.connect(self._finished)
        self.error = None
        self._repaint = QTimer(self)
        self._repaint.setSingleShot(True)
        self._repaint.setInterval(15)
        self._repaint.timeout.connect(self.update)
        self._update_metrics()
        if start:
            self.start()

    def start(self):
        try:
            self.process.start(self.argv, self.cwd, self.env, self.cols, self.rows)
        except PtyError as exc:
            self.error = str(exc)
            self.feed(f"\r\n{exc}\r\n".encode())

    # -- data

    def feed(self, data):
        self.stream.feed(data)
        if self.screen.title != self.title:
            self.title = self.screen.title
            self.title_changed.emit(self.title)
        if self.scroll:
            self.scroll = 0
        if not self._repaint.isActive():
            self._repaint.start()

    def send(self, data):
        if self.scroll:
            self.scroll = 0
            self.update()
        self.process.write(data)

    def paste(self, text):
        text = text.replace("\r\n", "\r").replace("\n", "\r")
        if BRACKETED_PASTE in self.screen.mode:
            text = "\x1b[200~" + text + "\x1b[201~"
        self.send(text.encode("utf-8"))

    def _finished(self, code):
        self.feed(f"\r\n[process exited with code {code}]\r\n".encode())
        self.finished.emit(code)

    def close_process(self):
        self.process.terminate()

    # -- text

    def lines(self):
        """All lines (history, then the screen), as lists of pyte Chars."""
        history = [self._row(line) for line in self.screen.history.top]
        return history + [self._row(self.screen.buffer[y]) for y in range(self.screen.lines)]

    def _row(self, line):
        default = self.screen.default_char
        return [line.get(x, default) if hasattr(line, "get") else line[x] for x in range(self.screen.columns)]

    def text(self, with_history=True):
        lines = self.lines() if with_history else [self._row(self.screen.buffer[y]) for y in range(self.screen.lines)]
        return "\n".join("".join(c.data for c in row).rstrip() for row in lines).rstrip("\n")

    def selected_text(self):
        if not self.selection:
            return ""
        (l1, c1), (l2, c2) = sorted(self.selection)
        lines = self.lines()
        out = []
        for n in range(l1, min(l2, len(lines) - 1) + 1):
            row = "".join(c.data for c in lines[n])
            start = c1 if n == l1 else 0
            end = c2 if n == l2 else len(row)
            out.append(row[start:end].rstrip())
        return "\n".join(out)

    # -- geometry

    def _update_metrics(self):
        metrics = QFontMetrics(self.font())
        self.cell_w = max(1, metrics.horizontalAdvance("M"))
        self.cell_h = max(1, metrics.height())
        self.ascent = metrics.ascent()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cols = max(2, (self.width() - 4) // self.cell_w)
        rows = max(1, (self.height() - 4) // self.cell_h)
        if (cols, rows) != (self.cols, self.rows):
            self.cols, self.rows = cols, rows
            self.screen.resize(rows, cols)
            self.process.resize(cols, rows)

    def _cell_at(self, point):
        col = max(0, min(self.cols, (point.x() - 2 + self.cell_w // 2) // self.cell_w))
        row = max(0, min(self.rows - 1, (point.y() - 2) // self.cell_h))
        first = len(self.screen.history.top) - self.scroll
        return first + row, col

    # -- painting

    def paintEvent(self, _event):
        painter = QPainter(self)
        palette = self.palette()
        default_bg = palette.color(QPalette.ColorRole.Base)
        default_fg = palette.color(QPalette.ColorRole.Text)
        painter.fillRect(self.rect(), default_bg)
        lines = self.lines()
        first = len(self.screen.history.top) - self.scroll
        selection = sorted(self.selection) if self.selection else None
        font = self.font()
        bold_font = QFont(font)
        bold_font.setBold(True)
        for row in range(self.rows):
            n = first + row
            if not 0 <= n < len(lines):
                continue
            y = 2 + row * self.cell_h
            chars = lines[n]
            x_col = 0
            while x_col < len(chars):
                char = chars[x_col]
                fg = _color(char.fg, default_fg)
                bg = _color(char.bg, default_bg)
                if char.bold and char.fg in ANSI_COLORS and not char.fg.startswith("bright"):
                    fg = QColor(ANSI_COLORS.get("bright" + char.fg, ANSI_COLORS[char.fg]))
                if char.reverse:
                    fg, bg = bg, fg
                if selection and selection[0] <= (n, x_col) < selection[1]:
                    bg = palette.color(QPalette.ColorRole.Highlight)
                    fg = palette.color(QPalette.ColorRole.HighlightedText)
                # A run of cells with the same look.
                end = x_col + 1
                while end < len(chars):
                    nxt = chars[end]
                    in_sel = bool(selection and selection[0] <= (n, end) < selection[1])
                    was_sel = bool(selection and selection[0] <= (n, x_col) < selection[1])
                    if (nxt.fg, nxt.bg, nxt.bold, nxt.reverse, nxt.underscore, nxt.italics, in_sel) != (
                            char.fg, char.bg, char.bold, char.reverse, char.underscore, char.italics, was_sel):
                        break
                    end += 1
                rect = QRect(2 + x_col * self.cell_w, y, (end - x_col) * self.cell_w, self.cell_h)
                if bg != default_bg:
                    painter.fillRect(rect, bg)
                text = "".join(c.data for c in chars[x_col:end])
                if text.strip():
                    f = bold_font if char.bold else font
                    if char.italics or char.underscore:
                        f = QFont(f)
                        f.setItalic(char.italics)
                        f.setUnderline(char.underscore)
                    painter.setFont(f)
                    painter.setPen(fg)
                    for i, ch in enumerate(text):
                        if ch != " ":
                            painter.drawText(QPoint(2 + (x_col + i) * self.cell_w, y + self.ascent), ch)
                x_col = end
        # The cursor.
        cursor = self.screen.cursor
        if not cursor.hidden and self.scroll == 0:
            rect = QRect(2 + cursor.x * self.cell_w, 2 + cursor.y * self.cell_h, self.cell_w, self.cell_h)
            if self.hasFocus():
                painter.fillRect(rect, QColor(default_fg.red(), default_fg.green(), default_fg.blue(), 150))
            else:
                painter.setPen(default_fg)
                painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.end()

    # -- input

    def event(self, event):
        # Tab and Shift+Tab go to the terminal, not to the focus chain.
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(event)
            return True
        if event.type() == QEvent.Type.ShortcutOverride:
            mods = event.modifiers()
            shift_ctrl = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
            # Plain Ctrl+letter goes to the program (Ctrl+C, Ctrl+D, Ctrl+R...);
            # Ctrl+Shift combinations stay with the window.
            if mods & Qt.KeyboardModifier.ControlModifier and not (mods & shift_ctrl == shift_ctrl) \
                    and Qt.Key.Key_A <= event.key() <= Qt.Key.Key_Z:
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event):
        mods = event.modifiers()
        ctrl_shift = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        if mods & ctrl_shift == ctrl_shift and event.key() == Qt.Key.Key_C:
            self.copy()
            return
        if mods & ctrl_shift == ctrl_shift and event.key() == Qt.Key.Key_V:
            self.paste(QGuiApplication.clipboard().text())
            return
        if mods & Qt.KeyboardModifier.ShiftModifier and event.key() in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self.scroll_by(self.rows - 1 if event.key() == Qt.Key.Key_PageUp else -(self.rows - 1))
            return
        data = key_bytes(event.key(), mods, event.text(), APP_CURSOR in self.screen.mode)
        if data:
            self.selection = None
            self.send(data)
            return
        super().keyPressEvent(event)

    def inputMethodEvent(self, event):
        if event.commitString():
            self.send(event.commitString().encode("utf-8"))
        event.accept()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def scroll_by(self, lines):
        self.scroll = max(0, min(len(self.screen.history.top), self.scroll + lines))
        self.update()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() // 40
        if steps:
            self.scroll_by(steps)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            cell = self._cell_at(event.position().toPoint())
            self.selection = (cell, cell)
            self._selecting = True
            self.update()
        elif event.button() == Qt.MouseButton.MiddleButton:
            self.paste(QGuiApplication.clipboard().text(QGuiApplication.clipboard().Mode.Selection)
                       or QGuiApplication.clipboard().text())
        self.setFocus()

    def mouseMoveEvent(self, event):
        if self._selecting and self.selection:
            self.selection = (self.selection[0], self._cell_at(event.position().toPoint()))
            self.update()

    def mouseReleaseEvent(self, event):
        self._selecting = False
        if self.selection and self.selection[0] == self.selection[1]:
            self.selection = None
            self.update()
        elif self.selection:
            clipboard = QGuiApplication.clipboard()
            if clipboard.supportsSelection():
                clipboard.setText(self.selected_text(), clipboard.Mode.Selection)

    def mouseDoubleClickEvent(self, event):
        line, col = self._cell_at(event.position().toPoint())
        lines = self.lines()
        if not 0 <= line < len(lines):
            return
        row = "".join(c.data for c in lines[line])
        start = end = min(col, len(row) - 1)
        word = lambda ch: ch.isalnum() or ch in "_-./~:@"  # noqa: E731
        while start > 0 and word(row[start - 1]):
            start -= 1
        while end < len(row) and word(row[end]):
            end += 1
        self.selection = ((line, start), (line, end))
        self.update()

    def copy(self):
        text = self.selected_text()
        if text:
            QGuiApplication.clipboard().setText(text)
        return text

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(80 * self.cell_w + 4, 24 * self.cell_h + 4)
