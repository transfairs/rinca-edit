"""AI assistance (ai/): the providers (Claude through a stand-in for the
SDK client, OpenAI-compatible and Ollama against a local HTTP server),
the prompts, the chat pane, rewrites, fixes, inline suggestions, commit
messages and the preferences. Nothing goes to a real service."""
import http.server
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from qtedit.ai import chat, prompts, providers, settings  # noqa: E402
from qtedit.ai.providers import ProviderError, Request, Result  # noqa: E402
from qtedit.prefs import get_global_prefs  # noqa: E402

_app = QApplication.instance() or QApplication([])


def wait_for(predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        _app.processEvents()
        time.sleep(0.005)
    return True


# -- Claude through a stand-in SDK client -----------------------------------------

class FakeStream:
    def __init__(self, pieces, message):
        self.text_stream = iter(pieces)
        self._message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._message


class FakeClient:
    def __init__(self, pieces=("Hel", "lo"), stop_reason="end_turn", model=None):
        self.calls = []
        self.pieces = pieces
        self.stop_reason = stop_reason
        self.model = model
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self.stream))

    def stream(self, **params):
        self.calls.append(params)
        message = SimpleNamespace(stop_reason=self.stop_reason, model=self.model or params["model"],
                                  usage=SimpleNamespace(input_tokens=10, output_tokens=2),
                                  stop_details=SimpleNamespace(explanation="not this"))
        return FakeStream(self.pieces, message)


class AnthropicTestCase(unittest.TestCase):
    def run_request(self, client, request):
        provider = providers.AnthropicProvider(client_factory=lambda: client)
        pieces = []
        result = provider.stream(request, pieces.append, lambda: False)
        return pieces, result

    def test_streams_with_cached_system_effort_and_fallbacks(self):
        client = FakeClient()
        pieces, result = self.run_request(client, Request(
            messages=[{"role": "user", "content": "hi"}], system="Be brief.", model="claude-opus-5-6",
            effort="high"))
        self.assertEqual("".join(pieces), "Hello")
        self.assertEqual((result.stop_reason, result.input_tokens, result.output_tokens), ("end_turn", 10, 2))
        params = client.calls[0]
        self.assertEqual(params["system"], [{"type": "text", "text": "Be brief.",
                                             "cache_control": {"type": "ephemeral"}}])
        self.assertEqual(params["output_config"], {"effort": "high"})
        self.assertEqual(params["fallbacks"], "default")
        self.assertEqual(params["betas"], [providers.FALLBACK_BETA])
        self.assertNotIn("thinking", params)

    def test_fast_haiku_without_thinking_or_fallbacks(self):
        client = FakeClient()
        self.run_request(client, Request(messages=[{"role": "user", "content": "x"}], model="claude-haiku-5-5",
                                         effort="low", fast=True))
        params = client.calls[0]
        self.assertEqual(params["thinking"], {"type": "disabled"})
        self.assertNotIn("fallbacks", params)

    def test_refusal_and_fallback_notes(self):
        _pieces, result = self.run_request(FakeClient(stop_reason="refusal"), Request(
            messages=[{"role": "user", "content": "x"}], model="claude-opus-5-6"))
        self.assertIn("declined", result.note)
        self.assertIn("not this", result.note)
        _pieces, result = self.run_request(FakeClient(model="claude-opus-4-8"), Request(
            messages=[{"role": "user", "content": "x"}], model="claude-opus-5-6"))
        self.assertEqual(result.note, "Answered by claude-opus-4-8.")

    def test_cancel_stops_reading(self):
        provider = providers.AnthropicProvider(client_factory=lambda: FakeClient(pieces=("a", "b", "c")))
        pieces = []
        result = provider.stream(Request(messages=[], model="m"), pieces.append, lambda: len(pieces) >= 1)
        self.assertEqual((pieces, result.stop_reason), (["a"], "cancelled"))

    def test_sdk_errors_become_provider_errors(self):
        import anthropic

        class Broken(FakeClient):
            def stream(self, **params):
                raise anthropic.APIConnectionError(request=mock.Mock())
        with self.assertRaises(ProviderError) as cm:
            self.run_request(Broken(), Request(messages=[], model="claude-opus-5-6"))
        self.assertIn("no connection", str(cm.exception))


