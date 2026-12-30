"""One language server process: JSON-RPC over its stdin and stdout.

The client sends `initialize` when started and queues everything else
until the server answered it. Requests take a callback (result) and an
optional error callback (the error dict); notifications from the server
come out as signals. The few requests a server sends the client
(workspace/configuration, workspace/applyEdit, progress tokens,
capability registration) are answered here or by the manager.
"""
import itertools
import logging
import os

import shiboken6
from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from rinca.lsp import protocol

log = logging.getLogger(__name__)

CLIENT_NAME = "Rinca Edit"


def client_capabilities():
    markup = {"contentFormat": ["markdown", "plaintext"]}
    return {
        "general": {"positionEncodings": [protocol.UTF8, protocol.UTF16]},
        "workspace": {
            "applyEdit": True,
            "workspaceEdit": {"documentChanges": True, "resourceOperations": ["create", "rename", "delete"]},
            "configuration": True,
            "workspaceFolders": True,
            "didChangeConfiguration": {"dynamicRegistration": True},
            "symbol": {"dynamicRegistration": False},
            "executeCommand": {"dynamicRegistration": False},
        },
        "textDocument": {
            "synchronization": {"didSave": True, "willSave": False, "dynamicRegistration": False},
            "completion": {
                "completionItem": {"snippetSupport": True, "documentationFormat": ["markdown", "plaintext"],
                                   "deprecatedSupport": True, "insertReplaceSupport": False,
                                   "labelDetailsSupport": True,
                                   "resolveSupport": {"properties": ["documentation", "detail",
                                                                     "additionalTextEdits"]}},
                "contextSupport": True,
            },
            "hover": markup,
            "signatureHelp": {"signatureInformation": {
                "documentationFormat": ["markdown", "plaintext"],
                "parameterInformation": {"labelOffsetSupport": True}, "activeParameterSupport": True}},
            "definition": {"linkSupport": True},
            "declaration": {"linkSupport": True},
            "typeDefinition": {"linkSupport": True},
            "implementation": {"linkSupport": True},
            "references": {},
            "documentHighlight": {},
            "documentSymbol": {"hierarchicalDocumentSymbolSupport": True},
            "codeAction": {"codeActionLiteralSupport": {"codeActionKind": {"valueSet": [
                "", "quickfix", "refactor", "refactor.extract", "refactor.inline", "refactor.rewrite",
                "source", "source.organizeImports", "source.fixAll"]}},
                "isPreferredSupport": True, "resolveSupport": {"properties": ["edit"]}},
            "formatting": {},
            "rangeFormatting": {},
            "rename": {"prepareSupport": True},
            "publishDiagnostics": {"relatedInformation": False, "versionSupport": True},
            "inlayHint": {},
        },
        "window": {"workDoneProgress": True, "showMessage": {}},
    }


