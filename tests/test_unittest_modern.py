import json
import unittest

from qtedit.unittests import parsers

NODE_TAP = """\
TAP version 13
# Subtest: math
    # Subtest: adds
    ok 1 - adds
      ---
      duration_ms: 1.5
      ...
    # Subtest: subtracts
    not ok 2 - subtracts
      ---
      duration_ms: 0.7
      location: '/src/math.test.js:9:3'
      failureType: 'testCodeFailure'
      error: 'Expected values to be strictly equal'
      expected: 1
      actual: 2
      ...
    1..2
not ok 1 - math
  ---
  duration_ms: 3.1
  type: 'suite'
  ...
# Subtest: skipped one
ok 2 - skipped one # SKIP
  ---
  duration_ms: 0.1
  ...
1..2
# tests 3
"""

VITEST_FLAT = """\
TAP version 13
1..2
ok 1 - src/a.test.ts > group > works # time=1.00ms
not ok 2 - src/a.test.ts > group > fails # time=2.00ms
    ---
    error:
        name: "AssertionError"
        message: "expected 1 to be 2"
    at: "/src/a.test.ts:7:15"
    ...
"""

CARGO = """\
running 3 tests
test tests::adds ... ok
test tests::ignored_one ... ignored
test tests::breaks ... FAILED

failures:

---- tests::breaks stdout ----
thread 'tests::breaks' panicked at src/lib.rs:12:9:
assertion `left == right` failed
  left: 1
 right: 2

failures:
    tests::breaks

test result: FAILED. 1 passed; 1 failed; 1 ignored
"""

JEST = {
    "numFailedTests": 1,
    "testResults": [{
        "name": "/p/sum.test.js",
        "assertionResults": [
            {"ancestorTitles": ["sum"], "fullName": "sum adds", "title": "adds", "status": "passed",
             "duration": 3, "failureMessages": []},
            {"ancestorTitles": ["sum"], "fullName": "sum breaks", "title": "breaks", "status": "failed",
             "failureMessages": ["Error: expected 3"], "location": {"line": 8, "column": 3}},
            {"ancestorTitles": [], "fullName": "later", "title": "later", "status": "todo",
             "failureMessages": []},
        ]}, {
        "name": "/p/broken.test.js", "assertionResults": [], "message": "SyntaxError: Unexpected token"}],
}


def run(parser, text, chunk=7):
    results = {}
    for start in range(0, len(text), chunk):
        results.update(parser.feed(text[start:start + chunk]))
    results.update(parser.finish())
    return list(results.values())


class Tap13TestCase(unittest.TestCase):
    def test_node(self):
        entries = run(parsers.Tap13Parser(), NODE_TAP)
        by_name = {e["summary"]: e for e in entries}
        self.assertEqual(sorted(by_name), ["adds", "skipped one", "subtracts"])  # no suite entry
        self.assertEqual(by_name["adds"]["result"], "ok")
        self.assertEqual(by_name["adds"]["group"], "math")
        self.assertEqual(by_name["adds"]["duration"], "0.002s")
        failed = by_name["subtracts"]
        self.assertEqual(failed["result"], "not ok")
        self.assertEqual(failed["location"]["path"], "/src/math.test.js")
        self.assertEqual(failed["location"]["line"], 9)
        self.assertEqual((failed["data"]["expected"], failed["data"]["actual"]), ("1", "2"))
        self.assertIn("strictly equal", failed["data"]["message"])
        self.assertEqual(by_name["skipped one"]["result"], "ok")
        self.assertEqual(by_name["skipped one"]["data"]["message"], "skip")

    def test_vitest_flat(self):
        entries = run(parsers.Tap13Parser(), VITEST_FLAT)
        self.assertEqual([e["result"] for e in entries], ["ok", "not ok"])
        self.assertEqual(entries[0]["summary"], "src/a.test.ts > group > works")
        self.assertEqual(entries[1]["location"]["symbol"], "fails")
        self.assertEqual(entries[1]["location"]["path"], "/src/a.test.ts")
        self.assertEqual(entries[0]["duration"], "0.001s")
        self.assertIn("expected 1 to be 2", entries[1]["data"]["message"])


class CargoTestCase(unittest.TestCase):
    def test_cargo(self):
        entries = run(parsers.CargoParser(), CARGO)
        by_name = {e["location"]["symbol"]: e for e in entries}
        self.assertEqual(by_name["adds"]["result"], "ok")
        self.assertEqual(by_name["ignored_one"]["data"]["message"], "ignored")
        broken = by_name["breaks"]
        self.assertEqual(broken["result"], "not ok")
        self.assertEqual(broken["group"], "tests")
        self.assertEqual((broken["location"]["path"], broken["location"]["line"]), ("src/lib.rs", 12))
        self.assertEqual((broken["data"]["actual"], broken["data"]["expected"]), ("1", "2"))


class JestTestCase(unittest.TestCase):
    def test_json(self):
        text = "Determining test suites...\n" + json.dumps(JEST)
        entries = run(parsers.JestJsonParser(), text)
        by_name = {e["summary"]: e for e in entries}
        self.assertEqual(by_name["sum adds"]["result"], "ok")
        self.assertEqual(by_name["sum adds"]["group"], "sum")
        self.assertEqual(by_name["sum breaks"]["result"], "not ok")
        self.assertEqual(by_name["sum breaks"]["location"]["line"], 8)
        self.assertEqual(by_name["later"]["data"]["message"], "todo")
        self.assertEqual(by_name["broken.test.js"]["result"], "error")

    def test_garbage(self):
        entries = run(parsers.JestJsonParser(), "{ nope")
        self.assertEqual(entries[0]["result"], "error")
        self.assertEqual(run(parsers.JestJsonParser(), "no report"), [])
