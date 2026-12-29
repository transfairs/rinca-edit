import json
import os
import tempfile
import unittest

from qtedit.unittests import detect


def write(root, name, text=""):
    path = os.path.join(root, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)


class FrameworksTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_none(self):
        self.assertEqual(detect.frameworks(self.root), [])
        self.assertEqual(detect.frameworks(os.path.join(self.root, "missing")), [])

    def test_pytest(self):
        write(self.root, "pyproject.toml", "[tool.pytest.ini_options]\n")
        self.assertEqual(detect.frameworks(self.root), ["pytest3"])

    def test_pytest_from_tests_folder(self):
        write(self.root, "tests/test_x.py")
        self.assertEqual(detect.frameworks(self.root), ["pytest3"])

    def test_node(self):
        write(self.root, "package.json", json.dumps({"devDependencies": {"vitest": "^3"}}))
        self.assertEqual(detect.frameworks(self.root), ["vitest"])
        write(self.root, "package.json", json.dumps({"scripts": {"test": "jest --ci"}}))
        self.assertEqual(detect.frameworks(self.root), ["jest"])
        write(self.root, "package.json", json.dumps({"scripts": {"test": "node --test"}}))
        self.assertEqual(detect.frameworks(self.root), ["node"])
        write(self.root, "package.json", "not json")
        self.assertEqual(detect.frameworks(self.root), [])

    def test_go_rust_deno(self):
        write(self.root, "go.mod", "module x\n")
        write(self.root, "Cargo.toml", "[package]\n")
        write(self.root, "deno.json", "{}")
        self.assertEqual(detect.frameworks(self.root), ["deno", "cargo", "goall"])

    def test_project_folder(self):
        write(self.root, "go.mod", "module x\n")
        write(self.root, "pkg/a/a.go")
        self.assertEqual(detect.find_project_folder(os.path.join(self.root, "pkg", "a", "a.go")), self.root)

    def test_detected_configs(self):
        from qtedit import unittests
        write(self.root, "Cargo.toml", "[package]\n")
        configs = detect.detected_configs(self.root, unittests.HANDLERS)
        self.assertEqual(len(configs), 1)
        config_id, config = configs[0]
        self.assertTrue(config_id.startswith(detect.DETECTED_PREFIX))
        self.assertEqual((config["handler"], config["path"], config["saveTo"]), ("cargo", self.root, "detected"))


PY = """\
import pytest


class TestThing:
    def test_one(self):
        x = 1

        assert x

    def helper(self):
        pass


def test_two():
    pass
"""

JS = """\
describe('outer', () => {
  describe('inner', () => {
    it('does a+b', () => {
      expect(1).toBe(1)
    })
  })
  test("top", () => {})
})
"""

GO = "package x\n\nfunc TestAdd(t *testing.T) {\n\tif 1 != 1 {\n\t}\n}\n\nfunc helper() {\n}\n"

RUST = """\
#[cfg(test)]
mod tests {
    #[test]
    fn adds() {
        assert_eq!(1, 1);
    }
}
"""


class TestAtTestCase(unittest.TestCase):
    def test_pytest(self):
        lines = PY.splitlines()
        self.assertEqual(detect.test_at("pytest3", "tests/test_a.py", lines, 7),
                         ["tests/test_a.py::TestThing::test_one"])
        self.assertEqual(detect.test_at("pytest3", "tests/test_a.py", lines, 6),
                         ["tests/test_a.py::TestThing::test_one"])
        self.assertEqual(detect.test_at("pytest3", "tests/test_a.py", lines, 10),
                         ["tests/test_a.py::TestThing"])
        self.assertEqual(detect.test_at("pytest3", "tests/test_a.py", lines, 14),
                         ["tests/test_a.py::test_two"])
        self.assertEqual(detect.test_at("pytest3", "tests/test_a.py", lines, 0), ["tests/test_a.py"])

    def test_jest(self):
        lines = JS.splitlines()
        self.assertEqual(detect.test_at("jest", "a.test.js", lines, 3),
                         ["a.test.js", "-t", r"^outer inner does a\+b$"])
        self.assertEqual(detect.test_at("vitest", "a.test.js", lines, 6), ["a.test.js", "-t", "^outer top$"])
        self.assertEqual(detect.test_at("vitest", "a.test.js", lines, 1), ["a.test.js", "-t", "^outer inner"])

    def test_go(self):
        lines = GO.splitlines()
        self.assertEqual(detect.test_at("goall", "pkg/x_test.go", lines, 3), ["-run", "^TestAdd$", "./pkg"])
        self.assertEqual(detect.test_at("goall", "x_test.go", lines, 8), ["."])

    def test_cargo(self):
        lines = RUST.splitlines()
        self.assertEqual(detect.test_at("cargo", "src/math.rs", lines, 4), ["adds"])
        self.assertEqual(detect.test_at("cargo", "src/math.rs", lines, 0), ["math"])
        self.assertEqual(detect.test_at("cargo", "tests/api.rs", lines, 0), ["--test", "api"])

    def test_node(self):
        lines = JS.splitlines()
        self.assertEqual(detect.test_at("node", "a.test.js", lines, 3),
                         ["--test-name-pattern", r"does a\+b", "a.test.js"])
        self.assertIsNone(detect.test_at("prove", "t/a.t", ["ok"], 0))
