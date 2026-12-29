"""Language servers in the window (lsp/), against tests/lsp_fake_server.py:
document sync, diagnostics as lint results, completion (with snippets
and auto-import edits), signature help, hover, Go to Definition,
references, rename, formatting, quick fixes, symbols, restart."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from qtedit.lsp import servers  # noqa: E402
from qtedit.prefs import get_global_prefs  # noqa: E402

_app = QApplication.instance() or QApplication([])
FAKE_SERVER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lsp_fake_server.py")
TEXT = "def greet(name):\n    return name  \n\ngreet(1)  # TODO\n"


def wait_for(predicate, timeout=20):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        _app.processEvents()
        time.sleep(0.01)
    return True


class LspWindowTestCase(unittest.TestCase):
    def setUp(self):
        from qtedit.main_window import MainWindow
        self.tmp = tempfile.mkdtemp(prefix="qtedit-lsp-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.log = os.path.join(self.tmp, "server.log")
        os.environ["LSP_FAKE_LOG"] = self.log
        self.addCleanup(os.environ.pop, "LSP_FAKE_LOG", None)
        self.prefs = get_global_prefs()
        self.set_pref("lsp_enabled", True)
        self.set_pref(servers.PREF_SERVERS, [{
            "id": "fake", "name": "Fake", "command": [sys.executable, FAKE_SERVER],
            "extensions": {".fk": "fake"}, "root_markers": ["root.marker"],
            "settings": {"fake": {"level": 3}}}])
        open(os.path.join(self.tmp, "root.marker"), "w").close()
        self.path = os.path.join(self.tmp, "main.fk")
        self.other = os.path.join(self.tmp, "other.fk")
        with open(self.path, "w") as f:
            f.write(TEXT)
        with open(self.other, "w") as f:
            f.write("greet(2)\n")
        self.window = MainWindow(restore=False)
        self.addCleanup(self.close)
        self.window.open_file(self.path)
        self.editor = self.window._editor()
        self.lsp = self.window.lsp()
        self.assertTrue(wait_for(lambda: self.lsp.handles(self.editor) and self.doc().opened))

    def set_pref(self, name, value):
        had, old = self.prefs.has_local(name), self.prefs.get(name)
        self.prefs.set(name, value)
        if had:
            self.addCleanup(self.prefs.set, name, old)
        else:
            self.addCleanup(self.prefs.delete, name)

    def close(self):
        self.window.close_without_asking()
        self.window.deleteLater()
        _app.processEvents()

    def doc(self):
        return self.lsp.manager.doc_of(self.editor)

    def messages(self, method=None):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            found = [json.loads(line) for line in f if line.strip()]
        return [m for m in found if method is None or m.get("method") == method]

    def collect(self, call, *args):
        box = []
        call(*args, lambda *result: box.append(result))
        self.assertTrue(wait_for(lambda: box), f"no answer from {call}")
        return box[0]

    def pos_of(self, text, offset=0):
        return len(self.editor.current_text()[:self.editor.current_text().index(text) + offset].encode("utf-8"))

    # -- tests

    def test_open_initialize_and_settings(self):
        init = self.messages("initialize")[0]["params"]
        self.assertEqual(init["rootPath"], self.tmp)
        self.assertTrue(wait_for(lambda: self.messages("textDocument/didOpen")))
        self.assertEqual(self.messages("textDocument/didOpen")[0]["params"]["textDocument"]["languageId"], "fake")
        self.assertTrue(wait_for(lambda: [m for m in self.messages() if m.get("id") == "cfg-1"]))
        replies = [m for m in self.messages() if m.get("id") == "cfg-1"]
        self.assertEqual(replies[0]["result"], [{"level": 3}])

    def test_diagnostics_are_lint_results(self):
        self.set_pref("editUseLinting", True)
        self.assertTrue(wait_for(lambda: self.editor.lint.results is not None
                                 and len(self.editor.lint.results) == 1))
        result = list(self.editor.lint.results)[0]
        self.assertEqual((result.line_start, result.description), (4, "fake: found TODO"))
        self.editor.insertText(0, "ERROR ")
        self.assertTrue(wait_for(lambda: self.editor.lint.results.num_errors() == 1))
        changes = self.messages("textDocument/didChange")
        self.assertTrue(changes[-1]["params"]["contentChanges"][0]["text"].startswith("ERROR def"))

    def test_save_and_close(self):
        self.editor.insertText(0, "# x\n")
        self.window._save_editor(self.editor)
        self.assertTrue(wait_for(lambda: self.messages("textDocument/didSave")))
        # The change went out before the save.
        names = [m.get("method") for m in self.messages()]
        self.assertLess(names.index("textDocument/didChange"), names.index("textDocument/didSave"))
        self.window._close_tab(self.window.tabs.indexOf(self.editor), offer_to_save=False)
        self.assertTrue(wait_for(lambda: self.messages("textDocument/didClose")))
        self.assertEqual(self.lsp.manager.docs, {})

    def test_completion_list_and_insert(self):
        self.editor.setText(TEXT + "gr")
        self.editor.gotoPos(self.editor.length())
        self.lsp.complete(self.editor)
        self.assertTrue(wait_for(self.editor.autoCActive))
        self.assertIn("greet", self.editor._lsp_completion["items"])
        start = self.editor._lsp_completion["start"]
        self.assertEqual(start, len(TEXT))
        self.lsp.apply_completion(self.editor, {"label": "greet"}, start)
        self.assertEqual(self.editor.current_text(), TEXT + "greet")
        self.assertEqual(self.editor.currentPos(), self.editor.length())

    def test_typing_triggers_completion(self):
        self.editor.setText("")
        self.editor.gotoPos(0)
        for ch in "gr":
            self.editor.replaceSel(ch)
            self.window.codeintel_char_added(self.editor, ch)
        self.assertTrue(wait_for(self.editor.autoCActive))
        self.editor.autoCCancel()

    def test_snippet_completion_uses_tabstops(self):
        self.editor.setText("fn")
        self.editor.gotoPos(2)
        item = {"label": "fn", "insertTextFormat": 2, "insertText": "function ${1:name}(${2:args}) {$0}"}
        self.lsp.apply_completion(self.editor, item, 0)
        self.assertEqual(self.editor.current_text().rstrip("\n"), "function name(args) {}")
        self.assertEqual(self.editor.getSelText(), "name")

    def test_completion_resolve_adds_import(self):
        self.editor.setText("imp")
        self.editor.gotoPos(3)
        self.lsp.apply_completion(self.editor, {"label": "imported", "data": "needs-import"}, 0)
        self.assertTrue(wait_for(lambda: self.editor.current_text().startswith("import imported\n")))
        self.assertEqual(self.editor.current_text(), "import imported\nimported")

    def test_signature_help(self):
        self.editor.setText("add(")
        self.editor.gotoPos(4)
        self.lsp.char_added(self.editor, "(")
        self.assertTrue(wait_for(self.editor.callTipActive))
        self.editor.replaceSel("1,")
        self.lsp.char_added(self.editor, ",")
        self.assertTrue(wait_for(lambda: self.messages("textDocument/signatureHelp")[-1:]
                                 and self.messages("textDocument/signatureHelp")[-1]["params"]["context"].get(
                                     "triggerCharacter") == ","))
        self.lsp.char_added(self.editor, ")")

    def test_hover(self):
        shown = []
        with mock.patch("qtedit.lsp.ui.QToolTip.showText", lambda pos, html, w: shown.append(html)), \
                mock.patch("qtedit.lsp.ui.QCursor.pos", lambda: QPoint(10, 10)):
            self.lsp.hover(self.editor, self.pos_of("greet", 2), QPoint(10, 10), "lint says hi")
            self.assertTrue(wait_for(lambda: shown))
        self.assertIn("greet", shown[0])
        self.assertIn("lint says hi", shown[0])

    def test_go_to_definition(self):
        self.editor.gotoPos(self.pos_of("greet(1)", 1))
        self.window.go_to_definition(self.editor)
        self.assertTrue(wait_for(lambda: self.editor.lineFromPosition(self.editor.currentPos()) == 0))
        self.assertEqual(self.editor.currentPos(), self.pos_of("greet"))

    def test_definition_with_several_targets_asks(self):
        defns = []
        with mock.patch.object(self.window, "_set_definitions_info", lambda d, m=None: defns.append(d)):
            self.lsp.go_to(self.editor, "definition")
            self.assertTrue(wait_for(lambda: defns))

    def test_find_references_fill_find_results(self):
        self.window.open_file(self.other)
        self.assertTrue(wait_for(lambda: len(self.lsp.manager.docs) == 2 and all(
            d.opened for d in self.lsp.manager.docs.values())))
        self.window.tabs.setCurrentWidget(self.editor)
        self.editor.gotoPos(self.pos_of("greet", 1))
        self.lsp.find_references(self.editor)
        self.assertTrue(wait_for(lambda: len(self.window._all_find_hits) == 3))
        hits = sorted((os.path.basename(h.path), h.line_no, h.column) for h in self.window._all_find_hits)
        self.assertEqual(hits, [("main.fk", 1, 4), ("main.fk", 4, 0), ("other.fk", 1, 0)])

    def test_rename_in_open_and_closed_files(self):
        self.window.open_file(self.other)
        self.assertTrue(wait_for(lambda: len(self.lsp.manager.docs) == 2 and all(
            d.opened for d in self.lsp.manager.docs.values())))
        other_editor = self.window._editor()
        self.window.tabs.setCurrentWidget(self.editor)
        self.editor.gotoPos(self.pos_of("greet", 1))
        done = []
        self.lsp.rename(self.editor, ask=lambda placeholder: done.append(placeholder) or "hello")
        self.assertTrue(wait_for(lambda: "hello(1)" in self.editor.current_text()))
        self.assertEqual(done, ["greet"])
        self.assertIn("def hello(name)", self.editor.current_text())
        self.assertEqual(other_editor.current_text(), "hello(2)\n")
        # One undo step takes the whole rename back.
        self.editor.undo()
        self.assertEqual(self.editor.current_text(), TEXT)

    def test_workspace_edit_on_a_closed_file(self):
        uri = "file://" + self.other
        ok = self.lsp.manager.apply_workspace_edit({"changes": {uri: [{"range": {
            "start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 5}}, "newText": "hi"}]}})
        self.assertTrue(ok)
        with open(self.other) as f:
            self.assertEqual(f.read(), "hi(2)\n")

    def test_formatting(self):
        self.lsp.format(self.editor)
        self.assertTrue(wait_for(lambda: "name  \n" not in self.editor.current_text()))
        self.assertEqual(self.editor.current_text(), TEXT.replace("name  \n", "name\n").replace("(1)  #", "(1)  #"))

    def test_quick_fix(self):
        self.assertTrue(wait_for(lambda: self.doc().diagnostics))
        self.editor.gotoPos(self.pos_of("TODO"))
        offered = []

        def choose(actions):
            offered.extend(a["title"] for a in actions)
            return actions[0]
        self.lsp.quick_fix(self.editor, choose=choose)
        self.assertTrue(wait_for(lambda: "DONE" in self.editor.current_text()))
        self.assertEqual(offered, ["Replace TODO with DONE", "Do nothing"])
        sent = self.messages("textDocument/codeAction")[-1]["params"]
        self.assertEqual(sent["context"]["diagnostics"][0]["message"], "found TODO")

    def test_code_action_command_is_executed(self):
        client = self.lsp.manager.client_of(self.editor)
        self.lsp.manager.run_code_action(self.editor, {"title": "x", "command": "fake.nothing", "arguments": [1]})
        self.assertTrue(wait_for(lambda: self.messages("workspace/executeCommand")))
        self.assertEqual(self.messages("workspace/executeCommand")[0]["params"],
                         {"command": "fake.nothing", "arguments": [1]})
        self.assertIsNotNone(client)

    def test_document_and_workspace_symbols(self):
        symbols = self.collect(self.lsp.manager.document_symbols, self.editor)[0]
        self.assertEqual([(s[0], s[1], s[2]) for s in symbols], [("greet", "function", 1)])
        found = self.collect(self.lsp.manager.workspace_symbols, "gre")[0]
        self.assertEqual([(f[0], os.path.basename(f[2]), f[3]) for f in found], [("greet", "main.fk", 1)])

    def test_language_server_menu_and_commands(self):
        from PySide6.QtWidgets import QMenu
        menu = self.window.menuBar().findChild(QMenu, "code_lsp_menu")
        self.assertIsNotNone(menu)
        commands = self.window._komodo_commands()
        for command in ("cmd_lspFindReferences", "cmd_lspRename", "cmd_lspQuickFix", "cmd_lspRestart"):
            self.assertIn(command, commands)
        self.assertTrue(commands["cmd_lspRename"].enabled())
        self.assertTrue(commands["cmd_goToDefinition"].enabled())

    def test_restart_reopens_documents(self):
        first = self.lsp.manager.client_of(self.editor)
        self.lsp.restart()
        self.assertTrue(wait_for(lambda: self.lsp.handles(self.editor) and self.doc().opened))
        self.assertIsNot(self.lsp.manager.client_of(self.editor), first)
        self.assertEqual(len(self.messages("initialize")), 2)

    def test_server_crash_falls_back(self):
        client = self.lsp.manager.client_of(self.editor)
        client._proc.kill()
        self.assertTrue(wait_for(lambda: not self.lsp.handles(self.editor)))
        self.assertEqual(self.lsp.manager.clients, {})

    def test_turned_off(self):
        self.prefs.set("lsp_enabled", False)
        self.assertTrue(wait_for(lambda: not self.lsp.handles(self.editor)))
        self.assertEqual(self.lsp.manager.clients, {})

    def test_log(self):
        self.lsp.show_log()
        self.assertIn("[Fake] starting", self.window._editor().current_text())


class MissingServerTestCase(unittest.TestCase):
    def test_hint_once_per_server(self):
        from qtedit.main_window import MainWindow
        prefs = get_global_prefs()
        tmp = tempfile.mkdtemp(prefix="qtedit-lsp-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for name, value in (("lsp_enabled", True), (servers.PREF_SERVERS, [{
                "id": "nope", "name": "Nope", "command": ["no-such-server-xyz"], "extensions": {".np": "np"},
                "install_hint": "pip install nope"}])):
            prefs.set(name, value)
            self.addCleanup(prefs.delete, name)
        window = MainWindow(restore=False)
        self.addCleanup(lambda: (window.close_without_asking(), window.deleteLater(), _app.processEvents()))
        sent = []
        with mock.patch.object(window.notifier, "send", lambda text, *a, **k: sent.append(text)):
            for name in ("a.np", "b.np"):
                path = os.path.join(tmp, name)
                open(path, "w").close()
                window.open_file(path)
        self.assertEqual(len(sent), 1)
        self.assertIn("pip install nope", sent[0])
        self.assertFalse(window.lsp().handles(window._editor()))


if __name__ == "__main__":
    unittest.main()
