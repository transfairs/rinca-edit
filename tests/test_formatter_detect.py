"""The Project Formatter: which tool a project formats with, from its
configuration files, the tool in the project before the PATH, the
fallback to the next configuration, and real gofmt/rustfmt runs."""
import os
import shutil
import stat
import sys
import tempfile
import unittest

from qtedit.formatters import detect, service

POSIX = not sys.platform.startswith("win")

# A fake formatter: upper-cases standard input and logs its argv.
FAKE = """#!{python}
import sys, os
with open(os.path.join(os.path.dirname(__file__), "{name}.log"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
sys.stdout.write("{name}:" + sys.stdin.read().upper())
"""


class DetectTestCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="qtedit-fmt-")
        self.addCleanup(shutil.rmtree, self.root, True)
        os.mkdir(os.path.join(self.root, ".git"))
        self.empty_path = os.path.join(self.root, "nobin")
        os.mkdir(self.empty_path)

    def write(self, rel, text=""):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path

    def fake(self, rel_dir, name):
        path = self.write(os.path.join(rel_dir, name), FAKE.format(python=sys.executable, name=name))
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    def detect(self, rel, language=None):
        return detect.detect(os.path.join(self.root, rel), language, env_path=self.empty_path)

    @unittest.skipUnless(POSIX, "shell scripts")
    def test_python(self):
        self.fake(".venv/bin", "ruff")
        self.fake(".venv/bin", "black")
        self.write("app/main.py")
        self.assertIsNone(self.detect("app/main.py"))  # no configuration: not formatted
        self.write("pyproject.toml", "[project]\nname='x'\n\n[tool.black]\nline-length = 100\n")
        self.assertEqual(self.detect("app/main.py").name, "black")
        self.write("app/pyproject.toml", "[tool.ruff.format]\nquote-style='single'\n")
        tool = self.detect("app/main.py")
        self.assertEqual(tool.name, "ruff")
        self.assertEqual(tool.argv[0], os.path.join(self.root, ".venv/bin/ruff"))
        self.assertEqual(tool.argv[1:4], ["format", "--stdin-filename", os.path.join(self.root, "app/main.py")])
        self.assertEqual(tool.cwd, os.path.join(self.root, "app"))

    @unittest.skipUnless(POSIX, "shell scripts")
    def test_web(self):
        self.fake("node_modules/.bin", "prettier")
        self.fake("node_modules/.bin", "biome")
        self.write("src/a.ts")
        self.assertIsNone(self.detect("src/a.ts"))
        self.write("package.json", '{"devDependencies": {"prettier": "^3"}}')
        self.assertEqual(self.detect("src/a.ts").name, "prettier")
        self.write("package.json", '{"devDependencies": {"@biomejs/biome": "^2"}}')
        self.assertEqual(self.detect("src/a.ts").name, "biome")
        self.write(".prettierrc", "{}")
        self.assertEqual(self.detect("src/a.ts").name, "prettier")
        self.assertEqual(self.detect("src/notes.md").name, "prettier")
        self.write("src/biome.json", "{}")  # nearer
        self.assertEqual(self.detect("src/a.ts").name, "biome")
        self.assertEqual(self.detect("src/notes.md").name, "prettier")  # biome doesn't do Markdown
        tool = self.detect("src/a.ts")
        self.assertEqual(tool.argv[1:], ["format", "--stdin-file-path=" + os.path.join(self.root, "src/a.ts")])

    @unittest.skipUnless(POSIX, "shell scripts")
    def test_configured_only_tools(self):
        for name in ("clang-format", "taplo", "stylua"):
            self.fake("bin", name)
        path = os.path.join(self.root, "bin")
        self.write("x.cpp")
        self.assertIsNone(detect.detect(os.path.join(self.root, "x.cpp"), env_path=path))
        self.write(".clang-format", "BasedOnStyle: LLVM\n")
        self.assertEqual(detect.detect(os.path.join(self.root, "x.cpp"), env_path=path).name, "clang-format")
        self.assertIsNone(detect.detect(os.path.join(self.root, "Cargo.toml"), env_path=path))
        self.write("taplo.toml")
        self.assertEqual(detect.detect(os.path.join(self.root, "Cargo.toml"), env_path=path).name, "taplo")
        self.write(".stylua.toml")
        self.assertEqual(detect.detect(os.path.join(self.root, "init.lua"), env_path=path).name, "stylua")

    def test_search_stops_at_the_repository(self):
        self.write("pyproject.toml", "[tool.ruff]\n")
        os.makedirs(os.path.join(self.root, "sub", ".git"))
        self.assertEqual(detect._python_tool(os.path.join(self.root, "sub"), None), (None, None))
        self.assertEqual(detect._python_tool(self.root, None), ("ruff", self.root))

    def test_untitled(self):
        self.write(".prettierrc", "{}")
        self.assertIsNone(detect.detect(None, "TypeScript", stop=self.root, env_path=self.empty_path))
        self.assertIsNone(detect.detect(None, "Text", stop=self.root))
        self.assertIsNone(detect.detect(None, "TypeScript", stop=None))

    @unittest.skipUnless(POSIX, "shell scripts")
    def test_project_formatter_and_fallback(self):
        self.fake(".venv/bin", "ruff")
        self.write("ruff.toml")
        path = self.write("main.py", "x=1\n")
        prefs = dict(service_defaults())
        context = service.FormatterContext(lang="Python3", text="x=1\n", path=path, prefs=prefs)
        formatter = service.formatter_for_context(context)
        self.assertIsInstance(formatter, service.ProjectFormatter)
        formatter.format(context)
        self.assertEqual(context.text, "ruff:X=1\n")
        self.assertIn("format --stdin-filename", open(os.path.join(self.root, ".venv/bin/ruff.log")).read())
        # Without a configuration the next configuration (Python3 Reindent) formats.
        os.remove(os.path.join(self.root, "ruff.toml"))
        context = service.FormatterContext(lang="Python3", text="if 1:\n        x=1\n", path=path, prefs=prefs)
        service.formatter_for_context(context).format(context)
        self.assertEqual(context.text, "if 1:\n    x=1\n")
        # The pref off: the configurations only.
        with open(os.path.join(self.root, "ruff.toml"), "w"):
            pass
        context = service.FormatterContext(lang="Python3", text="x=1\n", path=path,
                                           prefs=dict(prefs, formatter_use_project_tool=False))
        self.assertIsInstance(service.formatter_for_context(context), service.GenericFormatter)
        # Configured explicitly (for Format on Save), with nothing in the
        # project: the language's next configuration, else a clear error.
        os.remove(os.path.join(self.root, "ruff.toml"))
        context = service.FormatterContext(lang="Python3", text="if 1:\n        x=1\n", path=path, prefs=prefs)
        service.ProjectFormatter().format(context)
        self.assertEqual(context.text, "if 1:\n    x=1\n")
        context = service.FormatterContext(lang="Text", text="a", path=self.write("a.txt"), prefs=prefs)
        self.assertIsNone(service.formatter_for_context(context))
        with self.assertRaises(service.FormatterError):
            service.ProjectFormatter().format(context)

    @unittest.skipUnless(POSIX, "shell scripts")
    def test_tool_error(self):
        script = self.write(".venv/bin/ruff", "#!/bin/sh\necho 'error: Failed to parse main.py:1:3' >&2\nexit 2\n")
        os.chmod(script, 0o755)
        self.write("ruff.toml")
        path = self.write("main.py", "x=(\n")
        context = service.FormatterContext(lang="Python3", text="x=(\n", path=path, prefs=service_defaults())
        with self.assertRaises(service.FormatterError) as cm:
            service.ProjectFormatter().format(context)
        self.assertEqual(context.text, "x=(\n")
        self.assertIn("Failed to parse", str(cm.exception))
        self.assertIn("ruff", str(cm.exception))


