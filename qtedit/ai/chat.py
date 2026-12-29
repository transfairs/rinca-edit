"""The AI Chat widget (right pane): a conversation with the configured
model, with the current file or selection as context, answers streamed
as they come, and code blocks to insert at the cursor or copy."""
import html

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut, QTextDocument
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QTextBrowser,
                               QVBoxLayout, QWidget)

from qtedit.ai import prompts

WIDGET_ID = "ai_chat_widget"
LABEL = "AI Chat"


def render_markdown(text, first=0):
    """An answer as HTML, its code blocks followed by Insert and Copy links
    (numbered from `first` on, across the conversation)."""
    import re
    parts = []
    pos = 0
    index = first
    for m in re.finditer(r"```([\w+#.-]*)\n(.*?)(```|\Z)", text, re.DOTALL):
        if m.start() > pos:
            parts.append(_md(text[pos:m.start()]))
        code = m.group(2)
        parts.append('<pre style="background:palette(alternate-base); padding:4px;">'
                     + html.escape(code) + "</pre>")
        if m.group(3):
            parts.append(f'<p style="margin-top:0"><a href="ai:insert:{index}">Insert at cursor</a> &nbsp; '
                         f'<a href="ai:copy:{index}">Copy</a></p>')
        index += 1
        pos = m.end()
    if pos < len(text):
        parts.append(_md(text[pos:]))
    return "".join(parts)


def _md(text):
    doc = QTextDocument()
    doc.setMarkdown(text)
    body = doc.toHtml()
    start, end = body.find("<body"), body.rfind("</body>")
    if start >= 0 and end > start:
        body = body[body.find(">", start) + 1:end]
    return body


class ChatWidget(QWidget):
    """The pane's widget; the controller (ui.py) does the asking."""

    send_requested = Signal(str, bool)  # question, with the current file
    stop_requested = Signal()
    insert_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ai-chat")
        self.turns = []  # [(role, text)] as shown
        self.streaming = None  # the answer coming in
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.transcript = QTextBrowser()
        self.transcript.setObjectName("ai-chat-transcript")
        self.transcript.setOpenLinks(False)
        self.transcript.anchorClicked.connect(self._link)
        layout.addWidget(self.transcript, 1)
        self.status = QLabel()
        self.status.setObjectName("ai-chat-status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.input = QPlainTextEdit()
        self.input.setObjectName("ai-chat-input")
        self.input.setPlaceholderText("Ask about your code (Ctrl+Enter sends)")
        self.input.setMaximumHeight(90)
        layout.addWidget(self.input)
        row = QHBoxLayout()
        self.include_file = QCheckBox("Include current file")
        self.include_file.setObjectName("ai-chat-include-file")
        row.addWidget(self.include_file)
        row.addStretch(1)
        self.new_button = QPushButton("New Chat")
        self.new_button.setObjectName("ai-chat-new")
        self.new_button.clicked.connect(self.clear)
        row.addWidget(self.new_button)
        self.stop_button = QPushButton("Stop")
        self.stop_button.setObjectName("ai-chat-stop")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        row.addWidget(self.stop_button)
        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("ai-chat-send")
        self.send_button.clicked.connect(self.send)
        row.addWidget(self.send_button)
        layout.addLayout(row)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(keys), self.input)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self.send)
        self.show_hint()

    def show_hint(self, text=None):
        if not self.turns:
            self.transcript.setHtml("<p style='color:gray'>" + html.escape(
                text or "Ask a question about your code. The current file goes along when "
                "\"Include current file\" is checked.") + "</p>")

    def send(self):
        question = self.input.toPlainText().strip()
        if not question or self.streaming is not None:
            return
        self.input.clear()
        self.send_requested.emit(question, self.include_file.isChecked())

    def add_user(self, text):
        self.turns.append(("user", text))
        self._render()

    def start_answer(self):
        self.streaming = ""
        self.stop_button.setEnabled(True)
        self.send_button.setEnabled(False)
        self.status.setText("Thinking…")
        self._render()

    def add_text(self, piece):
        if self.streaming is None:
            return
        self.streaming += piece
        self.status.setText("Writing…")
        self._render()

    def finish_answer(self, note=""):
        if self.streaming is not None:
            self.turns.append(("assistant", self.streaming))
        self.streaming = None
        self.stop_button.setEnabled(False)
        self.send_button.setEnabled(True)
        self.status.setText(note)
        self._render()

    def fail(self, message):
        self.streaming = None
        self.stop_button.setEnabled(False)
        self.send_button.setEnabled(True)
        self.status.setText(message)
        self._render()

    def clear(self):
        if self.streaming is not None:
            self.stop_requested.emit()
        self.turns = []
        self.streaming = None
        self.status.clear()
        self.stop_button.setEnabled(False)
        self.send_button.setEnabled(True)
        self.show_hint()

    def history(self):
        """The finished turns as API messages."""
        return [{"role": role, "content": text} for role, text in self.turns]

    def last_code_blocks(self):
        for role, text in reversed(self.turns):
            if role == "assistant":
                return [code for _lang, code in prompts.code_blocks(text)]
        return []

    def _render(self):
        parts = []
        first = 0
        for role, text in self.turns:
            if role == "user":
                parts.append("<p><b>You</b></p><p>" + html.escape(_short(text)).replace("\n", "<br>") + "</p>")
            else:
                parts.append("<p><b>Assistant</b></p>" + render_markdown(text, first))
                first += len(prompts.code_blocks(text))
        if self.streaming is not None:
            parts.append("<p><b>Assistant</b></p>" + (render_markdown(self.streaming, first) or "<p>…</p>"))
        self.transcript.setHtml("".join(parts))
        bar = self.transcript.verticalScrollBar()
        bar.setValue(bar.maximum())

    def code_block(self, index):
        blocks = [code for role, text in self.turns if role == "assistant"
                  for _lang, code in prompts.code_blocks(text)]
        return blocks[index] if 0 <= index < len(blocks) else None

    def _link(self, url: QUrl):
        target = url.toString()
        if not target.startswith("ai:"):
            return
        _ai, action, index = target.split(":", 2)
        code = self.code_block(int(index))
        if code is None:
            return
        if action == "copy":
            QGuiApplication.clipboard().setText(code)
            self.status.setText("Copied.")
        elif action == "insert":
            self.insert_requested.emit(code)


def _short(text, limit=4000):
    """A question as shown: the attached file left out."""
    if "<file " in text and "</file>" in text:
        before, _, rest = text.partition("<file ")
        _, _, after = rest.partition("</file>")
        if "<selection>" in after and "</selection>" in after:
            _, _, after = after.partition("</selection>")
        text = (before + "[current file attached]" + after).strip()
    return text if len(text) <= limit else text[:limit] + "…"
