"""Project environment detection: virtual environments (venv, uv,
Conda), the Node version a project asks for and the version manager
folders that have it, mise/asdf's .tool-versions, and the environment
on top of a base one."""
import os
import shutil
import sys
import tempfile
import unittest

from qtedit import environ, project_env

BIN = project_env.BIN


class ProjectEnvTestCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="qtedit-penv-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home = os.path.join(self.root, "home")
        self.project = os.path.join(self.root, "project")
        os.makedirs(os.path.join(self.project, ".git"))
        os.makedirs(self.home)

    def write(self, path, text=""):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path

    def venv(self, folder, version="3.13.1"):
        self.write(os.path.join(folder, "pyvenv.cfg"), f"home = /usr/bin\nversion = {version}\n")
        self.write(os.path.join(folder, BIN, project_env.PYTHON))

    def detect(self, **kwargs):
        return project_env.detect(self.project, home=self.home, env_vars={}, run=False, **kwargs)

    def test_nothing(self):
        result = self.detect()
        self.assertFalse(result)
        self.assertEqual(result.summary(), "")

    def test_venv_and_uv(self):
        self.venv(os.path.join(self.project, ".venv"))
        result = self.detect()
        self.assertEqual(result.paths, [os.path.join(self.project, ".venv", BIN)])
        self.assertEqual(result.variables["VIRTUAL_ENV"], os.path.join(self.project, ".venv"))
        self.assertEqual(result.summary(), "Python 3.13.1 (venv)")
        self.write(os.path.join(self.project, "uv.lock"))
        self.assertEqual(self.detect().summary(), "Python 3.13.1 (uv)")
        env = result.environment({"PATH": os.pathsep.join(["/usr/bin", "/bin"]), "PYTHONHOME": "/x"})
        self.assertEqual(env["PATH"].split(os.pathsep)[0], os.path.join(self.project, ".venv", BIN))
        self.assertNotIn("PYTHONHOME", env)

    def test_not_a_venv(self):
        os.makedirs(os.path.join(self.project, "venv", BIN))  # no pyvenv.cfg
        self.assertFalse(self.detect())

    def test_conda_prefix(self):
        os.makedirs(os.path.join(self.project, "env", "conda-meta"))
        os.makedirs(os.path.join(self.project, "env", BIN))
        result = self.detect()
        self.assertEqual(result.variables["CONDA_PREFIX"], os.path.join(self.project, "env"))
        self.assertIn("Conda", result.summary())

    @unittest.skipIf(sys.platform.startswith("win"), "POSIX version manager layouts")
    def test_node_versions(self):
        nvm = os.path.join(self.home, ".nvm", "versions", "node")
        for version in ("v18.19.0", "v20.10.0", "v20.11.1", "v21.0.0"):
            os.makedirs(os.path.join(nvm, version, "bin"))
        self.write(os.path.join(self.project, ".nvmrc"), "20\n")
        result = self.detect()
        self.assertEqual(result.paths, [os.path.join(nvm, "v20.11.1", "bin")])
        self.assertEqual(result.summary(), "Node 20.11.1 (nvm, .nvmrc)")
        self.write(os.path.join(self.project, ".nvmrc"), "lts/iron\n")
        self.assertEqual(self.detect().paths, [os.path.join(nvm, "v20.11.1", "bin")])
        self.write(os.path.join(self.project, ".nvmrc"), "22.1\n")
        result = self.detect()
        self.assertFalse(result)
        self.assertIn("Node 22.1 from .nvmrc is not installed", [d for _k, d in result.parts])

    @unittest.skipIf(sys.platform.startswith("win"), "POSIX version manager layouts")
    def test_node_from_package_json_and_fnm(self):
        fnm = os.path.join(self.home, ".local", "share", "fnm", "node-versions")
        os.makedirs(os.path.join(fnm, "v22.3.0", "installation", "bin"))
        self.write(os.path.join(self.project, "package.json"), '{"volta": {"node": "22.3.0"}}')
        self.assertEqual(self.detect().summary(), "Node 22.3.0 (fnm, package.json (volta))")
        self.write(os.path.join(self.project, "package.json"), '{"engines": {"node": ">=18"}}')
        self.assertFalse(self.detect())  # a range: nothing to pick

    def test_tool_versions(self):
        self.write(os.path.join(self.project, ".tool-versions"), "golang 1.23.4  # comment\nterraform 1.9.0\n")
        self.write(os.path.join(self.project, "mise.toml"), '[env]\nA = "1"\n\n[tools]\nzig = "0.13.0"\n')
        self.assertEqual(project_env.tool_versions(self.project),
                         {"golang": "1.23.4", "terraform": "1.9.0", "zig": "0.13.0"})
        installs = os.path.join(self.home, ".local", "share", "mise", "installs")
        os.makedirs(os.path.join(installs, "go", "1.23.4", "bin"))
        os.makedirs(os.path.join(installs, "zig", "0.13.0", "bin"))
        result = self.detect()
        self.assertEqual(result.paths, [os.path.join(installs, "go", "1.23.4", "bin"),
                                        os.path.join(installs, "zig", "0.13.0", "bin")])

    def test_project_root(self):
        sub = os.path.join(self.project, "src", "pkg")
        os.makedirs(sub)
        self.assertEqual(project_env.project_root(sub), self.project)

    def test_environ_layer(self):
        self.venv(os.path.join(self.project, ".venv"))
        result = self.detect()
        environ.set_project_environment(result)
        try:
            env = environ.user_environment({}, startup={"PATH": "/usr/bin"})
            self.assertEqual(env["VIRTUAL_ENV"], os.path.join(self.project, ".venv"))
            self.assertTrue(env["PATH"].startswith(os.path.join(self.project, ".venv", BIN)))
        finally:
            environ.set_project_environment(None)
        self.assertNotIn("VIRTUAL_ENV", environ.user_environment({}, startup={"PATH": "/usr/bin"}))


