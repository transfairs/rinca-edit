"""The Unit Testing output parsers (Komodo IDE's unittest/parsers/*.js):
TAP, TeamCity, Go testing and pytest; and TAP 13 (node --test, Vitest,
Deno), Jest's JSON report and cargo test. Each takes the test command's
stdout piece by piece (feed) and returns the entries it made or changed,
by uuid:

    {"uuid", "summary", "group", "number", "duration",
     "location": {"path", "line", "symbol", "search"},
     "data": {"message" | "details" | "expected" | "actual" | ...},
     "state": "running" | "done", "result": "" | "ok" | "not ok" | "error"}

Unlike Komodo's, they keep a line that a read cut in two until its end
arrives.
"""

import os
import re
import uuid as _uuid


def new_uuid():
    return str(_uuid.uuid4())


def summary_of(name):
    """A test name as a summary: separators become spaces."""
    return re.sub(r"[._-]", " ", name)


class LineParser:
    """Whole lines from the pieces fed."""

    def __init__(self):
        self._partial = ""

    def feed(self, text):
        results = {}
        text = self._partial + text
        lines = re.split(r"\r\n|\n", text)
        self._partial = lines.pop()
        for line in lines:
            self.line(line, results)
        return results

    def finish(self):
        """The command ended: the last line, if it had no newline."""
        results = {}
        if self._partial:
            line, self._partial = self._partial, ""
            self.line(line, results)
        return results

    def line(self, line, results):
        raise NotImplementedError


class TapParser(LineParser):
    """TAP (Test Anything Protocol), as prove, Komodo's mocha reporter and
    rspec_tap write it."""

    # ./t/00_compile.t ....... (older prove) or ./t/basic.t .. (newer)
    SUITE_RX = re.compile(r"^([^\s].+?)\s\.\.+\s?$")
    # ok 1 - test name
    TEST_RX = re.compile(r"^([\w\s]+?)\s(\d+)[\s-]+(.*)$")

    def __init__(self):
        super().__init__()
        self.suite = ""
        self.last = None
        self.parsing_error = None

    def line(self, line, results):
        if not line:
            return
        if line[:3] in ("ok ", "not"):
            match = self.TEST_RX.match(line)
            if match:
                result, number, summary = match.groups()
                entry = {
                    "uuid": new_uuid(),
                    "summary": re.sub(r"(\w)[._-](\w)", r"\1 \2", summary),
                    "number": number,
                    "group": self.suite,
                    "location": {"path": self.suite, "symbol": summary, "search": summary},
                    "data": {"message": ""},
                    "state": "done",
                    "result": "ok" if result == "ok" else "not ok",
                }
                self.last = entry
                self.parsing_error = None
                results[entry["uuid"]] = entry
                return
        if line.rstrip().endswith("..") and not line.startswith("#"):
            match = self.SUITE_RX.match(line)
            if match:
                self.suite = match.group(1)
                self.last = None
                self.parsing_error = None
                return
        if self.last is not None and line.startswith("# "):
            if line.startswith("# Subtest"):  # subtests are not supported
                self.parsing_error = None
                return
            if line.startswith("# Looks like"):
                self.parsing_error = {
                    "uuid": new_uuid(),
                    "summary": line[2:],
                    "group": self.suite,
                    "data": {"message": ""},
                    "state": "done",
                    "result": "error",
                }
                results[self.parsing_error["uuid"]] = self.parsing_error
                return
            self.last["data"]["message"] += line[2:] + "\n"
            self.parsing_error = None
            results[self.last["uuid"]] = self.last
            return
        if self.parsing_error is not None and (line.startswith("Dubious") or line.startswith("Failed")):
            self.parsing_error["data"]["message"] += line + "\n"
            results[self.parsing_error["uuid"]] = self.parsing_error


