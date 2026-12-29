"""The language servers of one main window and the documents they see.

attach(editor) finds the server for the editor's file (servers.py),
starts it if it isn't running for that project root yet, and opens the
document there; edits are sent (the whole text, a moment after typing
stops, and always before a request), saves and closes too. Diagnostics
become lint results of the editors showing the document.

The feature calls take the editor and a callback; a callback is
dropped if its editor is gone by the time the answer comes.
"""
import logging
import os

import shiboken6
from PySide6.QtCore import QObject, QTimer, Signal
from pyside6_scintilla import Scintilla

from qtedit.lsp import protocol, servers
from qtedit.lsp.client import LspClient

log = logging.getLogger(__name__)

SYNC_DELAY = 150  # msec after the last edit
MAX_LOG = 5000


def _alive(obj):
    try:
        return obj is not None and shiboken6.isValid(obj)
    except (RuntimeError, TypeError):
        return False


class Document:
    def __init__(self, uri, path, language_id, client):
        self.uri = uri
        self.path = path
        self.language_id = language_id
        self.client = client
        self.version = 0
        self.editors = []
        self.opened = False
        self.dirty = False
        self.diagnostics = []

    def editor(self):
        for editor in self.editors:
            if _alive(editor):
                return editor
        return None


class LspManager(QObject):
    status = Signal(str)  # progress and messages for the status bar
    servers_changed = Signal()

    def __init__(self, prefs, project_dir=None, parent=None):
        """prefs: () -> the global prefs; project_dir: () -> the current
        project's folder or None."""
        super().__init__(parent)
        self._prefs = prefs
        self._project_dir = project_dir or (lambda: None)
        self.clients = {}  # (spec id, root) -> LspClient
        self.docs = {}  # uri -> Document
        self.missing = {}  # spec id -> spec (a server would serve, but isn't installed)
        self.log = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SYNC_DELAY)
        self._timer.timeout.connect(self.flush_all)
        # Set by the window: (path) -> the open editors of the file.
        self.editors_for_path = None
        # Set by the window: (path) -> an editor with the file open (opened if needed).
        self.open_path = None

    # -- prefs

    def prefs(self):
        return self._prefs()

    def enabled(self):
        return self.prefs().get(servers.PREF_ENABLED) is not False

    # -- servers

    def _log(self, spec, line):
        self.log.append(f"[{spec.name}] {line}")
        if len(self.log) > MAX_LOG:
            del self.log[:len(self.log) - MAX_LOG]

    def client_for(self, spec, argv, root):
        key = (spec.id, root)
        client = self.clients.get(key)
        if client is not None and (client.failed is not None or not client.is_running()) and client.initialized:
            self._drop_client(key)
            client = None
        if client is not None:
            return client
        client = LspClient(spec, argv, root, servers.settings_for(spec, self.prefs()), self)
        client.apply_edit = self.apply_workspace_edit
        client.diagnostics.connect(self._on_diagnostics)
        client.log_line.connect(lambda line, s=spec: self._log(s, line))
        client.progress.connect(lambda text, s=spec: self.status.emit(f"{s.name}: {text}" if text else ""))
        client.message.connect(lambda kind, text, s=spec: self._on_message(s, kind, text))
        client.ready.connect(lambda c=client: self._on_ready(c))
        client.exited.connect(lambda k=key, c=client: self._on_exited(k, c))
        self.clients[key] = client
        self._log(spec, f"starting {' '.join(argv)} in {root}")
        client.start()
        self.servers_changed.emit()
        return client

    def _on_message(self, spec, kind, text):
        self._log(spec, text)
        if kind <= 2:  # Error, Warning
            self.status.emit(f"{spec.name}: {text}")

    def _on_ready(self, client):
        self._log(client.spec, "initialized")
        for doc in self.docs.values():
            if doc.client is client and not doc.opened:
                self._open(doc)
        self.servers_changed.emit()

    def _on_exited(self, key, client):
        if self.clients.get(key) is client:
            del self.clients[key]
            for uri, doc in list(self.docs.items()):
                if doc.client is client:
                    self._set_diagnostics(doc, [])
                    del self.docs[uri]
                    for editor in doc.editors:
                        if _alive(editor):
                            editor.lsp_uri = None
            if client.failed:
                self.status.emit(f"{client.spec.name}: {client.failed}")
            self.servers_changed.emit()

    def _drop_client(self, key):
        client = self.clients.pop(key, None)
        if client is not None:
            client.stop()
            client.deleteLater()

    def shutdown(self):
        self._timer.stop()
        for key in list(self.clients):
            client = self.clients.pop(key)
            try:
                client.exited.disconnect()
            except (RuntimeError, TypeError):
                pass
            client.stop(wait=500)
        self.docs.clear()

    def restart(self):
        """Every server stopped; the open editors attach again."""
        editors = [e for doc in self.docs.values() for e in doc.editors if _alive(e)]
        self.shutdown()
        self.missing.clear()
        for editor in editors:
            editor.lsp_uri = None
            self.attach(editor)

    # -- documents

    def handles(self, editor):
        uri = getattr(editor, "lsp_uri", None)
        doc = self.docs.get(uri) if uri else None
        return doc is not None and doc.client.failed is None

    def doc_of(self, editor):
        uri = getattr(editor, "lsp_uri", None)
        return self.docs.get(uri) if uri else None

    def client_of(self, editor):
        doc = self.doc_of(editor)
        return doc.client if doc is not None else None

    def attach(self, editor):
        """Open the editor's file with its language server (if any)."""
        if getattr(editor, "lsp_uri", None) or not self.enabled():
            return False
        path = getattr(editor, "filepath", None)
        if not path or "://" in path or not os.path.isabs(path):
            return False
        language = editor.language_name() or ""
        spec, argv = servers.server_for(language, path, self.prefs(), self._project_dir())
        if spec is None:
            return False
        if argv is None:
            self.missing[spec.id] = spec
            return False
        root = servers.find_root(path, spec.root_markers, self._project_dir())
        uri = protocol.uri_from_path(path)
        doc = self.docs.get(uri)
        if doc is None or doc.client.failed is not None:
            client = self.client_for(spec, argv, root)
            doc = self.docs[uri] = Document(uri, path, spec.language_id(language, path), client)
        if editor not in doc.editors:
            doc.editors.append(editor)
        editor.lsp_uri = uri
        if not getattr(editor, "_lsp_connected", False):
            editor._lsp_connected = True
            editor.modified.connect(lambda mod, *_a, ed=editor: self._on_modified(ed, mod))
        if doc.client.initialized and not doc.opened:
            self._open(doc)
        return True

    def detach(self, editor):
        uri = getattr(editor, "lsp_uri", None)
        if not uri:
            return
        editor.lsp_uri = None
        doc = self.docs.get(uri)
        if doc is None:
            return
        doc.editors = [e for e in doc.editors if e is not editor and _alive(e)]
        if not doc.editors:
            if doc.opened and doc.client.is_running():
                doc.client.notify("textDocument/didClose", {"textDocument": {"uri": uri}})
            del self.docs[uri]
        if _alive(editor) and getattr(editor, "lint", None) is not None:
            editor.lint.set_external("lsp", None)

    def reattach(self, editor):
        """After a language change or Save As."""
        self.detach(editor)
        self.attach(editor)

    def saved(self, editor):
        uri = getattr(editor, "lsp_uri", None)
        path = getattr(editor, "filepath", None)
        if uri and path and protocol.uri_from_path(path) != uri:
            self.reattach(editor)
            return
        if not uri:
            self.attach(editor)
            return
        doc = self.docs.get(uri)
        if doc is None or not doc.opened:
            return
        self.flush(doc)
        params = {"textDocument": {"uri": uri}}
        if doc.client.wants_save_text():
            params["text"] = editor.current_text()
        doc.client.notify("textDocument/didSave", params)

    def _open(self, doc):
        editor = doc.editor()
        if editor is None:
            return
        doc.opened = True
        doc.dirty = False
        doc.version += 1
        doc.client.notify("textDocument/didOpen", {"textDocument": {
            "uri": doc.uri, "languageId": doc.language_id, "version": doc.version,
            "text": editor.current_text()}})

    def _on_modified(self, editor, mod_type):
        if not mod_type & (Scintilla.ModificationFlags.InsertText | Scintilla.ModificationFlags.DeleteText):
            return
        doc = self.doc_of(editor)
        if doc is None or not doc.opened:
            return
        doc.dirty = True
        self._timer.start()

    def flush(self, doc):
        """Send the document's text if it changed."""
        if doc is None or not doc.dirty or not doc.opened:
            return
        editor = doc.editor()
        if editor is None:
            return
        doc.dirty = False
        doc.version += 1
        doc.client.notify("textDocument/didChange", {
            "textDocument": {"uri": doc.uri, "version": doc.version},
            "contentChanges": [{"text": editor.current_text()}]})

    def flush_all(self):
        for doc in list(self.docs.values()):
            self.flush(doc)

    # -- diagnostics

    def _on_diagnostics(self, uri, diagnostics, _version):
        doc = self.docs.get(uri)
        if doc is None:
            return
        self._set_diagnostics(doc, diagnostics)

    def _set_diagnostics(self, doc, diagnostics):
        doc.diagnostics = diagnostics
        for editor in doc.editors:
            if not _alive(editor) or getattr(editor, "lint", None) is None:
                continue
            editor.lint.set_external("lsp", diagnostics_to_results(editor, diagnostics, doc.client.encoding))

    # -- requests

    def _request(self, editor, method, params, callback, errback=None, capability=None):
        doc = self.doc_of(editor)
        if doc is None or (capability and not doc.client.provides(capability)):
            if errback is not None:
                errback({"message": "not supported by the language server"})
            return None
        self.flush(doc)

        def answer(result):
            if _alive(editor):
                callback(result)

        def failed(error):
            if errback is not None and _alive(editor):
                errback(error)

        return doc.client.request(method, params, answer, failed)

    def position_params(self, editor, pos):
        doc = self.doc_of(editor)
        return {"textDocument": {"uri": doc.uri},
                "position": protocol.lsp_position(editor, pos, doc.client.encoding)}

    def completion(self, editor, pos, callback, trigger_char=None, errback=None):
        """callback(items, incomplete)."""
        if not self.handles(editor):
            return None
        params = self.position_params(editor, pos)
        params["context"] = ({"triggerKind": 2, "triggerCharacter": trigger_char} if trigger_char
                             else {"triggerKind": 1})

        def answer(result):
            if isinstance(result, dict):
                callback(result.get("items") or [], bool(result.get("isIncomplete")))
            else:
                callback(result or [], False)
        return self._request(editor, "textDocument/completion", params, answer, errback, "completionProvider")

    def resolve_completion(self, editor, item, callback):
        client = self.client_of(editor)
        provider = (client.capabilities.get("completionProvider") or {}) if client else {}
        if not provider.get("resolveProvider"):
            callback(item)
            return
        self._request(editor, "completionItem/resolve", item, lambda r: callback(r or item),
                      lambda _e: callback(item))

    def signature_help(self, editor, pos, callback, trigger_char=None):
        if not self.handles(editor):
            return None
        params = self.position_params(editor, pos)
        params["context"] = {"triggerKind": 2 if trigger_char else 1, "isRetrigger": False,
                             **({"triggerCharacter": trigger_char} if trigger_char else {})}
        return self._request(editor, "textDocument/signatureHelp", params, callback, None, "signatureHelpProvider")

    def hover(self, editor, pos, callback):
        if not self.handles(editor):
            return None
        return self._request(editor, "textDocument/hover", self.position_params(editor, pos),
                             lambda r: callback((r or {}).get("contents") if isinstance(r, dict) else None),
                             None, "hoverProvider")

    LOCATION_METHODS = {
        "definition": "definitionProvider", "declaration": "declarationProvider",
        "typeDefinition": "typeDefinitionProvider", "implementation": "implementationProvider",
    }

    def locations(self, editor, pos, kind, callback, errback=None):
        """callback([Location dicts {path, uri, line, column, end_line,
        end_column, text}]) for definition, declaration, typeDefinition,
        implementation or references."""
        if not self.handles(editor):
            return None
        params = self.position_params(editor, pos)
        if kind == "references":
            params["context"] = {"includeDeclaration": True}
            capability = "referencesProvider"
        else:
            capability = self.LOCATION_METHODS[kind]
        encoding = self.client_of(editor).encoding
        return self._request(editor, f"textDocument/{kind}", params,
                             lambda r: callback(self.resolve_locations(protocol.locations(r), encoding)),
                             errback, capability)

    def resolve_locations(self, locs, encoding):
        found = []
        for uri, rng in locs:
            path = protocol.path_from_uri(uri)
            if not path or not rng:
                continue
            lines = self._file_lines(path)
            start, end = rng["start"], rng["end"]
            line_text = lines[start["line"]] if start["line"] < len(lines) else ""
            column = protocol.char_index(line_text, start.get("character", 0), encoding)
            if end["line"] == start["line"]:
                end_column = protocol.char_index(line_text, end.get("character", 0), encoding)
            else:
                end_column = len(line_text)
            found.append({"uri": uri, "path": path, "line": start["line"] + 1, "column": column,
                          "end_column": max(column, end_column), "text": line_text})
        return found

    def _file_lines(self, path):
        editors = self.editors_for_path(path) if self.editors_for_path else []
        for editor in editors or ():
            if _alive(editor):
                return editor.current_text().splitlines()
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read().splitlines()
        except OSError:
            return []

    def prepare_rename(self, editor, pos, callback):
        """callback(placeholder or None, error message or None)."""
        client = self.client_of(editor)
        provider = client.capabilities.get("renameProvider") if client else None
        if not provider:
            callback(None, "Rename is not supported by the language server.")
            return
        if not (isinstance(provider, dict) and provider.get("prepareProvider")):
            callback(_word_at(editor, pos), None)
            return

        def answer(result):
            if not result:
                callback(None, "This symbol can't be renamed.")
            elif isinstance(result, dict) and "placeholder" in result:
                callback(result["placeholder"], None)
            elif isinstance(result, dict) and ("start" in result or "range" in result):
                rng = result.get("range", result)
                start, end = protocol.editor_range(editor, rng, client.encoding)
                callback(editor.textRange(start, end), None)
            else:
                callback(_word_at(editor, pos), None)
        self._request(editor, "textDocument/prepareRename", self.position_params(editor, pos), answer,
                      lambda e: callback(None, e.get("message")))

    def rename(self, editor, pos, new_name, callback):
        """callback(WorkspaceEdit or None, error message)."""
        params = self.position_params(editor, pos)
        params["newName"] = new_name
        self._request(editor, "textDocument/rename", params, lambda r: callback(r, None),
                      lambda e: callback(None, e.get("message")), "renameProvider")

    def formatting(self, editor, callback, start=None, end=None):
        """callback(TextEdit[] or None, error message)."""
        doc = self.doc_of(editor)
        if doc is None:
            callback(None, "No language server for this file.")
            return
        options = {"tabSize": int(editor.tabWidth() or 4), "insertSpaces": not editor.useTabs(),
                   "trimTrailingWhitespace": True, "insertFinalNewline": True}
        if start is not None and end is not None and start != end:
            params = {"textDocument": {"uri": doc.uri}, "options": options,
                      "range": protocol.lsp_range(editor, start, end, doc.client.encoding)}
            method, capability = "textDocument/rangeFormatting", "documentRangeFormattingProvider"
            if not doc.client.provides(capability):
                callback(None, "Formatting a selection is not supported by the language server.")
                return
        else:
            params = {"textDocument": {"uri": doc.uri}, "options": options}
            method, capability = "textDocument/formatting", "documentFormattingProvider"
            if not doc.client.provides(capability):
                callback(None, "Formatting is not supported by the language server.")
                return
        self._request(editor, method, params, lambda r: callback(r or [], None),
                      lambda e: callback(None, e.get("message")))

    def code_actions(self, editor, start, end, callback):
        """callback([CodeAction or Command])."""
        doc = self.doc_of(editor)
        if doc is None or not doc.client.provides("codeActionProvider"):
            callback([])
            return
        line_start, line_end = editor.lineFromPosition(start), editor.lineFromPosition(end)
        context = [d for d in doc.diagnostics
                   if d.get("range", {}).get("start", {}).get("line", -1) <= line_end
                   and d.get("range", {}).get("end", {}).get("line", -1) >= line_start]
        params = {"textDocument": {"uri": doc.uri},
                  "range": protocol.lsp_range(editor, start, end, doc.client.encoding),
                  "context": {"diagnostics": context, "triggerKind": 1}}
        self._request(editor, "textDocument/codeAction", params, lambda r: callback(r or []),
                      lambda _e: callback([]))

    def run_code_action(self, editor, action, done=None):
        """Apply a CodeAction (resolved first when it has no edit) or run a
        Command."""
        client = self.client_of(editor)
        if client is None:
            return
        if "command" in action and isinstance(action["command"], str):
            self.execute_command(client, action)
            return
        provider = client.capabilities.get("codeActionProvider")
        if "edit" not in action and isinstance(provider, dict) and provider.get("resolveProvider"):
            self._request(editor, "codeAction/resolve", action,
                          lambda resolved: self.run_code_action(editor, dict(resolved or action, _resolved=True),
                                                                done))
            return
        if action.get("edit"):
            self.apply_workspace_edit(action["edit"])
        if isinstance(action.get("command"), dict):
            self.execute_command(client, action["command"])
        if done is not None:
            done()

    def execute_command(self, client, command):
        params = {"command": command.get("command")}
        if command.get("arguments") is not None:
            params["arguments"] = command["arguments"]
        client.request("workspace/executeCommand", params)

    def document_symbols(self, editor, callback):
        """callback([(name, kind name, line, column, depth, detail)])."""
        doc = self.doc_of(editor)
        if doc is None or not doc.client.provides("documentSymbolProvider"):
            callback([])
            return
        encoding = doc.client.encoding

        def answer(result):
            flat = []

            def walk(symbols, depth):
                for sym in symbols or ():
                    rng = sym.get("selectionRange") or sym.get("range") or (sym.get("location") or {}).get("range")
                    if not rng:
                        continue
                    pos = protocol.editor_position(editor, rng["start"], encoding)
                    flat.append((sym.get("name", ""), protocol.SYMBOL_KINDS.get(sym.get("kind"), ""),
                                 editor.lineFromPosition(pos) + 1, pos, depth, sym.get("detail") or ""))
                    walk(sym.get("children"), depth + 1)
            walk(result, 0)
            callback(flat)
        self._request(editor, "textDocument/documentSymbol", {"textDocument": {"uri": doc.uri}}, answer,
                      lambda _e: callback([]))

    def workspace_symbols(self, query, callback):
        """callback([(name, kind name, path, line, container)]) from every
        running server that has them."""
        clients = [c for c in self.clients.values() if c.initialized and c.provides("workspaceSymbolProvider")]
        if not clients:
            callback([])
            return
        pending = {"n": len(clients), "found": []}

        def collect(result):
            for sym in result or ():
                loc = sym.get("location") or {}
                path = protocol.path_from_uri(loc.get("uri", ""))
                line = (loc.get("range") or {}).get("start", {}).get("line", 0) + 1
                if path:
                    pending["found"].append((sym.get("name", ""), protocol.SYMBOL_KINDS.get(sym.get("kind"), ""),
                                             path, line, sym.get("containerName") or ""))
            pending["n"] -= 1
            if pending["n"] == 0:
                callback(pending["found"])
        for client in clients:
            client.request("workspace/symbol", {"query": query}, collect, lambda _e: collect([]))

    def inlay_hints(self, editor, callback):
        doc = self.doc_of(editor)
        if doc is None or not doc.client.provides("inlayHintProvider"):
            callback([])
            return
        last = max(0, editor.lineCount() - 1)
        params = {"textDocument": {"uri": doc.uri}, "range": {
            "start": {"line": 0, "character": 0}, "end": {"line": last + 1, "character": 0}}}
        self._request(editor, "textDocument/inlayHint", params, lambda r: callback(r or []),
                      lambda _e: callback([]))

    # -- edits

    def apply_text_edits(self, editor, edits, encoding=None):
        """TextEdits on an editor, in one undo step."""
        if not edits:
            return
        if encoding is None:
            client = self.client_of(editor)
            encoding = client.encoding if client else protocol.UTF16
        spans = sorted(((*protocol.editor_range(editor, e["range"], encoding), e.get("newText", ""))
                        for e in edits), key=lambda s: (s[0], s[1]), reverse=True)
        caret = editor.currentPos()
        editor.beginUndoAction()
        try:
            for start, end, text in spans:
                editor.setTargetRange(start, end)
                editor.replaceTarget(text)
                size = len(text.encode("utf-8"))
                if end <= caret:
                    caret += size - (end - start)
                elif start < caret:
                    caret = start + size
        finally:
            editor.endUndoAction()
        editor.gotoPos(min(caret, editor.length()))

    def apply_workspace_edit(self, edit):
        """A WorkspaceEdit: open files change in their editor (one undo
        step), others on disk. Returns whether all of it applied."""
        ok = True
        changes = []
        for uri, edits in (edit.get("changes") or {}).items():
            changes.append(("edit", uri, edits))
        for change in edit.get("documentChanges") or ():
            kind = change.get("kind")
            if kind == "create":
                changes.append(("create", change["uri"], change.get("options") or {}))
            elif kind == "rename":
                changes.append(("rename", (change["oldUri"], change["newUri"]), change.get("options") or {}))
            elif kind == "delete":
                changes.append(("delete", change["uri"], change.get("options") or {}))
            else:
                changes.append(("edit", change["textDocument"]["uri"], change.get("edits") or []))
        for kind, target, data in changes:
            try:
                if kind == "edit":
                    ok = self._edit_uri(target, data) and ok
                elif kind == "create":
                    path = protocol.path_from_uri(target)
                    if path and (not os.path.exists(path) or data.get("overwrite")):
                        os.makedirs(os.path.dirname(path), exist_ok=True)
                        with open(path, "w", encoding="utf-8"):
                            pass
                elif kind == "rename":
                    old, new = (protocol.path_from_uri(u) for u in target)
                    if old and new and (not os.path.exists(new) or data.get("overwrite")):
                        os.makedirs(os.path.dirname(new), exist_ok=True)
                        os.replace(old, new)
                elif kind == "delete":
                    path = protocol.path_from_uri(target)
                    if path and os.path.isdir(path) and data.get("recursive"):
                        import shutil
                        shutil.rmtree(path)
                    elif path and os.path.exists(path):
                        os.remove(path)
            except OSError as exc:
                log.warning("workspace edit %s %s: %s", kind, target, exc)
                ok = False
        return ok

    def _edit_uri(self, uri, edits):
        path = protocol.path_from_uri(uri)
        if not path:
            return False
        doc = self.docs.get(uri)
        encoding = doc.client.encoding if doc else self._encoding_for(path)
        editors = [e for e in (self.editors_for_path(path) if self.editors_for_path else []) if _alive(e)]
        if editors:
            self.apply_text_edits(editors[0], edits, encoding)
            return True
        try:
            with open(path, "rb") as f:
                raw = f.read()
            try:
                enc, text = "utf-8", raw.decode("utf-8")
            except UnicodeDecodeError:
                enc, text = "latin-1", raw.decode("latin-1")
            text = protocol.apply_text_edits(text, edits, encoding)
            with open(path, "wb") as f:
                f.write(text.encode(enc, errors="replace"))
            return True
        except (OSError, LookupError) as exc:
            log.warning("edit %s: %s", path, exc)
            return False

    def _encoding_for(self, path):
        for client in self.clients.values():
            if client.root and os.path.abspath(path).startswith(client.root + os.sep):
                return client.encoding
        return protocol.UTF16


