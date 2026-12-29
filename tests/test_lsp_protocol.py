"""lsp/protocol.py and lsp/servers.py: framing, positions, snippets,
markup, edits, and which server serves which file."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from qtedit.editor import CodeEditor  # noqa: E402
from qtedit.lsp import protocol, servers  # noqa: E402
from qtedit.lsp.client import client_capabilities  # noqa: E402
from qtedit.lsp.manager import diagnostics_to_results  # noqa: E402

_app = QApplication.instance() or QApplication([])


class FramingTestCase(unittest.TestCase):
    def test_round_trip_in_pieces(self):
        data = protocol.encode({"id": 1, "result": "ä"}) + protocol.encode({"method": "x"})
        reader = protocol.FrameReader()
        got = []
        for i in range(0, len(data), 7):
            got += reader.feed(data[i:i + 7])
        self.assertEqual(got, [{"id": 1, "result": "ä"}, {"method": "x"}])

    def test_extra_headers_and_bad_body(self):
        reader = protocol.FrameReader()
        body = b'{"a": 1}'
        data = (b"Content-Type: application/vscode-jsonrpc\r\nContent-Length: 3\r\n\r\n{x}"
                + b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.assertEqual(reader.feed(data), [{"a": 1}])


class PositionTestCase(unittest.TestCase):
    def setUp(self):
        self.ed = CodeEditor()
        self.addCleanup(self.ed.deleteLater)
        self.ed.setText("aä😀b\nzweite")

    def test_utf16_counts_surrogates(self):
        pos = len("aä😀".encode("utf-8"))
        self.assertEqual(protocol.lsp_position(self.ed, pos, protocol.UTF16), {"line": 0, "character": 4})
        self.assertEqual(protocol.lsp_position(self.ed, pos, protocol.UTF8), {"line": 0, "character": 7})
        self.assertEqual(protocol.lsp_position(self.ed, pos, protocol.UTF32), {"line": 0, "character": 3})
        for enc, col in ((protocol.UTF16, 4), (protocol.UTF8, 7), (protocol.UTF32, 3)):
            self.assertEqual(protocol.editor_position(self.ed, {"line": 0, "character": col}, enc), pos)

    def test_clamped(self):
        self.assertEqual(protocol.editor_position(self.ed, {"line": 1, "character": 99}), self.ed.length())
        self.assertEqual(protocol.editor_position(self.ed, {"line": 9, "character": 0}), self.ed.length())

    def test_text_edits_on_str(self):
        text = "one ä two\nthree\n"
        edits = [{"range": {"start": {"line": 0, "character": 6}, "end": {"line": 0, "character": 9}},
                  "newText": "2"},
                 {"range": {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 5}},
                  "newText": "3"}]
        self.assertEqual(protocol.apply_text_edits(text, edits), "one ä 2\n3\n")

    def test_diagnostics_become_character_columns(self):
        self.ed.setText("x = ä TODO\n")
        results = diagnostics_to_results(self.ed, [
            {"range": {"start": {"line": 0, "character": 6}, "end": {"line": 0, "character": 10}},
             "severity": 2, "message": "todo", "source": "src", "code": "T1"},
            {"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 0}},
             "severity": 1, "message": "bad"},
            {"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}},
             "severity": 4, "message": "hint"}], protocol.UTF16)
        by_desc = {r.description: r for r in results}
        self.assertEqual(set(by_desc), {"src: todo [T1]", "bad"})
        self.assertEqual((by_desc["src: todo [T1]"].column_start, by_desc["src: todo [T1]"].column_end), (7, 11))
        self.assertEqual((by_desc["bad"].column_start, by_desc["bad"].column_end), (1, 2))


class SnippetTestCase(unittest.TestCase):
    def test_stops_placeholders_choices(self):
        text, stops = protocol.snippet_to_live_text("f(${1:a}, ${2|x,y|}, $3)$0")
        self.assertTrue(stops)
        self.assertEqual(text, "f([[%tabstop1:a]], [[%tabstop2:x]], [[%tabstop3]])[[%tabstop]]")

    def test_escapes_and_nesting(self):
        text, _ = protocol.snippet_to_live_text(r"\$x ${1:outer ${2:inner}} \}")
        self.assertEqual(text, "$x [[%tabstop1:outer [[%tabstop2:inner]]]] }")
        self.assertEqual(protocol.snippet_to_plain(r"${1:a}-$2-\$"), "a--$")

    def test_plain_text_without_stops(self):
        self.assertEqual(protocol.snippet_to_live_text("print()"), ("print()", False))

    def test_parsed_by_tabstops(self):
        from qtedit import tabstops
        text, _ = protocol.snippet_to_live_text("function ${1:name}(${2:args}) {$0}")
        tree = tabstops.parse(text)
        self.assertEqual(len(tree.insertion_table), 3)


class MarkupTestCase(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(protocol.markup_to_markdown({"kind": "markdown", "value": "**x**"}), "**x**")
        self.assertEqual(protocol.markup_to_markdown({"language": "python", "value": "x: int"}),
                         "```python\nx: int\n```")
        self.assertEqual(protocol.markup_to_text(["`a`", {"language": "py", "value": "b"}]), "a\nb")
        self.assertIn("<b>", protocol.markup_to_html({"kind": "markdown", "value": "**x**"}).replace(
            'font-weight:700', "<b>").replace("font-weight:600", "<b>"))

    def test_locations(self):
        rng = {"start": {"line": 1, "character": 2}, "end": {"line": 1, "character": 3}}
        self.assertEqual(protocol.locations({"uri": "file:///a", "range": rng}), [("file:///a", rng)])
        self.assertEqual(protocol.locations([{"targetUri": "file:///b", "targetRange": rng,
                                              "targetSelectionRange": rng}]), [("file:///b", rng)])
        self.assertEqual(protocol.locations(None), [])

    def test_uris(self):
        path = os.path.join(tempfile.gettempdir(), "a b", "ä.py")
        uri = protocol.uri_from_path(path)
        self.assertTrue(uri.startswith("file:///") or uri.startswith("file://"))
        self.assertIn("%20", uri)
        self.assertEqual(protocol.path_from_uri(uri), path)
        self.assertIsNone(protocol.path_from_uri("untitled:1"))


class ServersTestCase(unittest.TestCase):
    def test_root_by_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "proj", "pkg"))
            open(os.path.join(tmp, "proj", "pyproject.toml"), "w").close()
            path = os.path.join(tmp, "proj", "pkg", "m.py")
            self.assertEqual(servers.find_root(path, ["pyproject.toml"]), os.path.join(tmp, "proj"))
            self.assertEqual(servers.find_root(path, ["nothing-here"]), os.path.join(tmp, "proj", "pkg"))

    def test_custom_server_from_prefs(self):
        prefs = {servers.PREF_SERVERS: [{"id": "fake", "command": [sys.executable, "-c", "pass"],
                                         "extensions": {"fake": "fakelang"}}],
                 servers.PREF_DISABLED: []}
        spec, argv = servers.server_for("Text", "/x/y.fake", prefs)
        self.assertEqual(spec.id, "fake")
        self.assertEqual(argv[0], sys.executable)
        self.assertEqual(spec.language_id("Text", "/x/y.fake"), "fakelang")

    def test_disabled_and_missing(self):
        prefs = {servers.PREF_SERVERS: [{"id": "fake", "command": ["no-such-server-xyz"],
                                         "extensions": {".fake": "fake"}}]}
        spec, argv = servers.server_for("Text", "/x/y.fake", prefs)
        self.assertEqual((spec.id, argv), ("fake", None))
        prefs[servers.PREF_DISABLED] = ["fake"]
        self.assertEqual(servers.server_for("Text", "/x/y.fake", prefs), (None, None))

    def test_defaults_cover_the_usual_languages(self):
        ids = {s.id for s in servers.DEFAULT_SERVERS}
        for wanted in ("pyright", "typescript", "gopls", "rust-analyzer", "clangd"):
            self.assertIn(wanted, ids)
        self.assertEqual(servers.all_servers({})[0].language_id("Python3", "a.py"), "python")

    def test_settings_merge(self):
        spec = servers.ServerSpec("x", "X", [["x"]], settings={"a": 1})
        self.assertEqual(servers.settings_for(spec, {servers.PREF_SETTINGS: {"x": {"b": 2}}}), {"a": 1, "b": 2})

    def test_capabilities_offer_utf8(self):
        caps = client_capabilities()
        self.assertIn("utf-8", caps["general"]["positionEncodings"])
        self.assertTrue(caps["textDocument"]["completion"]["completionItem"]["snippetSupport"])


if __name__ == "__main__":
    unittest.main()
