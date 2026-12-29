"""The AI features in the window: the AI Chat pane, Explain and Rewrite
Selection, Fix Problem, inline suggestions, commit message suggestions,
the Code > AI menu and its commands."""
import difflib

from PySide6.QtCore import QObject
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QInputDialog, QLabel, QLineEdit, QPlainTextEdit,
                               QVBoxLayout, QWidget)

from qtedit.ai import chat, prompts, settings
from qtedit.ai.inline import InlineSuggester
from qtedit.ai.providers import Request
from qtedit.ai.worker import AiJob

MENU_ID = "code_ai_menu"
MENU_ANCHOR = "code_codeintel_menuseparator"
CONTEXT_MENU_ID = "editorContext_ai_menu"
NOT_ENABLED = "AI is off. Turn it on and choose a provider in Preferences > AI."

COMMANDS = (
    # command, label, default keys, in the editor context menu
    ("cmd_aiChat", "AI Chat", ["Ctrl+K Ctrl+A"], False),
    ("cmd_aiAskSelection", "Ask About Selection...", [], True),
    ("cmd_aiExplainSelection", "Explain Selection", [], True),
    ("cmd_aiRewriteSelection", "Rewrite Selection...", ["Ctrl+K Ctrl+W"], True),
    ("cmd_aiFixProblem", "Fix Problem at Cursor", [], True),
    ("cmd_aiSuggestInline", "Suggest Code Here", ["Alt+\\"], False),
    ("cmd_aiToggleInline", "Inline Suggestions While Typing", [], False),
)
DESCRIPTIONS = {
    "cmd_aiChat": "AI: Show the AI Chat",
    "cmd_aiAskSelection": "AI: Ask About the Selection",
    "cmd_aiExplainSelection": "AI: Explain the Selection",
    "cmd_aiRewriteSelection": "AI: Rewrite the Selection",
    "cmd_aiFixProblem": "AI: Fix the Problem at the Cursor",
    "cmd_aiSuggestInline": "AI: Suggest Code at the Cursor",
    "cmd_aiToggleInline": "AI: Toggle Inline Suggestions",
}

_registered = False


def ensure_registered():
    global _registered
    if _registered:
        return
    _registered = True
    from qtedit import keybindings
    for command, _label, keys, _ctx in COMMANDS:
        keybindings.register_description(command, DESCRIPTIONS[command])
        if keys:
            keybindings.set_addon_keys(command, keys)
    from qtedit.ai import prefs_ui
    prefs_ui.register_panel()
    from qtedit.scc_ui import commit
    commit.SUGGEST_MESSAGE = suggest_commit_message


def menu_node(menu_id=MENU_ID, context=False):
    children = []
    for command, label, _keys, ctx in COMMANDS:
        if context and not ctx:
            continue
        if command == "cmd_aiSuggestInline" and not context:
            children.append({"type": "separator", "id": f"{menu_id}_sep_inline"})
        item = {"type": "menuitem", "id": f"{menu_id}_{command}", "label": label, "command": command,
                "children": []}
        if command == "cmd_aiToggleInline":
            item["checkable"] = "checkbox"
        children.append(item)
    return {"type": "menu", "id": menu_id, "label": "AI", "children": children}


def context_menu_node():
    return menu_node(CONTEXT_MENU_ID, context=True)


def insert_menu(nodes):
    """Code > AI, before the code intelligence separator."""
    def walk(children):
        result = []
        for child in children:
            if child.get("id") == MENU_ANCHOR:
                result.append(menu_node())
            if child.get("children"):
                child = dict(child, children=walk(child["children"]))
            result.append(child)
        return result
    return walk(nodes)


def _prefs():
    from qtedit.prefs import get_global_prefs
    return get_global_prefs()