# -- OpenAI-compatible and Ollama against a local server --------------------------

class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.requests.append((self.path, dict(self.headers), None))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"data": [{"id": "models/b-model"}, {"id": "a-model"}]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, dict(self.headers), body))
        if self.server.status != 200:
            self.send_response(self.server.status)
            self.end_headers()
            self.wfile.write(json.dumps({"error": {"message": "bad key"}}).encode())
            return
        self.send_response(200)
        self.end_headers()
        if self.path.endswith("/chat/completions"):
            for piece in ("Hi", " there"):
                chunk = {"choices": [{"delta": {"content": piece}, "finish_reason": None}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')
        else:
            for piece in ("Lo", "cal"):
                self.wfile.write((json.dumps({"message": {"content": piece}, "done": False}) + "\n").encode())
            self.wfile.write((json.dumps({"done": True, "done_reason": "stop", "eval_count": 2}) + "\n").encode())


class LocalServerTestCase(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.requests = []
        self.server.status = 200
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def test_openai_compatible_streaming(self):
        provider = providers.OpenAIProvider(api_key="sk-x", base_url=self.url + "/v1")
        pieces = []
        result = provider.stream(Request(messages=[{"role": "user", "content": "q"}], system="S", model="m",
                                         temperature=0.2), pieces.append, lambda: False)
        self.assertEqual(("".join(pieces), result.stop_reason), ("Hi there", "stop"))
        path, headers, body = self.server.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer sk-x")
        self.assertEqual(body["messages"][0], {"role": "system", "content": "S"})
        self.assertTrue(body["stream"])

    def test_ollama_streaming(self):
        provider = providers.OllamaProvider(base_url=self.url)
        pieces = []
        result = provider.stream(Request(messages=[{"role": "user", "content": "q"}], model="qwen", max_tokens=9),
                                 pieces.append, lambda: False)
        self.assertEqual(("".join(pieces), result.output_tokens), ("Local", 2))
        path, _headers, body = self.server.requests[0]
        self.assertEqual((path, body["options"]["num_predict"]), ("/api/chat", 9))

    def test_http_errors(self):
        self.server.status = 401
        provider = providers.OpenAIProvider(api_key="bad", base_url=self.url)
        with self.assertRaises(ProviderError) as cm:
            provider.stream(Request(messages=[], model="m"), lambda t: None, lambda: False)
        self.assertIn("401", str(cm.exception))
        self.assertIn("bad key", str(cm.exception))

    def test_providers_of_the_openai_api(self):
        for name, info in providers.PROVIDERS.items():
            provider = providers.make(name, api_key="k", base_url=self.url)
            expected = {"anthropic": providers.AnthropicProvider, "openai": providers.OpenAIProvider,
                        "ollama": providers.OllamaProvider}[info["kind"]]
            self.assertIsInstance(provider, expected, name)
        with self.assertRaises(ProviderError):
            providers.make("nonesuch")

    def test_azure_key_header_and_openai_limits(self):
        provider = providers.make(providers.AZURE, api_key="az", base_url=self.url + "/openai/v1")
        provider.stream(Request(messages=[{"role": "user", "content": "q"}], model="dep", max_tokens=256,
                                temperature=0.2), lambda t: None, lambda: False)
        path, headers, body = self.server.requests[0]
        self.assertEqual(path, "/openai/v1/chat/completions")
        self.assertEqual({k.lower(): v for k, v in headers.items()}["api-key"], "az")
        self.assertNotIn("Authorization", headers)
        self.assertEqual(body["max_completion_tokens"], 256)
        self.assertNotIn("temperature", body)

    def test_long_answers_go_without_a_limit(self):
        provider = providers.make(providers.MISTRAL, api_key="m", base_url=self.url)
        provider.stream(Request(messages=[], model="mistral-large-latest", max_tokens=32000, temperature=0.2),
                        lambda t: None, lambda: False)
        body = self.server.requests[0][2]
        self.assertNotIn("max_tokens", body)
        self.assertEqual(body["temperature"], 0.2)
        self.assertNotIn("stream_options", body)

    def test_list_models(self):
        self.assertEqual(providers.list_models(providers.GEMINI, api_key="g", base_url=self.url),
                         ["a-model", "b-model"])
        path, headers, _ = self.server.requests[0]
        self.assertEqual((path, headers["Authorization"]), ("/models", "Bearer g"))
        self.assertIn("claude-opus-5-6", providers.list_models(providers.ANTHROPIC))
        with self.assertRaises(ProviderError):
            providers.list_models(providers.COMPATIBLE)

    def test_address_needed(self):
        with self.assertRaises(ProviderError) as cm:
            providers.make(providers.COMPATIBLE).stream(Request(messages=[], model="m"), lambda t: None,
                                                        lambda: False)
        self.assertIn("address", str(cm.exception))

    def test_key_from_the_environment(self):
        with mock.patch.object(settings, "stored_key", lambda name: None), \
                mock.patch("qtedit.environ.user_environment", lambda *a, **k: {"MISTRAL_API_KEY": "env-key"}):
            self.assertEqual(settings.api_key(providers.MISTRAL), "env-key")
            self.assertIsNone(settings.api_key(providers.GROQ))
            self.assertIsNone(settings.api_key(providers.ANTHROPIC))

    def test_no_model_chosen(self):
        with self.assertRaises(ProviderError):
            providers.OpenAIProvider(base_url=self.url).stream(Request(messages=[]), lambda t: None, lambda: False)


# -- prompts ----------------------------------------------------------------------

class PromptsTestCase(unittest.TestCase):
    def test_fences_and_blocks(self):
        self.assertEqual(prompts.strip_fences("```python\nx = 1\n```\n"), "x = 1")
        self.assertEqual(prompts.strip_fences("x = 1"), "x = 1")
        self.assertEqual(prompts.code_blocks("a\n```py\n1\n```\nb\n```\n2\n```"), [("py", "1\n"), ("", "2\n")])

    def test_inline_cleanup(self):
        self.assertEqual(prompts.clean_inline("```\nreturn x\n```", "def f(x):\n    ", ""), "return x")
        self.assertEqual(prompts.clean_inline("    total += 1", "    total", ""), " += 1")
        self.assertEqual(prompts.clean_inline("x)", "f(", ")"), "x")
        self.assertEqual(prompts.clean_inline("  \n", "a", ""), "")

    def test_file_block(self):
        block = prompts.file_block("/p/a.py", "Python", "print(1)", "print")
        self.assertIn('<file path="/p/a.py" language="Python">', block)
        self.assertIn("<selection>\nprint\n</selection>", block)
        big = prompts.file_block(None, None, "x" * (prompts.MAX_FILE_CHARS + 10))
        self.assertIn('truncated="yes"', big)

    def test_chat_shows_question_without_the_file(self):
        self.assertEqual(chat._short('<file path="a">\nlots\n</file>\n\nWhy?'), "[current file attached]\n\nWhy?")


# -- the window -------------------------------------------------------------------

class FakeProvider:
    name = "fake"

    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def stream(self, request, on_text, cancelled):
        self.requests.append(request)
        answer = self.answers.pop(0) if self.answers else ""
        if isinstance(answer, Exception):
            raise answer
        for piece in answer.split("|"):
            if cancelled():
                return Result(stop_reason="cancelled")
            on_text(piece)
        return Result(stop_reason="end_turn")


class WindowTestCase(unittest.TestCase):
    def setUp(self):
        from qtedit.main_window import MainWindow
        self.tmp = tempfile.mkdtemp(prefix="qtedit-ai-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.prefs = get_global_prefs()
        self.set_pref(settings.PREF_ENABLED, True)
        self.path = os.path.join(self.tmp, "a.py")
        with open(self.path, "w") as f:
            f.write("def add(a, b):\n    return a - b\n")
        self.window = MainWindow(restore=False)
        self.addCleanup(lambda: (self.window.close_without_asking(), self.window.deleteLater(),
                                 _app.processEvents()))
        self.window.open_file(self.path)
        self.editor = self.window._editor()
        self.ai = self.window.ai()

    def set_pref(self, name, value):
        had, old = self.prefs.has_local(name), self.prefs.get(name)
        self.prefs.set(name, value)
        if had:
            self.addCleanup(self.prefs.set, name, old)
        else:
            self.addCleanup(self.prefs.delete, name)

    def fake(self, *answers):
        provider = FakeProvider(answers)
        patcher = mock.patch.object(settings, "make_provider", lambda prefs, name=None: provider)
        patcher.start()
        self.addCleanup(patcher.stop)
        return provider

    def test_chat_streams_answer_with_file_context(self):
        provider = self.fake("Use |`+`.\n```python\nreturn a + b\n```\n")
        self.ai.widget.include_file.setChecked(True)
        self.ai.widget.input.setPlainText("Why is add wrong?")
        self.ai.widget.send()
        self.assertTrue(wait_for(lambda: self.ai.widget.streaming is None and len(self.ai.widget.turns) == 2))
        request = provider.requests[0]
        self.assertIn('<file path="' + self.path, request.messages[-1]["content"])
        self.assertTrue(request.messages[-1]["content"].endswith("Why is add wrong?"))
        self.assertEqual(request.model, "claude-opus-5-6")
        self.assertEqual(self.ai.widget.code_block(0), "return a + b\n")
        self.assertIn("Insert at cursor", self.ai.widget.transcript.toHtml())
        # A follow-up sends the history.
        provider.answers.append("Sure.")
        self.ai.ask("And tests?", include_file=False)
        self.assertTrue(wait_for(lambda: len(self.ai.widget.turns) == 4))
        self.assertEqual([m["role"] for m in provider.requests[1].messages], ["user", "assistant", "user"])
        self.assertEqual(provider.requests[1].messages[-1]["content"], "And tests?")

    def test_insert_code_block(self):
        self.editor.gotoPos(self.editor.length())
        self.ai.insert_code("# new\n")
        self.assertTrue(self.editor.current_text().endswith("# new\n"))

    def test_rewrite_selection_after_confirming(self):
        self.fake("```python\ndef add(a, b):\n    return a + b\n```")
        self.editor.selectAll()
        seen = []
        self.ai.rewrite_selection("fix the bug", accept=lambda old, new: seen.append((old, new)) or True)
        self.assertTrue(wait_for(lambda: seen))
        self.assertEqual(self.editor.current_text(), "def add(a, b):\n    return a + b\n")

    def test_rewrite_declined(self):
        self.fake("x = 1")
        self.editor.selectAll()
        done = []
        self.ai.rewrite_selection("anything", accept=lambda old, new: done.append(1) and False)
        self.assertTrue(wait_for(lambda: done))
        self.assertEqual(self.editor.current_text(), "def add(a, b):\n    return a - b\n")

    def test_fix_problem_sends_the_lint_message(self):
        from qtedit import lint
        provider = self.fake("def add(a, b):\n    return a + b")
        self.editor.lint.results = lint.LintResults([lint.LintResult("wrong operator", lint.SEV_ERROR, 2, 5, 2, 17)])
        self.editor.gotoLine(1)
        applied = []
        self.ai.fix_problem(accept=lambda old, new: applied.append(new) or True)
        self.assertTrue(wait_for(lambda: applied))
        self.assertIn("wrong operator", provider.requests[0].messages[0]["content"])
        self.assertIn("return a + b", self.editor.current_text())

    def test_inline_suggestion_shows_and_tab_takes_it(self):
        self.set_pref(settings.PREF_INLINE, True)
        self.set_pref(settings.PREF_INLINE_DELAY, 100)
        provider = self.fake("```\n(a, b)\n```")
        self.editor.setText("def add(a, b):\n    return a + b\n\nadd")
        self.editor.gotoPos(self.editor.length())
        self.window.show()
        self.ai.char_added(self.editor)
        self.assertTrue(wait_for(lambda: self.ai.inline.ghost is not None))
        self.assertEqual(provider.requests[0].model, "claude-haiku-5-5")
        self.assertTrue(provider.requests[0].fast)
        line = self.editor.lineCount() - 1
        self.assertEqual(self.editor.eOLAnnotationText(line), "(a, b)")
        self.assertEqual(self.editor.current_text().count("(a, b)"), 1)  # not in the buffer yet
        QApplication.sendEvent(self.editor, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab,
                                                      Qt.KeyboardModifier.NoModifier))
        self.assertTrue(self.editor.current_text().endswith("add(a, b)"))
        self.assertEqual(self.editor.eOLAnnotationText(line), "")
        self.assertIsNone(self.ai.inline.ghost)

    def test_escape_and_moving_drop_the_ghost(self):
        self.editor.setText("x = ")
        self.editor.gotoPos(4)
        self.ai.inline.show(self.editor, 4, "42")
        QApplication.sendEvent(self.editor, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                                      Qt.KeyboardModifier.NoModifier))
        self.assertIsNone(self.ai.inline.ghost)
        self.ai.inline.show(self.editor, 4, "42")
        self.editor.gotoPos(0)
        _app.processEvents()
        self.assertIsNone(self.ai.inline.ghost)
        self.assertEqual(self.editor.current_text(), "x = ")

    def test_accept_word_keeps_the_rest(self):
        self.editor.setText("print")
        self.editor.gotoPos(5)
        self.ai.inline.show(self.editor, 5, "(value, other)")
        self.ai.inline.accept(word=True)
        self.assertEqual(self.editor.current_text(), "print(value")
        self.assertEqual(self.ai.inline.ghost.text, ", other)")

    def test_no_inline_in_the_middle_of_a_line(self):
        self.editor.setText("foo(bar)")
        self.editor.gotoPos(2)
        self.assertFalse(self.ai.inline.can_suggest(self.editor))
        self.editor.gotoPos(7)
        self.assertTrue(self.ai.inline.can_suggest(self.editor))

    def test_inline_off_by_default(self):
        self.fake("x")
        self.ai.char_added(self.editor)
        _app.processEvents()
        self.assertFalse(self.ai.inline._timer.isActive())

    def test_turned_off(self):
        self.prefs.set(settings.PREF_ENABLED, False)
        provider = self.fake("x")
        self.assertFalse(self.ai.ask("hi"))
        self.assertEqual(provider.requests, [])
        self.assertIn("Preferences > AI", self.ai.widget.transcript.toPlainText())

    def test_errors_show_in_the_pane(self):
        self.fake(ProviderError("Claude: no connection to the API."))
        self.ai.ask("hi", include_file=False)
        self.assertTrue(wait_for(lambda: "no connection" in self.ai.widget.status.text()))
        self.assertTrue(self.ai.widget.send_button.isEnabled())

    def test_menu_and_commands(self):
        from PySide6.QtWidgets import QMenu
        self.assertIsNotNone(self.window.menuBar().findChild(QMenu, "code_ai_menu"))
        commands = self.window._komodo_commands()
        for command in ("cmd_aiChat", "cmd_aiRewriteSelection", "cmd_aiExplainSelection", "cmd_aiToggleInline"):
            self.assertIn(command, commands)

    def test_commit_message(self):
        from qtedit.ai import ui as ai_ui
        provider = self.fake("Fix add|\n\nIt subtracted.")
        from PySide6.QtWidgets import QPlainTextEdit
        summary = QPlainTextEdit()
        self.addCleanup(summary.deleteLater)
        view = SimpleNamespace(summary=summary)
        done = []
        job = ai_ui.suggest_commit_message(view, "-a - b\n+a + b", done.append)
        self.assertIsNotNone(job)
        self.assertTrue(wait_for(lambda: done))
        self.assertEqual(done, [None])
        self.assertEqual(view.summary.toPlainText(), "Fix add\n\nIt subtracted.")
        self.assertIn("<diff>", provider.requests[0].messages[0]["content"])

    def test_commit_view_suggest_button(self):
        from qtedit.scc_ui import commit
        self.assertIs(commit.SUGGEST_MESSAGE, ai_ui_module().suggest_commit_message)
        provider = self.fake("Fix add")

        class Backend:
            def __init__(self):
                self.asked = []

            def status(self, paths, recursive, options):
                return []

            def diff(self, paths, options, external):
                self.asked.append(paths)
                return "--- a/a.py\n+++ b/a.py\n-a - b\n+a + b\n"
        backend = Backend()
        view = commit.CommitView(None, backend, [self.tmp])
        self.addCleanup(view.deleteLater)
        self.assertFalse(view.suggest_button.isHidden())
        view.suggest_button.click()
        self.assertTrue(wait_for(lambda: view.summary.toPlainText() == "Fix add" and view._suggest_job is None))
        self.assertEqual(backend.asked, [[self.tmp]])
        self.assertIn("+a + b", provider.requests[0].messages[0]["content"])


def ai_ui_module():
    from qtedit.ai import ui
    return ui


class PrefsTestCase(unittest.TestCase):
    def test_panel_round_trip(self):
        from qtedit import prefs_panels
        from qtedit.ai import prefs_ui
        from qtedit.prefs import PrefSet
        prefs_ui.register_panel()
        prefs = PrefSet()
        panel = prefs_panels.Panel(prefs_ui.PANEL_URL)
        self.addCleanup(panel.deleteLater)
        keys = {}
        with mock.patch.object(settings, "stored_key", lambda name: keys.get(name)), \
                mock.patch.object(settings, "set_api_key", lambda name, key: keys.__setitem__(name, key) or True), \
                mock.patch.object(providers, "ollama_models", lambda *a, **k: ["llama3"]):
            panel.load(prefs)
            script = panel.script if hasattr(panel, "script") else None
            script = script or next(s for s in panel.findChildren(prefs_ui.AiPrefsScript))
            w = script.widget
            self.assertFalse(w.enabled.isChecked())
            self.assertEqual(w.chat_model.currentText(), "claude-opus-5-6")
            w.enabled.setChecked(True)
            w.api_key.setText("sk-ant-test")
            w.provider.setCurrentIndex(w.provider.findData(providers.OLLAMA))
            self.assertEqual(w.chat_model.itemText(0), "llama3")
            w.chat_model.setEditText("llama3")
            changes = script.changes(prefs)
        self.assertEqual(keys, {providers.ANTHROPIC: "sk-ant-test"})
        self.assertTrue(changes[settings.PREF_ENABLED])
        self.assertEqual(changes[settings.PREF_PROVIDER], providers.OLLAMA)
        self.assertEqual(changes[settings.model_pref(providers.OLLAMA, "chat")], "llama3")
        self.assertNotIn(settings.model_pref(providers.ANTHROPIC, "chat"), changes)

    def test_list_models_button(self):
        from qtedit import prefs_panels
        from qtedit.ai import prefs_ui
        from qtedit.prefs import PrefSet
        prefs_ui.register_panel()
        prefs = PrefSet()
        panel = prefs_panels.Panel(prefs_ui.PANEL_URL)
        self.addCleanup(panel.deleteLater)
        asked = []

        def fake_list(name, api_key=None, base_url=None):
            asked.append((name, api_key, base_url))
            if name == providers.XAI:
                raise ProviderError("https://api.x.ai/v1/models: HTTP 401")
            return ["m-one", "m-two"]
        with mock.patch.object(settings, "stored_key", lambda name: None), \
                mock.patch.object(settings, "env_key", lambda name: None), \
                mock.patch.object(providers, "list_models", fake_list):
            panel.load(prefs)
            script = next(s for s in panel.findChildren(prefs_ui.AiPrefsScript))
            w = script.widget
            w.provider.setCurrentIndex(w.provider.findData(providers.GEMINI))
            w.api_key.setText("g-key")
            self.assertEqual(script.fetch_models(), ["m-one", "m-two"])
            self.assertEqual(asked[-1], (providers.GEMINI, "g-key", None))
            self.assertEqual(w.chat_model.currentText(), "m-one")
            self.assertIn("GEMINI_API_KEY", script._note(providers.GEMINI))
            w.provider.setCurrentIndex(w.provider.findData(providers.XAI))
            self.assertEqual(script.fetch_models(), [])
            self.assertIn("401", w.key_note.text())
            w.provider.setCurrentIndex(w.provider.findData(providers.LMSTUDIO))
            self.assertFalse(w.api_key.isEnabled())
            self.assertEqual(w.chat_model.itemText(0), "m-one")


if __name__ == "__main__":
    unittest.main()
