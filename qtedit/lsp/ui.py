"""The language servers in the editor: completion lists, signature
calltips, hover tooltips, Go to Definition, references in Find Results,
Rename Symbol, Quick Fix, formatting and symbol pickers, the Code >
Language Server menu, and a note when a server would help but isn't
installed.
"""
import os
import re

import shiboken6
from PySide6.QtCore import QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QCursor, QFont
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QInputDialog, QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QToolTip, QVBoxLayout)
from pyside6_scintilla import Scintilla

from qtedit import calltips, tabstops
from qtedit.lsp import protocol, servers
from qtedit.lsp.manager import LspManager

MENU_ID = "code_lsp_menu"
MENU_ANCHOR = "code_codeintel_menuseparator"
CONTEXT_ANCHOR = "editor-context-sep-extensions"
NOTIFY_CATEGORY = "lsp"

COMMANDS = (
    # command, label, default keys, in the editor context menu
    ("cmd_lspFindReferences", "Find References", ["Shift+F12"], True),
    ("cmd_lspRename", "Rename Symbol...", ["Ctrl+K Ctrl+R"], True),
    ("cmd_lspQuickFix", "Quick Fix...", ["Ctrl+."], True),
    ("cmd_lspFormat", "Format with Language Server", ["Ctrl+K Ctrl+F"], False),
    ("cmd_lspGoToTypeDefinition", "Go to Type Definition", [], False),
    ("cmd_lspGoToImplementation", "Go to Implementation", [], False),
    ("cmd_lspGoToDeclaration", "Go to Declaration", [], False),
    ("cmd_lspDocumentSymbols", "Go to Symbol in File...", ["Ctrl+K Ctrl+O"], False),
    ("cmd_lspWorkspaceSymbols", "Go to Symbol in Workspace...", ["Ctrl+K Ctrl+T"], False),
    ("cmd_lspRestart", "Restart Language Servers", [], False),
    ("cmd_lspShowLog", "Show Language Server Log", [], False),
)
DESCRIPTIONS = {
    "cmd_lspFindReferences": "Code: Find References (Language Server)",
    "cmd_lspRename": "Code: Rename Symbol (Language Server)",
    "cmd_lspQuickFix": "Code: Quick Fix / Code Actions (Language Server)",
    "cmd_lspFormat": "Code: Format with Language Server",
    "cmd_lspGoToTypeDefinition": "Code: Go to Type Definition",
    "cmd_lspGoToImplementation": "Code: Go to Implementation",
    "cmd_lspGoToDeclaration": "Code: Go to Declaration",
    "cmd_lspDocumentSymbols": "Code: Go to Symbol in File",
    "cmd_lspWorkspaceSymbols": "Code: Go to Symbol in Workspace",
    "cmd_lspRestart": "Code: Restart Language Servers",
    "cmd_lspShowLog": "Code: Show Language Server Log",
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
    from qtedit.lsp import prefs_ui
    prefs_ui.register_panel()


def menu_node(menu_id=MENU_ID, context=False):
    items = [c for c in COMMANDS if c[3]] if context else list(COMMANDS)
    children = []
    for command, label, _keys, _ctx in items:
        if command == "cmd_lspDocumentSymbols" and not context:
            children.append({"type": "separator", "id": f"{menu_id}_sep_symbols"})
        if command == "cmd_lspRestart":
            children.append({"type": "separator", "id": f"{menu_id}_sep_server"})
        children.append({"type": "menuitem", "id": f"{menu_id}_{command}", "label": label, "command": command,
                         "children": []})
    return {"type": "menu", "id": menu_id, "label": "Language Server", "children": children}


def context_menu_node():
    return menu_node("editorContext_lsp_menu", context=True)


def insert_menu(nodes):
    """Code > Language Server, before the code intelligence separator."""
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


def _alive(obj):
    try:
        return obj is not None and shiboken6.isValid(obj)
    except (RuntimeError, TypeError):
        return False


class LspController(QObject):
    """One window's language server UI."""

    def __init__(self, window):
        super().__init__(window)
        from qtedit.prefs import get_global_prefs
        self.window = window
        self.manager = LspManager(get_global_prefs, window.current_project_dir, self)
        self.manager.editors_for_path = self._editors_for_path
        self.manager.status.connect(self._status)
        self._notified_missing = set()
        self._hover_rid = None

    # -- window plumbing

    def _editors_for_path(self, path):
        from qtedit.main_window import same_path
        found = []
        for i in range(self.window.tabs.count()):
            widget = self.window.tabs.widget(i)
            if getattr(widget, "filepath", None) and same_path(widget.filepath, path) and hasattr(
                    widget, "current_text"):
                found.append(widget)
        return found

    def _status(self, text):
        if text:
            self.window.status_bar.showMessage(text, 5000)

    def _message(self, text, timeout=5000):
        self.window.status_bar.showMessage(text, timeout)

    def shutdown(self):
        self.manager.shutdown()

    def attach(self, editor):
        if not hasattr(editor, "current_text"):
            return
        attached = self.manager.attach(editor)
        if not attached and getattr(editor, "filepath", None):
            self._note_missing(editor)

    def _note_missing(self, editor):
        prefs = self.manager.prefs()
        if not self.manager.enabled() or prefs.get("lsp_hint_missing") is False:
            return
        spec, argv = servers.server_for(editor.language_name() or "", editor.filepath, prefs,
                                        self.window.current_project_dir())
        if spec is None or argv is not None or spec.id in self._notified_missing:
            return
        self._notified_missing.add(spec.id)
        text = (f"No language server for {editor.language_name() or os.path.basename(editor.filepath)} "
                f"is installed. {spec.name} adds completion, diagnostics and refactoring"
                + (f": {spec.install_hint}" if spec.install_hint else "."))
        notifier = getattr(self.window, "notifier", None)
        if notifier is not None:
            notifier.send(text, NOTIFY_CATEGORY, id=f"lsp-missing-{spec.id}")
        else:
            self._message(text)

    def detach(self, editor):
        self.manager.detach(editor)

    def handles(self, editor):
        return editor is not None and self.manager.handles(editor)

    # -- completion

    def char_added(self, editor, char):
        """A typed character: completions after a trigger character or a
        few identifier characters, signature help after "(" and ","."""
        if not self.handles(editor):
            return False
        client = self.manager.client_of(editor)
        prefs = editor.prefs
        pos = editor.currentPos()
        sig_triggers, sig_retriggers = client.signature_characters()
        if prefs.get("codeintel_calltip_triggering_enabled", True) is not False:
            if char in sig_triggers or (char in sig_retriggers and editor.callTipActive()):
                self.signature_help(editor, char)
            elif char == ")" and editor.callTipActive():
                editor.callTipCancel()
        if prefs.get("codeintel_completion_triggering_enabled", True) is False:
            return True
        state = getattr(editor, "_lsp_completion", None)
        if editor.autoCActive():
            if state and state.get("incomplete") and re.match(r"\w", char):
                self.complete(editor, explicit=False)
            return True
        if char in client.trigger_characters():
            self.complete(editor, trigger_char=char)
        elif re.match(r"\w", char):
            start = editor.wordStartPosition(pos, True)
            min_chars = int(self.manager.prefs().get("lsp_completion_min_chars") or 2)
            typed = editor.textRange(start, pos)
            if len(typed) == min_chars and not typed[0].isdigit():
                self.complete(editor)
        return True

    def complete(self, editor, explicit=True, trigger_char=None):
        if not self.handles(editor):
            return False
        pos = editor.currentPos()
        generation = editor.edit_generation
        if explicit:
            self._message("Suche Vervollständigungen…")

        def show(items, incomplete):
            if editor.currentPos() != pos and editor.edit_generation == generation:
                return  # the caret moved away
            if explicit and self.window.status_bar.currentMessage() == "Suche Vervollständigungen…":
                self.window.status_bar.clearMessage()
            self.show_completions(editor, items, incomplete, explicit)

        def failed(error):
            if explicit:
                self._message(error.get("message") or "Keine Vervollständigungen gefunden", 3000)
        self.manager.completion(editor, pos, show, trigger_char, failed)
        return True

    def show_completions(self, editor, items, incomplete=False, explicit=False):
        caret = editor.currentPos()
        word_start = editor.wordStartPosition(caret, True)
        if not items:
            if explicit:
                self._message("Keine Vervollständigungen gefunden", 3000)
            return
        encoding = self.manager.client_of(editor).encoding
        start = word_start
        for item in items:
            edit = item.get("textEdit")
            if edit:
                rng = edit.get("range") or edit.get("insert")
                if rng:
                    start = min(protocol.editor_position(editor, rng["start"], encoding), caret)
                break
        typed = editor.textRange(start, caret) if caret > start else ""
        ordered = sorted(items, key=lambda it: (it.get("sortText") or it.get("label", "")).lower())
        by_label = {}
        labels = []
        for item in ordered:
            label = (item.get("label") or "").replace("\n", " ").strip()
            if not label or label in by_label:
                continue
            by_label[label] = item
            labels.append(label)
        if not labels:
            return
        editor._lsp_completion = {"items": by_label, "start": start, "incomplete": incomplete}
        if not getattr(editor, "_lsp_autoc_connected", False):
            editor._lsp_autoc_connected = True
            editor.autoCompleteSelection.connect(lambda _pos, text, ed=editor: self._on_selection(ed, text))
            editor.autoCompleteCancelled.connect(lambda ed=editor: setattr(ed, "_lsp_completion", None))
        if editor.autoCActive():
            editor.autoCCancel()
            editor._lsp_completion = {"items": by_label, "start": start, "incomplete": incomplete}
        editor.autoCSetIgnoreCase(True)
        editor.autoCSetCaseInsensitiveBehaviour(1)  # respect case first
        editor.autoCSetOrder(int(Scintilla.Ordering.Custom))
        editor.autoCSetMaxHeight(int(editor.prefs.get("codeintel_autocomplete_max_rows") or 10))
        editor.autoCSetMaxWidth(0)
        editor.autoCStops("")
        editor.autoCSetFillUps("")
        editor.autoCSetAutoHide(True)
        editor.autoCSetChooseSingle(False)
        editor.autoCSetSeparator(ord("\n"))
        editor.autoCShow(len(typed.encode("utf-8")), "\n".join(labels))

    def _on_selection(self, editor, label):
        state = getattr(editor, "_lsp_completion", None)
        editor._lsp_completion = None
        if not state:
            return  # a codeintel or word completion list
        item = state["items"].get(label)
        if item is None:
            return
        editor.autoCCancel()  # we insert it ourselves
        # After Scintilla's notification returns.
        QTimer.singleShot(0, lambda: _alive(editor) and self.apply_completion(editor, item, state["start"]))

    def apply_completion(self, editor, item, start):
        client = self.manager.client_of(editor)
        encoding = client.encoding if client else protocol.UTF16
        caret = editor.currentPos()
        edit = item.get("textEdit")
        if edit:
            rng = edit.get("range") or edit.get("replace") or edit.get("insert")
            start = protocol.editor_position(editor, rng["start"], encoding)
            end = max(protocol.editor_position(editor, rng["end"], encoding), caret)
            text = edit.get("newText", "")
        else:
            end = caret
            text = item.get("insertText") or item.get("label", "")
        # The rest of the identifier after the caret goes too, when the
        # completion would repeat it.
        snippet = item.get("insertTextFormat") == 2
        editor.beginUndoAction()
        try:
            editor.setTargetRange(start, end)
            editor.replaceTarget("")
            if snippet:
                live, has_stops = protocol.snippet_to_live_text(text)
                try:
                    tree = tabstops.parse(live)
                except tabstops.LiveTextParserError:
                    tree, has_stops = None, False
                if tree is not None and has_stops:
                    tabstops.insert(editor, start, tree)
                    editor.setSel(start, start)
                    tabstops.set_table(editor, tree)
                else:
                    plain = protocol.snippet_to_plain(text)
                    editor.insertText(start, plain)
                    editor.gotoPos(start + len(plain.encode("utf-8")))
                    has_stops = False
            else:
                editor.insertText(start, text)
                editor.gotoPos(start + len(text.encode("utf-8")))
                has_stops = False
        finally:
            editor.endUndoAction()
        if snippet and has_stops:
            tabstops.move_to_next(editor)
        if item.get("additionalTextEdits"):
            self.manager.apply_text_edits(editor, item["additionalTextEdits"])
        else:
            generation = editor.edit_generation

            def resolved(full):
                if full and full.get("additionalTextEdits") and editor.edit_generation == generation:
                    self.manager.apply_text_edits(editor, full["additionalTextEdits"])
            self.manager.resolve_completion(editor, item, resolved)
        if isinstance(item.get("command"), dict) and client is not None:
            if item["command"].get("command") == "editor.action.triggerParameterHints":
                self.signature_help(editor)
            elif item["command"].get("command") == "editor.action.triggerSuggest":
                self.complete(editor, explicit=False)
            else:
                self.manager.execute_command(client, item["command"])

    # -- signature help

    def signature_help(self, editor, trigger_char=None):
        pos = editor.currentPos()

        def show(help_):
            if not help_ or not help_.get("signatures"):
                if editor.callTipActive():
                    editor.callTipCancel()
                return
            text, start, end = signature_text(help_)
            text = calltips.fit(text, editor.prefs)
            if editor.autoCActive():
                return
            editor.callTipShow(pos, text)
            if end > start:
                editor.callTipSetHlt(len(text[:start].encode("utf-8")), len(text[:end].encode("utf-8")))
        self.manager.signature_help(editor, pos, show, trigger_char)

    # -- hover

    def hover(self, editor, pos, global_pos, lint_text=""):
        if not self.handles(editor) or self.manager.prefs().get("lsp_hover") is False:
            return False
        client = self.manager.client_of(editor)
        if self._hover_rid is not None and client is not None:
            client.cancel(self._hover_rid)

        def show(contents):
            self._hover_rid = None
            if not contents and not lint_text:
                return
            if (QCursor.pos() - global_pos).manhattanLength() > 24:
                return
            html = protocol.markup_to_html(contents) if contents else ""
            if lint_text:
                from html import escape
                lint_html = "<p><b>" + escape(lint_text).replace("\n", "<br>") + "</b></p>"
                html = lint_html + ("<hr>" + html if html else "")
            QToolTip.showText(global_pos, html, editor)
        self._hover_rid = self.manager.hover(editor, pos, show)
        return True

    # -- navigation

    def go_to(self, editor, kind="definition"):
        if not self.handles(editor):
            return False
        pos = editor.currentPos()

        def found(locs):
            if self.window._editor() is not editor or editor.currentPos() != pos:
                return
            if not locs:
                self._message("No definition was found." if kind == "definition"
                              else f"No {kind_label(kind)} was found.", 5000)
                return
            defns = [{"path": loc["path"], "line": loc["line"], "column": loc["column"],
                      "name": loc["text"].strip(), "ilk": kind_label(kind)} for loc in locs]
            self.window._set_definitions_info(defns)

        def failed(error):
            self._message(error.get("message") or f"No {kind_label(kind)} was found.", 5000)
        self.manager.locations(editor, pos, kind, found, failed)
        return True

    def find_references(self, editor):
        if not self.handles(editor):
            self._message("No language server serves this file.", 4000)
            return
        from qtedit.find_in_files import FileHit

        def found(locs):
            hits = [FileHit(path=loc["path"], line_no=loc["line"], column=loc["column"], line_text=loc["text"],
                            match_start=loc["column"], match_end=loc["end_column"]) for loc in locs]
            self.window._on_find_in_files_hits(hits)
            self._message(f"{len(hits)} reference(s) found", 5000)
        self.manager.locations(editor, editor.currentPos(), "references", found,
                               lambda e: self._message(e.get("message") or "No references found.", 5000))

    # -- rename

    def rename(self, editor, ask=None):
        """ask(placeholder) -> the new name or None (a dialog)."""
        if not self.handles(editor):
            self._message("No language server serves this file.", 4000)
            return
        pos = editor.currentPos()
        ask = ask or (lambda placeholder: _ask_name(self.window, placeholder))

        def prepared(placeholder, error):
            if error:
                self._message(error, 5000)
                return
            new_name = ask(placeholder or "")
            if not new_name or new_name == placeholder:
                return
            self.manager.rename(editor, pos, new_name, renamed)

        def renamed(edit, error):
            if error or edit is None:
                self._message(error or "Nothing to rename.", 5000)
                return
            files = len(set((edit.get("changes") or {}).keys())
                        | {c.get("textDocument", {}).get("uri") for c in edit.get("documentChanges") or ()
                           if "textDocument" in c})
            ok = self.manager.apply_workspace_edit(edit)
            self._message(f"Renamed in {files} file(s)" if ok else "The rename could only be applied in part.",
                          5000)
            self._reload_changed(edit)
        self.manager.prepare_rename(editor, pos, prepared)

    def _reload_changed(self, edit):
        """Files changed on disk that are open elsewhere: none (open files
        were changed in their editors); nothing to do besides a refresh of
        the disk state the window keeps."""
        check = getattr(self.window, "check_disk_files", None)
        if callable(check):
            check()

    # -- code actions

    def quick_fix(self, editor, choose=None):
        """choose(actions) -> the action to run or None (a menu at the caret)."""
        if not self.handles(editor):
            self._message("No language server serves this file.", 4000)
            return
        start, end = editor.selectionStart(), editor.selectionEnd()

        def offered(actions):
            actions = [a for a in actions if not a.get("disabled")]
            if not actions:
                self._message("No code actions available here.", 4000)
                return
            action = (choose or (lambda acts: _choose_action(self.window, editor, acts)))(actions)
            if action is not None:
                self.manager.run_code_action(editor, action)
        self.manager.code_actions(editor, start, end, offered)

    # -- formatting

    def format(self, editor):
        if not self.handles(editor):
            self._message("No language server serves this file.", 4000)
            return
        start, end = editor.selectionStart(), editor.selectionEnd()
        if start != end:
            start = editor.positionFromLine(editor.lineFromPosition(start))
            end_line = editor.lineFromPosition(end)
            end = editor.lineEndPosition(end_line)

        def formatted(edits, error):
            if error:
                self._message(error, 5000)
                return
            self.manager.apply_text_edits(editor, edits)
            self._message("Formatted" if edits else "Already formatted", 3000)
        self.manager.formatting(editor, formatted, start if start != end else None, end if start != end else None)

    # -- symbols

    def document_symbols(self, editor):
        if not self.handles(editor):
            self._message("No language server serves this file.", 4000)
            return

        def got(symbols):
            if not symbols:
                self._message("No symbols found.", 4000)
                return
            entries = [("  " * depth + name, f"{kind} {detail}".strip(), pos)
                       for name, kind, _line, pos, depth, detail in symbols]
            picker = SymbolPicker("Go to Symbol in File", entries, parent=self.window)
            if picker.exec() == QDialog.DialogCode.Accepted and picker.selected() is not None:
                pos = picker.selected()
                editor.gotoPos(pos)
                editor.verticalCentreCaret()
                from PySide6.QtWidgets import QWidget
                QWidget.setFocus(editor)
        self.manager.document_symbols(editor, got)

    def workspace_symbols(self):
        if not self.manager.clients:
            self._message("No language server is running.", 4000)
            return
        picker = SymbolPicker("Go to Symbol in Workspace", [], parent=self.window,
                              query=lambda text, fill: self.manager.workspace_symbols(text, lambda found: fill([
                                  (name, f"{kind}  {os.path.basename(path)}:{line}"
                                   + (f"  ({container})" if container else ""), (path, line))
                                  for name, kind, path, line, container in found[:500]])))
        if picker.exec() == QDialog.DialogCode.Accepted and picker.selected() is not None:
            path, line = picker.selected()
            self.window._set_definitions_info([{"path": path, "line": line}])

    # -- servers

    def restart(self):
        self.manager.restart()
        self._message("Language servers restarted", 3000)

    def show_log(self):
        editor = self.window.new_file("Text")
        editor.setText("\n".join(self.manager.log) or "(no language server output yet)")
        editor.setSavePoint()
        editor.gotoPos(editor.length())

    def commands(self):
        from qtedit.menus import Command
        editor = self.window._editor
        served = lambda: self.handles(editor())  # noqa: E731
        return {
            "cmd_lspFindReferences": Command(lambda: self.find_references(editor()), enabled=served),
            "cmd_lspRename": Command(lambda: self.rename(editor()), enabled=served),
            "cmd_lspQuickFix": Command(lambda: self.quick_fix(editor()), enabled=served),
            "cmd_lspFormat": Command(lambda: self.format(editor()), enabled=served),
            "cmd_lspGoToTypeDefinition": Command(lambda: self.go_to(editor(), "typeDefinition"), enabled=served),
            "cmd_lspGoToImplementation": Command(lambda: self.go_to(editor(), "implementation"), enabled=served),
            "cmd_lspGoToDeclaration": Command(lambda: self.go_to(editor(), "declaration"), enabled=served),
            "cmd_lspDocumentSymbols": Command(lambda: self.document_symbols(editor()), enabled=served),
            "cmd_lspWorkspaceSymbols": Command(self.workspace_symbols, enabled=lambda: bool(self.manager.clients)),
            "cmd_lspRestart": Command(self.restart),
            "cmd_lspShowLog": Command(self.show_log),
        }


def kind_label(kind):
    return {"definition": "definition", "declaration": "declaration", "typeDefinition": "type definition",
            "implementation": "implementation", "references": "references"}.get(kind, kind)


def signature_text(help_):
    """(calltip text, highlight start, end) of a SignatureHelp."""
    signatures = help_["signatures"]
    active = help_.get("activeSignature") or 0
    sig = signatures[active if 0 <= active < len(signatures) else 0]
    label = sig.get("label", "")
    param_index = sig.get("activeParameter", help_.get("activeParameter"))
    start = end = 0
    params = sig.get("parameters") or []
    if param_index is not None and 0 <= param_index < len(params):
        plabel = params[param_index].get("label")
        if isinstance(plabel, list) and len(plabel) == 2:
            start, end = int(plabel[0]), int(plabel[1])
        elif isinstance(plabel, str) and plabel:
            found = label.find(plabel, label.find("(") + 1 if "(" in label else 0)
            if found >= 0:
                start, end = found, found + len(plabel)
    doc = sig.get("documentation")
    text = label
    if doc:
        doc_text = protocol.markup_to_text(doc)
        if doc_text:
            text += "\n" + doc_text
    if len(signatures) > 1:
        text = f"({active + 1}/{len(signatures)}) " + text
        offset = len(f"({active + 1}/{len(signatures)}) ")
        start, end = (start + offset, end + offset) if end > start else (0, 0)
    return text, start, end


def _ask_name(parent, placeholder):
    text, ok = QInputDialog.getText(parent, "Rename Symbol", "New name:", QLineEdit.EchoMode.Normal, placeholder)
    return text.strip() if ok else None


def _choose_action(window, editor, actions):
    menu = QMenu(window)
    preferred = sorted(actions, key=lambda a: (not a.get("isPreferred"), a.get("kind") != "quickfix"))
    chosen = {}
    for action in preferred:
        item = menu.addAction(action.get("title", "?").replace("&", "&&"))
        if action.get("isPreferred"):
            font = QFont(item.font())
            font.setBold(True)
            item.setFont(font)
        chosen[item] = action
    pos = editor.currentPos()
    point = QPoint(editor.pointXFromPosition(pos), editor.pointYFromPosition(pos) + editor.textHeight(0))
    picked = menu.exec(editor.mapToGlobal(point))
    menu.deleteLater()
    return chosen.get(picked)


class SymbolPicker(QDialog):
    """A filterable list of symbols; query(text, fill) asks for new
    entries as the filter changes (workspace symbols)."""

    def __init__(self, title, entries, parent=None, query=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 420)
        self._entries = entries
        self._query = query
        layout = QVBoxLayout(self)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Type to filter")
        self.filter.textChanged.connect(self._changed)
        layout.addWidget(self.filter)
        self.list = QListWidget()
        self.list.itemActivated.connect(lambda _item: self.accept())
        layout.addWidget(self.list, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.filter.installEventFilter(self)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._ask)
        self._fill(entries)
        if query is not None:
            self._ask()

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if obj is self.filter and event.type() == QEvent.Type.KeyPress and event.key() in (
                Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            self.list.keyPressEvent(event)
            return True
        return super().eventFilter(obj, event)

    def _changed(self, _text):
        if self._query is not None:
            self._timer.start()
        else:
            self._fill(self._entries)

    def _ask(self):
        self._query(self.filter.text(), self._set_entries)

    def _set_entries(self, entries):
        if not _alive(self):
            return
        self._entries = entries
        self._fill(entries)

    def _fill(self, entries):
        needle = self.filter.text().strip().lower()
        self.list.clear()
        for name, detail, data in entries:
            if needle and not fuzzy_match(needle, name.strip().lower()):
                continue
            item = QListWidgetItem(f"{name}    {detail}" if detail else name)
            item.setData(Qt.ItemDataRole.UserRole, data)
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def selected(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None


def fuzzy_match(needle, haystack):
    """Every character of needle in order in haystack."""
    it = iter(haystack)
    return all(ch in it for ch in needle)