class TeamCityParser(LineParser):
    """TeamCity service messages (phpunit --teamcity)."""

    KEYVALUE_RX = re.compile(r"\s(\w+)='((?:[^'|]|\|.)*)'")

    def __init__(self):
        super().__init__()
        self.suite = ""
        self.mapping = {}

    @staticmethod
    def unescape(value):
        """TeamCity's | escapes."""
        replacements = {"|n": "\n", "|r": "\r", "|'": "'", "||": "|", "|[": "[", "|]": "]"}
        return re.sub(r"\|[nr'|\[\]]", lambda m: replacements[m.group(0)], value)

    def line(self, line, results):
        if not line.startswith("##teamcity"):
            return
        line = line[len("##teamcity"):]
        space = line.find(" ")
        action = line[1:space] if space > 0 else line[1:].rstrip("]")
        data = {key: self.unescape(value) for key, value in self.KEYVALUE_RX.findall(line)}
        name = data.get("name", "")
        if action == "testSuiteStarted":
            self.suite = name
        elif action == "testSuiteFinished":
            self.suite = ""
        elif action == "testStarted":
            path = ""
            hint = data.get("locationHint")
            if hint:
                uri = hint.split("::")[0]
                path = uri[uri.find("://") + 3:] if "://" in uri else uri
            entry = {
                "uuid": new_uuid(),
                "summary": summary_of(name),
                "group": self.suite,
                "location": {"path": path, "symbol": name, "search": name},
                "data": {},
                "state": "running",
                "result": "",
            }
            self.mapping[self.suite + name] = entry
            results[entry["uuid"]] = entry
        elif action == "testFinished":
            entry = self.mapping.get(self.suite + name)
            if entry is not None and entry["state"] != "done":
                entry["state"] = "done"
                entry["result"] = "ok"
                entry["duration"] = data.get("duration")
                results[entry["uuid"]] = entry
        elif action in ("testFailed", "testIgnored"):
            entry = self.mapping.get(self.suite + name)
            if entry is None:
                return
            entry["state"] = "done"
            if action == "testIgnored":
                entry["result"] = "ok"
                entry["data"] = {"message": data.get("message", "")}
            else:
                entry["result"] = "not ok" if data.get("expected") else "error"
                entry["data"] = {"expected": data.get("expected"), "actual": data.get("actual"),
                                 "message": data.get("message"), "details": data.get("details")}
            results[entry["uuid"]] = entry


class GoParser(LineParser):
    """go test -v."""

    # --- FAIL: TestReplacePlaceholder (0.00s)
    TEST_RX = re.compile(r"^\s*--- ([A-Z]+): (.*?) \((\d+\.\d+s)\)$")
    # terminal_test.go:25: expected: x, actual: y
    RESULT_RX = re.compile(r"^(\w+\.go):(\d+): expected:\s(.*?), actual: (.*)$")
    # terminal_test.go:25: any message
    LOCATION_RX = re.compile(r"^(\w+\.go):(\d+): ")
    COLOR_RX = re.compile(r"\x1b?\[\d{0,2}m")

    def __init__(self):
        super().__init__()
        self.last = None
        # Go 1.14 and later write a test's messages under "=== RUN name",
        # before its result line; older ones after it.
        self.running = None
        self.held = []

    def line(self, line, results):
        if not line:
            return
        if line.startswith("=== RUN"):
            self.running = line[len("=== RUN"):].strip()
            self.held = []
            return
        if line.lstrip().startswith("---"):
            match = self.TEST_RX.match(line)
            if match:
                result, name, duration = match.groups()
                entry = {
                    "uuid": new_uuid(),
                    "summary": summary_of(name),
                    "duration": duration,
                    "location": {"symbol": name, "search": name},
                    "data": {"message": ""},
                    "state": "done",
                    "result": "ok" if result in ("PASS", "SKIP") else "not ok",
                }
                if name == self.running:
                    for text in self.held:
                        self._message(entry, text)
                    self.running, self.held = None, []
                results[entry["uuid"]] = entry
                self.last = entry
                return
        if line.startswith(("\t", "    ")):
            text = self.COLOR_RX.sub("", line.strip())
            if self.running is not None:
                self.held.append(text)
            elif self.last is not None:
                self._message(self.last, text)
                results[self.last["uuid"]] = self.last

    def _message(self, entry, text):
        entry["data"]["message"] += text + ("\n" if text else "")
        match = self.RESULT_RX.match(text)
        if match:
            path, number, expected, actual = match.groups()
            entry["data"]["expected"] = expected
            entry["data"]["actual"] = actual
        else:
            match = self.LOCATION_RX.match(text)
            if match:
                path, number = match.groups()
        if match:
            entry["location"]["path"] = path
            entry["location"]["line"] = int(number)