def service_defaults():
    from qtedit.formatters.defaults import DEFAULT_PREFS
    return dict(DEFAULT_PREFS, indentWidth=4, useTabs=False)


class RealToolsTestCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="qtedit-fmt-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def format(self, name, lang, text):
        path = os.path.join(self.root, name)
        with open(path, "w") as f:
            f.write(text)
        context = service.FormatterContext(lang=lang, text=text, path=path, prefs=service_defaults())
        formatter = service.formatter_for_context(context)
        formatter.format(context)
        return context.text

    @unittest.skipUnless(shutil.which("gofmt"), "needs gofmt")
    def test_gofmt(self):
        self.assertEqual(self.format("m.go", "Go", "package main\nfunc main(){\nx:=1\n_=x}\n"),
                         "package main\n\nfunc main() {\n\tx := 1\n\t_ = x\n}\n")

    @unittest.skipUnless(shutil.which("rustfmt"), "needs rustfmt")
    def test_rustfmt(self):
        with open(os.path.join(self.root, "Cargo.toml"), "w") as f:
            f.write('[package]\nname = "x"\nedition = "2021"\n')
        self.assertEqual(self.format("main.rs", "Rust", "fn main(){let x=1;println!(\"{}\",x);}\n"),
                         'fn main() {\n    let x = 1;\n    println!("{}", x);\n}\n')


if __name__ == "__main__":
    unittest.main()
