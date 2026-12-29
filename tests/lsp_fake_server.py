"""A small language server for the tests, speaking LSP over stdio.

It keeps the documents it is sent and answers from their text:
- diagnostics: each "TODO" is a warning, each "ERROR" an error;
- completion: the words of all documents, plus a snippet "fn";
- hover: the word under the position, as markdown;
- definition: the line "def <word>"; references: every occurrence;
- rename: every occurrence of the word, in every document;
- formatting: trailing spaces removed;
- code actions: "Replace TODO with DONE" on a line with TODO;
- symbols: the "def" lines.
Every message it gets is appended to $LSP_FAKE_LOG as a JSON line.
"""
import json
import os
import re
import sys

docs = {}
LOG = os.environ.get("LSP_FAKE_LOG")


def send(message):
    body = json.dumps(message).encode("utf-8")
    sys.stdout.buffer.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    sys.stdout.buffer.flush()


def read():
    length = None
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            break
        name, _, value = line.partition(b":")
        if name.lower() == b"content-length":
            length = int(value)
    return json.loads(sys.stdin.buffer.read(length))


def utf16_len(text):
    return len(text.encode("utf-16-le")) // 2


def utf16_to_index(line, character):
    count = 0
    for i, ch in enumerate(line):
        if count >= character:
            return i
        count += 2 if ord(ch) > 0xFFFF else 1
    return len(line)


def word_at(uri, pos):
    lines = docs[uri].split("\n")
    line = lines[pos["line"]] if pos["line"] < len(lines) else ""
    i = utf16_to_index(line, pos["character"])
    start = i
    while start > 0 and (line[start - 1].isalnum() or line[start - 1] == "_"):
        start -= 1
    end = i
    while end < len(line) and (line[end].isalnum() or line[end] == "_"):
        end += 1
    return line[start:end], pos["line"], utf16_len(line[:start]), utf16_len(line[:end])


def occurrences(word):
    found = []
    for uri, text in docs.items():
        for n, line in enumerate(text.split("\n")):
            for m in re.finditer(r"\b%s\b" % re.escape(word), line):
                found.append({"uri": uri, "range": {
                    "start": {"line": n, "character": utf16_len(line[:m.start()])},
                    "end": {"line": n, "character": utf16_len(line[:m.end()])}}})
    return found


def diagnostics(uri):
    result = []
    for n, line in enumerate(docs[uri].split("\n")):
        for word, severity in (("TODO", 2), ("ERROR", 1)):
            for m in re.finditer(word, line):
                result.append({"range": {"start": {"line": n, "character": utf16_len(line[:m.start()])},
                                         "end": {"line": n, "character": utf16_len(line[:m.end()])}},
                               "severity": severity, "source": "fake", "message": f"found {word}"})
    send({"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics",
          "params": {"uri": uri, "diagnostics": result}})


CAPABILITIES = {
    "positionEncoding": "utf-16",
    "textDocumentSync": {"openClose": True, "change": 1, "save": {"includeText": False}},
    "completionProvider": {"triggerCharacters": ["."], "resolveProvider": True},
    "signatureHelpProvider": {"triggerCharacters": ["("], "retriggerCharacters": [","]},
    "hoverProvider": True,
    "definitionProvider": True,
    "referencesProvider": True,
    "renameProvider": {"prepareProvider": True},
    "documentFormattingProvider": True,
    "codeActionProvider": True,
    "documentSymbolProvider": True,
    "workspaceSymbolProvider": True,
}