class PytestParser(LineParser):
    """pytest -v --tb short -r a."""

    # tests/test_requests.py::test_sync PASSED
    ENTRY_RX = re.compile(r"^(.*?)::(\S+?)\s(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)(?:\s.*)?$")
    # FAIL tests/test_routes.py::test_static_routes  (old pytest)
    # FAILED tests/test_routes.py::test_static_routes - assert 1 == 2
    ENTRY_FAIL_RX = re.compile(r"^(FAIL|FAILED|ERROR)\s(.*?)::(\S+?)(?:\s-\s.*)?$")
    # tests/test_requests.py:20: in test_sync
    ENTRY_DETAILS_RX = re.compile(r"^(.*?):\d+: in (\S+)$")
    # ==== short test summary info ====
    STATE_RX = re.compile(r"^===+.*\s(\w+)\s=+$")
    # ---- Captured stderr call ----
    SUBSTATE_RX = re.compile(r"^---+\s([\w\s]+?)\s-+$")
    # 2016-11-07 15:47:32,840: INFO: Goin' Fast
    STDERR_RX = re.compile(r"^.*?:\s")
    EXPECTED_RX = re.compile(r"^E\s+-(.*)$")
    ACTUAL_RX = re.compile(r"^E\s+\+(.*)$")
    TYPED_ERROR_RX = re.compile(r"^E\s+(\w+): (.*)$")
    # ___ test_name ___ / ___ Class.test_name ___
    SECTION_RX = re.compile(r"^_{3,}\s(.*?)\s_{3,}$")

    RESULTS = {"PASSED": "ok", "SKIPPED": "ok", "XFAIL": "ok", "XPASS": "ok", "FAILED": "not ok",
               "ERROR": "error"}

    def __init__(self):
        super().__init__()
        self.mapping = {}
        self.state = None
        self.sub_state = None
        self.last = None

    def _remember(self, suite, test, entry):
        self.mapping[suite + test] = entry
        self.mapping[re.sub(r"::.*", "", suite) + test] = entry
        self.mapping[re.sub(r"::.*", "", suite) + test.split("::")[-1]] = entry

    def _entry(self, suite, test, result, uuid=None):
        name = test.split("::")[-1]
        group = suite
        if "::" in test:
            group = suite + "::" + test.rsplit("::", 1)[0]
        symbol = re.sub(r"\[.*\]$", "", name)
        return {
            "uuid": uuid or new_uuid(),
            "summary": summary_of(name),
            "group": group,
            "location": {"path": suite, "symbol": symbol, "search": symbol},
            "data": {"details": "", "stderr": ""},
            "state": "done",
            "result": result,
        }

    def line(self, line, results):
        if not line:
            return
        if line.startswith("==="):
            self.sub_state = None
            match = self.STATE_RX.match(line)
            if match:
                self.state = match.group(1)
                return
        if self.state == "starts":
            match = self.ENTRY_RX.match(line)
            if match:
                suite, test, result = match.groups()
                entry = self._entry(suite, test, self.RESULTS.get(result, "not ok"))
                self._remember(suite, test, entry)
                self.last = entry
                results[entry["uuid"]] = entry
                return
        if self.state == "info":
            match = self.ENTRY_FAIL_RX.match(line)
            if match:
                kind, suite, test = match.groups()
                matched = self.mapping.get(suite + test)
                if matched is not None:
                    matched["result"] = "error" if kind == "ERROR" else "not ok"
                    results[matched["uuid"]] = matched
                    self.last = matched
                else:
                    entry = self._entry(suite, test, "error" if kind == "ERROR" else "not ok")
                    self._remember(suite, test, entry)
                    self.last = entry
                    results[entry["uuid"]] = entry
                return
        if self.state in ("FAILURES", "ERRORS"):
            if line.startswith("___"):
                self.sub_state = "details"
                self.last = None
                match = self.SECTION_RX.match(line)
                if match:
                    name = match.group(1).split(".")[-1].replace("ERROR at setup of ", "")
                    candidates = [e for key, e in self.mapping.items() if key.endswith(name)]
                    if candidates:
                        self.last = candidates[0]
                return
            if line.startswith("---"):
                match = self.SUBSTATE_RX.match(line)
                if match:
                    self.sub_state = match.group(1)
                    return
            if self.sub_state == "details":
                if self.last is None:
                    match = self.ENTRY_DETAILS_RX.match(line)
                    if match:
                        suite, test = match.groups()
                        self.last = self.mapping.get(suite + test)
                    return
                data = self.last["data"]
                expected = self.EXPECTED_RX.match(line)
                actual = self.ACTUAL_RX.match(line)
                typed = self.TYPED_ERROR_RX.match(line)
                if expected:
                    data["expected"] = expected.group(1)
                elif actual:
                    data["actual"] = actual.group(1)
                elif typed:
                    data[typed.group(1)] = typed.group(2)
                else:
                    data["details"] = data.get("details", "") + line.strip() + "\n"
                    match = self.ENTRY_DETAILS_RX.match(line)
                    if match and not self.last["location"].get("line"):
                        number = re.match(r"^.*?:(\d+): in ", line)
                        if number and match.group(1) == self.last["location"]["path"]:
                            self.last["location"]["line"] = int(number.group(1))
                results[self.last["uuid"]] = self.last
            elif self.sub_state == "Captured stderr call" and self.last is not None:
                self.last["data"]["stderr"] = self.last["data"].get("stderr", "") + self.STDERR_RX.sub("", line) + "\n"
                results[self.last["uuid"]] = self.last