def _word_at(editor, pos):
    start = editor.wordStartPosition(pos, True)
    end = editor.wordEndPosition(pos, True)
    return editor.textRange(start, end) if end > start else ""


def diagnostics_to_results(editor, diagnostics, encoding):
    """publishDiagnostics as lint results (character columns, 1-based)."""
    from qtedit import lint
    results = lint.LintResults()
    line_count = editor.lineCount()
    for d in diagnostics:
        rng = d.get("range") or {}
        start = rng.get("start") or {}
        end = rng.get("end") or start
        line_start = min(int(start.get("line", 0)), max(0, line_count - 1))
        line_end = min(int(end.get("line", line_start)), max(0, line_count - 1))
        text_start = protocol._line_text(editor, line_start)
        text_end = protocol._line_text(editor, line_end) if line_end != line_start else text_start
        col_start = protocol.char_index(text_start, int(start.get("character", 0)), encoding) + 1
        col_end = protocol.char_index(text_end, int(end.get("character", 0)), encoding) + 1
        if line_end == line_start and col_end <= col_start:
            # An empty range: the word (or character) there.
            col_end = col_start + max(1, len(_word_from(text_start, col_start - 1)))
        severity = {1: lint.SEV_ERROR, 2: lint.SEV_WARNING}.get(int(d.get("severity") or 1), lint.SEV_INFO)
        if severity == lint.SEV_INFO:
            severity = lint.SEV_WARNING if d.get("severity") == 3 else None
        if severity is None:
            continue  # hints aren't shown
        source = d.get("source")
        code = d.get("code")
        message = d.get("message", "")
        if source:
            message = f"{source}: {message}" + (f" [{code}]" if code not in (None, "") else "")
        results.add(lint.LintResult(message, severity, line_start + 1, col_start, line_end + 1, col_end))
    return results


def _word_from(text, index):
    end = index
    while end < len(text) and (text[end].isalnum() or text[end] == "_"):
        end += 1
    return text[index:end]