def handle(message):
    method = message.get("method")
    params = message.get("params") or {}
    rid = message.get("id")

    def reply(result):
        send({"jsonrpc": "2.0", "id": rid, "result": result})

    if method == "initialize":
        reply({"capabilities": CAPABILITIES, "serverInfo": {"name": "fake"}})
        send({"jsonrpc": "2.0", "id": "cfg-1", "method": "workspace/configuration",
              "params": {"items": [{"section": "fake"}]}})
    elif method == "textDocument/didOpen":
        doc = params["textDocument"]
        docs[doc["uri"]] = doc["text"]
        diagnostics(doc["uri"])
    elif method == "textDocument/didChange":
        uri = params["textDocument"]["uri"]
        docs[uri] = params["contentChanges"][-1]["text"]
        diagnostics(uri)
    elif method == "textDocument/didClose":
        docs.pop(params["textDocument"]["uri"], None)
    elif method == "textDocument/completion":
        words = sorted({w for text in docs.values() for w in re.findall(r"[A-Za-z_]\w+", text)})
        items = [{"label": w, "kind": 6} for w in words]
        items.append({"label": "fn", "kind": 15, "insertTextFormat": 2,
                      "insertText": "function ${1:name}(${2:args}) {$0}"})
        items.append({"label": "imported", "kind": 3, "data": "needs-import"})
        reply({"isIncomplete": False, "items": items})
    elif method == "completionItem/resolve":
        item = dict(params)
        if item.get("data") == "needs-import":
            item["additionalTextEdits"] = [{"range": {"start": {"line": 0, "character": 0},
                                                      "end": {"line": 0, "character": 0}},
                                            "newText": "import imported\n"}]
        reply(item)
    elif method == "textDocument/signatureHelp":
        reply({"signatures": [{"label": "add(a, b)", "parameters": [{"label": "a"}, {"label": [7, 8]}],
                               "documentation": "Adds."}],
               "activeSignature": 0, "activeParameter": 1 if params["context"].get("triggerCharacter") == ","
               else 0})
    elif method == "textDocument/hover":
        word = word_at(params["textDocument"]["uri"], params["position"])[0]
        reply({"contents": {"kind": "markdown", "value": f"**{word}**: a word"}} if word else None)
    elif method == "textDocument/definition":
        word = word_at(params["textDocument"]["uri"], params["position"])[0]
        found = [o for o in occurrences(word)
                 if docs[o["uri"]].split("\n")[o["range"]["start"]["line"]].lstrip().startswith("def ")]
        reply(found)
    elif method == "textDocument/references":
        word = word_at(params["textDocument"]["uri"], params["position"])[0]
        reply(occurrences(word))
    elif method == "textDocument/prepareRename":
        word, line, start, end = word_at(params["textDocument"]["uri"], params["position"])
        reply({"range": {"start": {"line": line, "character": start}, "end": {"line": line, "character": end}},
               "placeholder": word} if word else None)
    elif method == "textDocument/rename":
        word = word_at(params["textDocument"]["uri"], params["position"])[0]
        changes = {}
        for o in occurrences(word):
            changes.setdefault(o["uri"], []).append({"range": o["range"], "newText": params["newName"]})
        reply({"changes": changes})
    elif method == "textDocument/formatting":
        edits = []
        for n, line in enumerate(docs[params["textDocument"]["uri"]].split("\n")):
            stripped = line.rstrip(" ")
            if stripped != line:
                edits.append({"range": {"start": {"line": n, "character": utf16_len(stripped)},
                                        "end": {"line": n, "character": utf16_len(line)}}, "newText": ""})
        reply(edits)
    elif method == "textDocument/codeAction":
        uri = params["textDocument"]["uri"]
        n = params["range"]["start"]["line"]
        line = docs[uri].split("\n")[n]
        actions = []
        if "TODO" in line:
            i = line.index("TODO")
            actions.append({"title": "Replace TODO with DONE", "kind": "quickfix", "isPreferred": True,
                            "edit": {"changes": {uri: [{"range": {
                                "start": {"line": n, "character": utf16_len(line[:i])},
                                "end": {"line": n, "character": utf16_len(line[:i]) + 4}}, "newText": "DONE"}]}}})
        actions.append({"title": "Do nothing", "kind": "refactor", "command": "fake.nothing"})
        reply(actions)
    elif method == "textDocument/documentSymbol":
        uri = params["textDocument"]["uri"]
        symbols = []
        for n, line in enumerate(docs[uri].split("\n")):
            m = re.match(r"(\s*)def (\w+)", line)
            if m:
                start = utf16_len(m.group(1)) + 4
                rng = {"start": {"line": n, "character": start},
                       "end": {"line": n, "character": start + utf16_len(m.group(2))}}
                symbols.append({"name": m.group(2), "kind": 12, "range": rng, "selectionRange": rng})
        reply(symbols)
    elif method == "workspace/symbol":
        found = []
        for uri, text in docs.items():
            for n, line in enumerate(text.split("\n")):
                m = re.match(r"\s*def (\w+)", line)
                if m and params["query"].lower() in m.group(1).lower():
                    found.append({"name": m.group(1), "kind": 12, "location": {"uri": uri, "range": {
                        "start": {"line": n, "character": 0}, "end": {"line": n, "character": 1}}}})
        reply(found)
    elif method == "workspace/executeCommand":
        reply(None)
    elif method == "shutdown":
        reply(None)
    elif method == "exit":
        sys.exit(0)
    elif rid is not None and method is not None:
        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "unknown"}})


def main():
    while True:
        message = read()
        if message is None:
            return
        if LOG:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(message) + "\n")
        handle(message)


if __name__ == "__main__":
    main()