class JestJsonParser(LineParser):
    """jest --json (and vitest --reporter=json): one JSON report on
    standard output when the run ends; each assertion a test."""

    def __init__(self):
        super().__init__()
        self.text = []

    def feed(self, text):
        self.text.append(text)
        return {}

    def finish(self):
        import json
        raw = "".join(self.text)
        self.text = []
        start = raw.find("{")
        results = {}
        if start < 0:
            return results
        try:
            report = json.loads(raw[start:raw.rfind("}") + 1])
        except ValueError:
            entry = self._entry("The test report could not be read", "", "", "error")
            entry["data"]["message"] = raw[-4000:]
            results[entry["uuid"]] = entry
            return results
        for suite in report.get("testResults") or []:
            path = suite.get("name") or suite.get("testFilePath") or ""
            assertions = suite.get("assertionResults") or suite.get("testResults") or []
            if not assertions and suite.get("message"):
                entry = self._entry(os.path.basename(path), path, "", "error")
                entry["data"]["message"] = suite["message"]
                results[entry["uuid"]] = entry
            for test in assertions:
                status = test.get("status")
                if status in ("pending", "skipped", "todo", "disabled"):
                    result = "ok"
                elif status == "passed":
                    result = "ok"
                else:
                    result = "not ok"
                title = test.get("fullName") or test.get("title") or ""
                entry = self._entry(title, path, test.get("title") or title, result)
                entry["group"] = " > ".join(test.get("ancestorTitles") or []) or os.path.basename(path)
                messages = test.get("failureMessages") or []
                entry["data"]["message"] = "\n".join(str(m) for m in messages)
                if status in ("pending", "skipped", "todo", "disabled"):
                    entry["data"]["message"] = status
                location = test.get("location") or {}
                if location.get("line"):
                    entry["location"]["line"] = int(location["line"])
                if test.get("duration") is not None:
                    entry["duration"] = f"{test['duration'] / 1000:.3f}s"
                results[entry["uuid"]] = entry
        return results

    @staticmethod
    def _entry(summary, path, symbol, result):
        return {
            "uuid": new_uuid(),
            "summary": summary,
            "group": os.path.basename(path),
            "location": {"path": path, "symbol": symbol, "search": symbol},
            "data": {"message": ""},
            "state": "done",
            "result": result,
        }

    def line(self, line, results):  # pragma: no cover - feed is overridden
        pass


