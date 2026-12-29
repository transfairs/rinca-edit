"""Inline AI suggestions ("ghost text"): after a pause in typing at the end
of a line, the model's continuation shows in gray after the caret, as an
end-of-line annotation (and annotation lines below for more lines). The
buffer isn't touched until Tab takes it; Ctrl+Right takes the next word;
Escape, typing or moving away drops it."""
import re

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor

from qtedit.ai import prompts, settings
from qtedit.ai.providers import Request
from qtedit.ai.worker import AiJob

EOL_ANNOTATION_STANDARD = 1
ANNOTATION_STANDARD = 1
STYLE_DEFAULT = 32
# The rest of a line after the caret that still allows a suggestion.
_CLOSING_REST = re.compile(r"^[\s)\]}>\"'`;,:]*$")


class Ghost:
    def __init__(self, editor, pos, text):
        self.editor = editor
        self.pos = pos
        self.text = text
        self.generation = editor.edit_generation


class InlineSuggester(QObject):
    def __init__(self, window, parent=None):
        super().__init__(parent or window)
        self.window = window
        self.ghost = None
        self.job = None
        self._editor = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.request)
        self.requests = 0  # for the tests

    def prefs(self):
        from qtedit.prefs import get_global_prefs
        return get_global_prefs()

    def active(self):
        prefs = self.prefs()
        return settings.enabled(prefs) and bool(prefs.get(settings.PREF_INLINE))

    # -- triggers

    def typed(self, editor):
        """A character went in: drop the suggestion, ask again after the pause."""
        self.dismiss()
        if not self.active():
            return
        self._editor = editor
        self._install(editor)
        self._timer.start(int(self.prefs().get(settings.PREF_INLINE_DELAY) or 700))

    def _install(self, editor):
        if not getattr(editor, "_ai_inline_filter", False):
            editor._ai_inline_filter = True
            editor.installEventFilter(self)
            editor.updateUi.connect(lambda _u, ed=editor: self._caret_moved(ed))

    def _caret_moved(self, editor):
        ghost = self.ghost
        if ghost is not None and ghost.editor is editor and (
                editor.currentPos() != ghost.pos or editor.edit_generation != ghost.generation):
            self.dismiss()

    def can_suggest(self, editor):
        if editor is None or editor.autoCActive() or editor.callTipActive():
            return False
        if editor.selectionStart() != editor.selectionEnd() or editor.selections() > 1:
            return False
        pos = editor.currentPos()
        line = editor.lineFromPosition(pos)
        rest = editor.textRange(pos, editor.lineEndPosition(line))
        before = editor.textRange(editor.positionFromLine(line), pos)
        return bool(_CLOSING_REST.match(rest)) and bool(before.strip())

    def request(self):
        editor = self._editor
        try:
            if editor is None or not editor.isVisible() or not self.can_suggest(editor):
                return
        except RuntimeError:
            return
        if self.job is not None:
            self.job.cancel()
        pos = editor.currentPos()
        generation = editor.edit_generation
        text = editor.current_text()
        chars = len(editor.textRange(0, pos)) if pos else 0
        prefix, suffix = text[:chars], text[chars:]
        prefs = self.prefs()
        request = Request(messages=[{"role": "user", "content": prompts.inline_message(
            editor.filepath, editor.language_name(), prefix, suffix)}],
            system=prompts.INLINE_SYSTEM, model=settings.model(prefs, "inline"), max_tokens=256,
            effort="low", fast=True, temperature=0.2)
        try:
            provider = settings.make_provider(prefs)
        except Exception:  # noqa: BLE001 (an unknown provider name)
            return
        job = self.job = AiJob(provider, request, self)
        self.requests += 1

        def done(_result):
            if self.job is job:
                self.job = None
            try:
                if editor.edit_generation != generation or editor.currentPos() != pos:
                    return
            except RuntimeError:
                return
            suggestion = prompts.clean_inline(job.answer, prefix, suffix)
            if suggestion:
                self.show(editor, pos, suggestion)

        job.finished.connect(done)
        job.failed.connect(lambda message: self._failed(job, message))
        job.start()

    def _failed(self, job, message):
        if self.job is job:
            self.job = None
        self.window.status_bar.showMessage(f"AI suggestion: {message}", 5000)

    # -- the ghost

    def _style(self, editor):
        base = getattr(editor, "_ai_ghost_style", None)
        if base is None:
            base = editor._ai_ghost_style = editor.allocateExtendedStyles(1)
        editor.styleSetFont(base, editor.styleFont(STYLE_DEFAULT))
        editor.styleSetSize(base, editor.styleSize(STYLE_DEFAULT))
        editor.styleSetBack(base, editor.styleBack(STYLE_DEFAULT))
        fore = editor.styleFore(STYLE_DEFAULT)
        gray = QColor(fore)
        back = QColor(editor.styleBack(STYLE_DEFAULT))
        gray.setRgb((fore.red() + back.red()) // 2, (fore.green() + back.green()) // 2,
                    (fore.blue() + back.blue()) // 2)
        editor.styleSetFore(base, gray)
        editor.styleSetItalic(base, True)
        return base

    def show(self, editor, pos, text):
        self.dismiss()
        base = self._style(editor)
        line = editor.lineFromPosition(pos)
        first, _, rest = text.partition("\n")
        editor.eOLAnnotationSetStyleOffset(base)
        editor.annotationSetStyleOffset(base)
        editor.eOLAnnotationSetText(line, first or " ")
        editor.eOLAnnotationSetStyle(line, 0)
        editor.eOLAnnotationSetVisible(EOL_ANNOTATION_STANDARD)
        if rest:
            editor.annotationSetText(line, rest)
            editor.annotationSetStyle(line, 0)
            editor.annotationSetVisible(ANNOTATION_STANDARD)
        self.ghost = Ghost(editor, pos, text)
        self._install(editor)

    def dismiss(self):
        self._timer.stop()
        ghost, self.ghost = self.ghost, None
        if ghost is None:
            return
        try:
            line = ghost.editor.lineFromPosition(min(ghost.pos, ghost.editor.length()))
            ghost.editor.eOLAnnotationSetText(line, "")
            ghost.editor.annotationSetText(line, "")
        except RuntimeError:
            pass

    def accept(self, word=False):
        ghost = self.ghost
        if ghost is None:
            return False
        editor = ghost.editor
        text = ghost.text
        if word:
            # The next word with the punctuation before it, or the punctuation.
            m = re.match(r"\s*[^\w\s]*\w+|\s*[^\w\s]+|\s+", text)
            text = m.group(0) if m else text
        self.dismiss()
        editor.insertText(ghost.pos, text)
        editor.gotoPos(ghost.pos + len(text.encode("utf-8")))
        if word and len(text) < len(ghost.text):
            remaining = ghost.text[len(text):]
            self.show(editor, editor.currentPos(), remaining)
        return True

    def eventFilter(self, obj, event):
        if self.ghost is not None and obj is self.ghost.editor and event.type() == QEvent.Type.KeyPress:
            key, mods = event.key(), event.modifiers()
            if key == Qt.Key.Key_Tab and mods == Qt.KeyboardModifier.NoModifier:
                return self.accept()
            if key == Qt.Key.Key_Right and mods == Qt.KeyboardModifier.ControlModifier:
                return self.accept(word=True)
            if key == Qt.Key.Key_Escape:
                self.dismiss()
                return True
        if self.ghost is not None and obj is self.ghost.editor and event.type() == QEvent.Type.ShortcutOverride:
            if event.key() == Qt.Key.Key_Tab and event.modifiers() == Qt.KeyboardModifier.NoModifier:
                event.accept()
                return True
            if event.key() == Qt.Key.Key_Escape:
                event.accept()
                return True
        return super().eventFilter(obj, event)

    def shutdown(self):
        self._timer.stop()
        if self.job is not None:
            self.job.cancel()
            self.job = None