class AiController(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.widget = chat.ChatWidget()
        self.widget.include_file.setChecked(bool(_prefs().get(settings.PREF_SEND_FILE, True)))
        self.widget.include_file.toggled.connect(lambda on: _prefs().set(settings.PREF_SEND_FILE, on))
        self.widget.send_requested.connect(self.ask)
        self.widget.stop_requested.connect(self.stop)
        self.widget.insert_requested.connect(self.insert_code)
        self.inline = InlineSuggester(window, self)
        self.job = None
        self._update_hint()

    def _update_hint(self):
        if not settings.enabled(_prefs()):
            self.widget.show_hint(NOT_ENABLED)
        else:
            self.widget.show_hint()

    def prefs_changed(self, name):
        if name in (settings.PREF_ENABLED, settings.PREF_PROVIDER):
            self._update_hint()
        if name in (settings.PREF_ENABLED, settings.PREF_INLINE) and not self.inline.active():
            self.inline.dismiss()

    def _editor(self):
        editor = self.window._editor()
        return editor if editor is not None and hasattr(editor, "current_text") else None

    def _check_enabled(self):
        if settings.enabled(_prefs()):
            return True
        self.window.status_bar.showMessage(NOT_ENABLED, 6000)
        self.show_chat()
        return False

    def show_chat(self):
        self.window.toggle_tab(chat.WIDGET_ID, False)
        self.widget.input.setFocus()

    # -- chat

    def context(self, editor, selection_only=False):
        if editor is None:
            return None
        selection = editor.getSelText() if editor.selectionStart() != editor.selectionEnd() else ""
        if selection_only and selection:
            return prompts.file_block(editor.filepath, editor.language_name(), selection)
        return prompts.file_block(editor.filepath, editor.language_name(), editor.current_text(),
                                  selection or None)

    def ask(self, question, include_file=True, editor=None):
        if not self._check_enabled():
            return False
        editor = editor or self._editor()
        context = self.context(editor) if include_file and editor is not None else None
        content = prompts.chat_message(question, context)
        history = self.widget.history()
        self.widget.add_user(content)
        prefs = _prefs()
        request = Request(messages=history + [{"role": "user", "content": content}],
                          system=prompts.CHAT_SYSTEM, model=settings.model(prefs, "chat"),
                          max_tokens=32000, effort=prefs.get(settings.PREF_EFFORT) or "medium")
        self._start(request)
        return True

    def _start(self, request):
        if self.job is not None:
            self.job.cancel()
        try:
            provider = settings.make_provider(_prefs())
        except Exception as exc:  # noqa: BLE001
            self.widget.fail(str(exc))
            return
        job = self.job = AiJob(provider, request, self)
        self.widget.start_answer()
        job.text.connect(self.widget.add_text)
        job.finished.connect(lambda result: self._done(job, result))
        job.failed.connect(lambda message: self._failed(job, message))
        job.start()

    def _done(self, job, result):
        if self.job is job:
            self.job = None
        stop_reason = getattr(result, "stop_reason", "")
        note = getattr(result, "note", "") or ("Stopped." if stop_reason == "cancelled" else "")
        if getattr(result, "stop_reason", "") == "max_tokens":
            note = "The answer was cut off at its length limit."
        self.widget.finish_answer(note)

    def _failed(self, job, message):
        if self.job is job:
            self.job = None
        self.widget.fail(message)

    def stop(self):
        if self.job is not None:
            self.job.cancel()

    def insert_code(self, code):
        editor = self._editor()
        if editor is None:
            return
        editor.replaceSel(code)
        QWidget.setFocus(editor)

    # -- selection commands

    def ask_selection(self):
        editor = self._editor()
        if editor is None or not self._check_enabled():
            return
        question, ok = QInputDialog.getText(self.window, "Ask About Selection", "Question:")
        if ok and question.strip():
            self.show_chat()
            self.ask(question.strip(), True, editor)

    def explain_selection(self):
        editor = self._editor()
        if editor is None or not self._check_enabled():
            return
        code = editor.getSelText() if editor.selectionStart() != editor.selectionEnd() else ""
        if not code:
            line = editor.lineFromPosition(editor.currentPos())
            code = editor.getLine(line) if hasattr(editor, "getLine") else ""
        self.show_chat()
        context = self.context(editor) if self.widget.include_file.isChecked() else None
        content = prompts.explain_message(editor.language_name(), code, context)
        history = self.widget.history()
        self.widget.add_user(content)
        prefs = _prefs()
        self._start(Request(messages=history + [{"role": "user", "content": content}], system=prompts.CHAT_SYSTEM,
                            model=settings.model(prefs, "chat"), max_tokens=32000,
                            effort=prefs.get(settings.PREF_EFFORT) or "medium"))

    def rewrite_selection(self, instruction=None, accept=None):
        """accept(old, new) -> bool decides (a diff dialog by default)."""
        editor = self._editor()
        if editor is None or not self._check_enabled():
            return
        if editor.selectionStart() == editor.selectionEnd():
            line = editor.lineFromPosition(editor.currentPos())
            editor.setSel(editor.positionFromLine(line), editor.lineEndPosition(line))
        if instruction is None:
            instruction, ok = QInputDialog.getText(self.window, "Rewrite Selection",
                                                   "How should the code change?", QLineEdit.EchoMode.Normal,
                                                   "")
            if not ok or not instruction.strip():
                return
        self._rewrite(editor, editor.selectionStart(), editor.selectionEnd(), instruction.strip(), accept)

    def fix_problem(self, accept=None):
        editor = self._editor()
        if editor is None or not self._check_enabled():
            return
        lint = getattr(editor, "lint", None)
        line = editor.lineFromPosition(editor.currentPos())
        problems = [r.description for r in (lint.results.in_line_range(line + 1, line + 1)
                                            if lint is not None and lint.results is not None else [])]
        if not problems:
            self.window.status_bar.showMessage("No problem is reported on this line.", 4000)
            return
        first = max(0, line - 3)
        last = min(editor.lineCount() - 1, line + 3)
        start, end = editor.positionFromLine(first), editor.lineEndPosition(last)
        self._rewrite(editor, start, end, prompts.fix_instruction(problems), accept)

    def _rewrite(self, editor, start, end, instruction, accept):
        code = editor.textRange(start, end)
        prefs = _prefs()
        context = self.context(editor) if prefs.get(settings.PREF_SEND_FILE, True) else None
        request = Request(messages=[{"role": "user", "content": prompts.rewrite_message(
            instruction, code, editor.language_name(), context)}], system=prompts.REWRITE_SYSTEM,
            model=settings.model(prefs, "chat"), max_tokens=32000,
            effort=prefs.get(settings.PREF_EFFORT) or "medium", temperature=0.2)
        try:
            provider = settings.make_provider(prefs)
        except Exception as exc:  # noqa: BLE001
            self.window.status_bar.showMessage(str(exc), 6000)
            return
        generation = editor.edit_generation
        job = AiJob(provider, request, self)
        self.window.status_bar.showMessage("AI is rewriting the code…")

        def done(result):
            self.window.status_bar.clearMessage()
            try:
                if editor.edit_generation != generation:
                    self.window.status_bar.showMessage("The code changed meanwhile; the rewrite was dropped.", 5000)
                    return
            except RuntimeError:
                return
            new = prompts.strip_fences(job.answer)
            # The code block drops (or adds) the selection's last line end.
            if code.endswith("\n") and new.strip() and not new.endswith("\n"):
                new += "\r\n" if code.endswith("\r\n") else "\n"
            elif not code.endswith("\n"):
                new = new.rstrip("\r\n")
            if getattr(result, "note", ""):
                self.window.status_bar.showMessage(result.note, 6000)
            if not new.strip() or new == code:
                self.window.status_bar.showMessage("No changes suggested.", 4000)
                return
            decide = accept or (lambda old, new_text: RewriteDialog(old, new_text, self.window).exec()
                                == QDialog.DialogCode.Accepted)
            if decide(code, new):
                editor.setTargetRange(start, end)
                editor.replaceTarget(new)
                editor.setSel(start, start + len(new.encode("utf-8")))

        job.finished.connect(done)
        job.failed.connect(lambda message: self.window.status_bar.showMessage(message, 8000))
        self._rewrite_job = job
        job.start()

    # -- inline

    def char_added(self, editor):
        self.inline.typed(editor)

    def suggest_here(self):
        editor = self._editor()
        if editor is None or not self._check_enabled():
            return
        self.inline._editor = editor
        self.inline._install(editor)
        self.inline.request()

    def toggle_inline(self):
        prefs = _prefs()
        prefs.set(settings.PREF_INLINE, not prefs.get(settings.PREF_INLINE))
        if prefs.get(settings.PREF_INLINE) and not settings.enabled(prefs):
            self.window.status_bar.showMessage(NOT_ENABLED, 6000)

    def shutdown(self):
        self.stop()
        self.inline.shutdown()

    def commands(self):
        from qtedit.menus import Command
        has_editor = lambda: self._editor() is not None  # noqa: E731
        return {
            "cmd_aiChat": Command(self.show_chat),
            "cmd_aiAskSelection": Command(self.ask_selection, enabled=has_editor),
            "cmd_aiExplainSelection": Command(self.explain_selection, enabled=has_editor),
            "cmd_aiRewriteSelection": Command(lambda: self.rewrite_selection(), enabled=has_editor),
            "cmd_aiFixProblem": Command(lambda: self.fix_problem(), enabled=has_editor),
            "cmd_aiSuggestInline": Command(self.suggest_here, enabled=has_editor),
            "cmd_aiToggleInline": Command(self.toggle_inline,
                                          checked=lambda: bool(_prefs().get(settings.PREF_INLINE))),
        }


class RewriteDialog(QDialog):
    """The suggested rewrite as a diff, to apply or not."""

    def __init__(self, old, new, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Rewrite Selection")
        self.resize(760, 520)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Apply this change?"))
        view = QPlainTextEdit()
        view.setObjectName("ai-rewrite-diff")
        view.setReadOnly(True)
        view.setPlainText("".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                                       "before", "after")) or new)
        layout.addWidget(view, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


# -- commit messages (scc_ui/commit.py) -------------------------------------------

def suggest_commit_message(view, diff, done):
    """Streams a message for the diff into the commit view's summary;
    done(error or None) at the end. Returns the job, or None when AI is off."""
    prefs = _prefs()
    if not settings.enabled(prefs):
        done(NOT_ENABLED)
        return None
    try:
        provider = settings.make_provider(prefs)
    except Exception as exc:  # noqa: BLE001
        done(str(exc))
        return None
    request = Request(messages=[{"role": "user", "content": prompts.commit_message(diff)}],
                      system=prompts.COMMIT_SYSTEM, model=settings.model(prefs, "chat"), max_tokens=2000,
                      effort="low", temperature=0.2)
    job = AiJob(provider, request, view if isinstance(view, QObject) else None)
    view.summary.clear()
    job.text.connect(lambda piece: view.summary.insertPlainText(piece))
    job.finished.connect(lambda _r: done(None))
    job.failed.connect(done)
    job.start()
    return job