class CargoParser(LineParser):
    """cargo test: "test module::name ... ok", and the failures'
    output after "---- module::name stdout ----"."""

    TEST_RX = re.compile(r"^test (\S+?)(?: - should panic)? \.\.\. (ok|FAILED|ignored)")
    OUTPUT_RX = re.compile(r"^---- (\S+) stdout ----$")
    PANIC_RX = re.compile(r"panicked at (?:'.*?', )?([^:]+\.rs):(\d+):(\d+)")
    LEFT_RX = re.compile(r"^\s*left: (.*)$")
    RIGHT_RX = re.compile(r"^\s*right: (.*)$")

    def __init__(self):
        super().__init__()
        self.tests = {}
        self.output = None

    def line(self, line, results):
        match = self.TEST_RX.match(line)
        if match:
            name, outcome = match.groups()
            entry = {
                "uuid": new_uuid(),
                "summary": summary_of(name.rsplit("::", 1)[-1]),
                "group": name.rsplit("::", 1)[0] if "::" in name else "",
                "location": {"symbol": name.rsplit("::", 1)[-1], "search": "fn " + name.rsplit("::", 1)[-1]},
                "data": {"message": "ignored" if outcome == "ignored" else ""},
                "state": "done",
                "result": "not ok" if outcome == "FAILED" else "ok",
            }
            self.tests[name] = entry
            self.output = None
            results[entry["uuid"]] = entry
            return
        match = self.OUTPUT_RX.match(line)
        if match:
            self.output = self.tests.get(match.group(1))
            return
        if line.startswith(("failures:", "test result:")):
            self.output = None
            return
        if self.output is not None:
            data = self.output["data"]
            data["message"] += line + "\n"
            panic = self.PANIC_RX.search(line)
            if panic:
                self.output["location"]["path"] = panic.group(1)
                self.output["location"]["line"] = int(panic.group(2))
            left, right = self.LEFT_RX.match(line), self.RIGHT_RX.match(line)
            if left:
                data["actual"] = left.group(1)
            if right:
                data["expected"] = right.group(1)
            results[self.output["uuid"]] = self.output