class LspClient(QObject):
    diagnostics = Signal(str, list, object)  # uri, diagnostics, version
    message = Signal(int, str)  # window/showMessage: type, text
    log_line = Signal(str)  # stderr and window/logMessage
    progress = Signal(str)  # a work-done progress title or message; "" when done
    ready = Signal()  # initialize answered
    exited = Signal()

    def __init__(self, spec, argv, root, settings=None, parent=None):
        super().__init__(parent)
        self.spec = spec
        self.argv = list(argv)
        self.root = root
        self.settings = settings or {}
        self.capabilities = {}
        self.encoding = protocol.UTF16
        self.initialized = False
        self.failed = None  # why the server didn't start or died
        # (uri, edit) -> bool, for workspace/applyEdit; set by the manager.
        self.apply_edit = None
        self._ids = itertools.count(1)
        self._callbacks = {}
        self._queue = []
        self._reader = protocol.FrameReader()
        self._progress = {}
        self._shutting_down = False
        self._proc = QProcess(self)
        self._proc.setProgram(self.argv[0])
        self._proc.setArguments(self.argv[1:])
        if root and os.path.isdir(root):
            self._proc.setWorkingDirectory(root)
        # The user environment with the project's toolchain (environ.py).
        from rinca import environ
        env = environ.process_environment()
        for name, value in (getattr(spec, "env", None) or {}).items():
            env.insert(name, value)
        self._proc.setProcessEnvironment(env)
        self._proc.readyReadStandardOutput.connect(self._on_stdout)
        self._proc.readyReadStandardError.connect(self._on_stderr)
        self._proc.errorOccurred.connect(self._on_error)
        self._proc.finished.connect(self._on_finished)

    # -- life cycle

    def start(self):
        self._proc.start()
        root_uri = protocol.uri_from_path(self.root) if self.root else None
        params = {
            "processId": os.getpid(),
            "clientInfo": {"name": CLIENT_NAME},
            "rootUri": root_uri,
            "rootPath": self.root,
            "capabilities": client_capabilities(),
            "workspaceFolders": [{"uri": root_uri, "name": os.path.basename(self.root) or self.root}]
            if root_uri else None,
        }
        init_options = getattr(self.spec, "initialization_options", None)
        if init_options:
            params["initializationOptions"] = init_options
        self._send({"jsonrpc": "2.0", "id": next(self._ids), "method": "initialize", "params": params},
                   self._on_initialized, self._on_init_error, force=True)

    def _on_initialized(self, result):
        result = result or {}
        self.capabilities = result.get("capabilities") or {}
        self.encoding = self.capabilities.get("positionEncoding") or protocol.UTF16
        self.initialized = True
        self.notify("initialized", {})
        if self.settings:
            self.notify("workspace/didChangeConfiguration", {"settings": self.settings})
        queue, self._queue = self._queue, []
        for message, callback, errback in queue:
            self._send(message, callback, errback, force=True)
        self.ready.emit()

    def _on_init_error(self, error):
        self.failed = error.get("message") or "initialize failed"
        self.log_line.emit(f"initialize failed: {self.failed}")
        self.stop()

    def is_running(self):
        return self._proc.state() != QProcess.ProcessState.NotRunning and self.failed is None

    def stop(self, wait=1000):
        """shutdown, then exit; killed if it doesn't go."""
        if self._shutting_down:
            return
        self._shutting_down = True
        try:
            self._proc.errorOccurred.disconnect(self._on_error)
        except (RuntimeError, TypeError):
            pass
        if self._proc.state() == QProcess.ProcessState.Running and self.initialized:
            self._send({"jsonrpc": "2.0", "id": next(self._ids), "method": "shutdown"}, None, None, force=True)
            self._send({"jsonrpc": "2.0", "method": "exit"}, None, None, force=True)
            self._proc.closeWriteChannel()
            self._proc.waitForFinished(wait)
        if self._proc.state() != QProcess.ProcessState.NotRunning:
            self._proc.kill()
            self._proc.waitForFinished(500)

    # -- sending

    def request(self, method, params, callback=None, errback=None):
        """Returns the request id (for cancel)."""
        rid = next(self._ids)
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, callback, errback)
        return rid

    def notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params}, None, None,
                   force=method in ("initialized", "exit"))

    def cancel(self, rid):
        if self._callbacks.pop(rid, None) is not None:
            self.notify("$/cancelRequest", {"id": rid})

    def _send(self, message, callback, errback, force=False):
        if self._shutting_down and not force:
            return
        if not force and not self.initialized:
            self._queue.append((message, callback, errback))
            return
        if "id" in message and "method" in message:
            self._callbacks[message["id"]] = (callback, errback)
        if self._proc.state() == QProcess.ProcessState.NotRunning and self.failed is None:
            # Not started (yet): starting writes once it runs.
            pass
        self._proc.write(protocol.encode(message))

    def _reply(self, rid, result=None, error=None):
        message = {"jsonrpc": "2.0", "id": rid}
        if error is not None:
            message["error"] = error
        else:
            message["result"] = result
        self._proc.write(protocol.encode(message))

    # -- receiving

    def _on_stdout(self):
        for message in self._reader.feed(bytes(self._proc.readAllStandardOutput())):
            try:
                self._dispatch(message)
            except Exception:  # a bad message must not stop the others
                log.exception("language server message %r", message)

    def _on_stderr(self):
        text = bytes(self._proc.readAllStandardError()).decode("utf-8", "replace")
        for line in text.splitlines():
            self.log_line.emit(line)

    def _dispatch(self, message):
        if "method" in message:
            if "id" in message:
                self._server_request(message)
            else:
                self._server_notification(message["method"], message.get("params"))
            return
        callback, errback = self._callbacks.pop(message.get("id"), (None, None))
        if "error" in message:
            if errback is not None:
                errback(message["error"])
            else:
                self.log_line.emit(f"error: {message['error'].get('message')}")
        elif callback is not None:
            callback(message.get("result"))

    def _server_notification(self, method, params):
        params = params or {}
        if method == "textDocument/publishDiagnostics":
            self.diagnostics.emit(params.get("uri", ""), params.get("diagnostics") or [], params.get("version"))
        elif method == "window/showMessage":
            self.message.emit(int(params.get("type", 3)), params.get("message", ""))
        elif method == "window/logMessage":
            self.log_line.emit(params.get("message", ""))
        elif method == "$/progress":
            value = params.get("value") or {}
            token = str(params.get("token"))
            if value.get("kind") == "begin":
                self._progress[token] = value.get("title", "")
                self.progress.emit(" ".join(filter(None, (value.get("title"), value.get("message")))))
            elif value.get("kind") == "report":
                title = self._progress.get(token, "")
                self.progress.emit(" ".join(filter(None, (title, value.get("message")))))
            elif value.get("kind") == "end":
                self._progress.pop(token, None)
                self.progress.emit("")

    def _server_request(self, message):
        method, rid, params = message["method"], message["id"], message.get("params") or {}
        if method == "workspace/configuration":
            self._reply(rid, [self.section(item.get("section")) for item in params.get("items", [])])
        elif method in ("window/workDoneProgress/create", "client/registerCapability",
                        "client/unregisterCapability"):
            self._reply(rid, None)
        elif method == "workspace/workspaceFolders":
            self._reply(rid, [{"uri": protocol.uri_from_path(self.root), "name": os.path.basename(self.root)}]
                        if self.root else None)
        elif method == "workspace/applyEdit":
            applied = bool(self.apply_edit and self.apply_edit(params.get("edit") or {}))
            self._reply(rid, {"applied": applied})
        elif method == "window/showMessageRequest":
            self.message.emit(int(params.get("type", 3)), params.get("message", ""))
            self._reply(rid, None)
        elif method == "window/showDocument":
            self._reply(rid, {"success": False})
        elif method in ("workspace/inlayHint/refresh", "workspace/semanticTokens/refresh",
                        "workspace/codeLens/refresh", "workspace/diagnostic/refresh"):
            self._reply(rid, None)
        else:
            self._reply(rid, error={"code": -32601, "message": f"unhandled method {method}"})

    def section(self, name):
        """The settings below a dotted section name (all for None)."""
        value = self.settings
        for part in (name or "").split(".") if name else ():
            if not isinstance(value, dict) or part not in value:
                return None
            value = value[part]
        return value

    def _on_error(self, error):
        if not shiboken6.isValid(self):
            return
        if error == QProcess.ProcessError.FailedToStart:
            self.failed = f"{self.argv[0]} could not be started"
            self.log_line.emit(self.failed)
            self._fail_pending()
            QTimer.singleShot(0, self.exited.emit)

    def _on_finished(self, code, _status):
        if not shiboken6.isValid(self):
            return
        if not self._shutting_down and self.failed is None:
            self.failed = f"exited with code {code}"
            self.log_line.emit(f"{self.spec.name}: {self.failed}")
        self._fail_pending()
        self.exited.emit()

    def _fail_pending(self):
        callbacks, self._callbacks = self._callbacks, {}
        for _callback, errback in callbacks.values():
            if errback is not None:
                try:
                    errback({"code": -32099, "message": self.failed or "server stopped"})
                except RuntimeError:
                    pass
        self._queue = []

    # -- capabilities

    def provides(self, name):
        value = self.capabilities.get(name)
        return bool(value) or value == {}

    def trigger_characters(self):
        return set((self.capabilities.get("completionProvider") or {}).get("triggerCharacters") or [])

    def signature_characters(self):
        provider = self.capabilities.get("signatureHelpProvider") or {}
        return (set(provider.get("triggerCharacters") or []),
                set(provider.get("retriggerCharacters") or []))

    def sync_kind(self):
        sync = self.capabilities.get("textDocumentSync")
        if isinstance(sync, dict):
            return int(sync.get("change", 0) or 0)
        return int(sync or 0)

    def wants_save_text(self):
        sync = self.capabilities.get("textDocumentSync")
        if isinstance(sync, dict) and isinstance(sync.get("save"), dict):
            return bool(sync["save"].get("includeText"))
        return False