if __name__ == "__main__":
    unittest.main()


class WindowTestCase(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        from qtedit.main_window import MainWindow
        from qtedit.prefs import get_global_prefs
        self.app = QApplication.instance() or QApplication([])
        self.root = tempfile.mkdtemp(prefix="qtedit-penv-")
        self.addCleanup(shutil.rmtree, self.root, True)
        os.makedirs(os.path.join(self.root, "proj", ".git"))
        venv = os.path.join(self.root, "proj", ".venv")
        os.makedirs(os.path.join(venv, BIN))
        with open(os.path.join(venv, "pyvenv.cfg"), "w") as f:
            f.write("version = 3.12.0\n")
        open(os.path.join(venv, BIN, project_env.PYTHON), "w").close()
        self.path = os.path.join(self.root, "proj", "main.py")
        open(self.path, "w").close()
        prefs = get_global_prefs()
        prefs.set("projectEnvironmentEnabled", True)
        self.addCleanup(prefs.delete, "projectEnvironmentEnabled")
        self.addCleanup(environ.set_project_environment, None)
        self.window = MainWindow(restore=False)
        self.addCleanup(lambda: (self.window.close_without_asking(), self.window.deleteLater(),
                                 self.app.processEvents()))

    def wait_for(self, predicate, timeout=10):
        import time
        end = time.monotonic() + timeout
        while time.monotonic() < end and not predicate():
            self.app.processEvents()
            time.sleep(0.01)
        return predicate()

    def test_the_current_file_s_project(self):
        self.window.open_file(self.path)
        self.assertTrue(self.wait_for(lambda: environ.project_environment() is not None))
        env = environ.user_environment()
        self.assertEqual(env["VIRTUAL_ENV"], os.path.join(self.root, "proj", ".venv"))
        self.assertIn("Python 3.12.0 (venv)", self.window.status_bar.currentMessage())
        # Another folder without one: gone again.
        other = os.path.join(self.root, "other.txt")
        open(other, "w").close()
        self.window.open_file(other)
        self.assertTrue(self.wait_for(lambda: environ.project_environment() is None))