class Tap13Parser(LineParser):
    """TAP 13 with subtests and YAML diagnostics, as node --test
    --test-reporter=tap, vitest --reporter=tap-flat and deno test
    --reporter=tap write it: an indented result belongs to the "#
    Subtest:" lines above it; a result whose YAML says type: 'suite' is a
    describe block, not a test."""

    RESULT_RX = re.compile(r"^(\s*)(ok|not ok)\b\s*(\d+)?\s*(?:-\s*)?(.*)$")
    SUBTEST_RX = re.compile(r"^(\s*)# Subtest: (.*)$")
    LOCATION_RX = re.compile(r"""^(?:location|at):\s*['"]?(.*?):(\d+)(?::\d+)?['"]?$""")
    VALUE_RX = re.compile(r"^(expected|actual|message|error):\s*(.*)$")
    DIRECTIVE_RX = re.compile(r"\s+#\s*(SKIP|TODO)\b.*$", re.IGNORECASE)
    TIME_RX = re.compile(r"\s+#\s*time=([\d.]+)ms\s*$")

    def __init__(self):
        super().__init__()
        self.names = {}
        self.held = None
        self.yaml = None

    def line(self, line, results):
        if self.yaml is not None:
            if line.strip() == "...":
                self._yaml_done(results)
            else:
                self.yaml.append(line)
            return
        if self.held is not None and line.strip() == "---":
            self.yaml = []
            return
        self._release(results)
        match = self.SUBTEST_RX.match(line)
        if match:
            indent = len(match.group(1))
            self.names = {k: v for k, v in self.names.items() if k < indent}
            self.names[indent] = match.group(2).strip()
            return
        match = self.RESULT_RX.match(line)
        if match:
            spaces, outcome, number, summary = match.groups()
            indent = len(spaces)
            time = self.TIME_RX.search(summary)
            summary = self.TIME_RX.sub("", summary)
            directive = self.DIRECTIVE_RX.search(summary)
            summary = self.DIRECTIVE_RX.sub("", summary).strip()
            group = " > ".join(v for k, v in sorted(self.names.items()) if k < indent)
            self.names = {k: v for k, v in self.names.items() if k < indent}
            self.held = {
                "uuid": new_uuid(),
                "summary": summary,
                "number": number or "",
                "group": group,
                "location": {"path": "", "symbol": summary.rsplit(" > ", 1)[-1],
                             "search": summary.rsplit(" > ", 1)[-1]},
                "data": {"message": directive.group(1).lower() if directive else ""},
                "state": "done",
                "result": "ok" if outcome == "ok" or directive else "not ok",
            }
            if time:
                self.held["duration"] = f"{float(time.group(1)) / 1000:.3f}s"

    def _yaml_done(self, results):
        lines, self.yaml = self.yaml, None
        entry = self.held
        stripped = [text.strip() for text in lines]
        if any(text in ("type: 'suite'", 'type: "suite"', "type: suite") for text in stripped):
            self.held = None
            return
        message = []
        for text in lines:
            bare = text.strip()
            if bare.startswith(("duration_ms:", "type:")):
                if bare.startswith("duration_ms:"):
                    try:
                        entry["duration"] = f"{float(bare.split(':', 1)[1]) / 1000:.3f}s"
                    except ValueError:
                        pass
                continue
            location = self.LOCATION_RX.match(bare)
            if location:
                path = location.group(1)
                if path.startswith("file://"):
                    path = path[len("file://"):]
                entry["location"]["path"] = path
                entry["location"]["line"] = int(location.group(2))
            value = self.VALUE_RX.match(bare)
            if value and value.group(1) in ("expected", "actual") and value.group(2) not in ("", "|-", "|"):
                entry["data"][value.group(1)] = value.group(2).strip("'\"")
            message.append(text)
        if message:
            width = min(len(t) - len(t.lstrip()) for t in message if t.strip()) if any(
                t.strip() for t in message) else 0
            entry["data"]["message"] = "\n".join(t[width:] for t in message).strip() + "\n"
        self._release(results)

    def _release(self, results):
        if self.held is not None:
            results[self.held["uuid"]] = self.held
            self.held = None

    def finish(self):
        results = super().finish()
        if self.yaml is not None:
            self._yaml_done(results)
        self._release(results)
        return results


PARSERS = {
    "tap": ("TAP (Test Anything Protocol)", TapParser),
    "teamcity": ("TeamCity", TeamCityParser),
    "go": ("Go testing", GoParser),
    "pytest": ("pytest", PytestParser),
    "tap13": ("TAP 13 (node --test, Vitest, Deno)", Tap13Parser),
    "jest": ("Jest JSON report", JestJsonParser),
    "cargo": ("cargo test", CargoParser),
}


def make_parser(parser_id):
    entry = PARSERS.get(parser_id)
    return entry[1]() if entry else TapParser()
