"""The project's own toolchain: a Python virtual environment (.venv,
venv, uv, Poetry, Pipenv, Conda's environment.yml with a local env), the
Node version it asks for (.nvmrc, .node-version, package.json's
volta/engines, managed by nvm, fnm, Volta or n), and mise/asdf's
.tool-versions and mise.toml. Found by looking at files, never by
running the project's code; version managers are asked only through
their install folders (and `mise where`, `poetry env info -p` when the
folders don't say).

The result is a ProjectEnvironment: folders to put in front of PATH and
variables (VIRTUAL_ENV ...), which environ.set_project_environment
applies to every process Rinca Edit starts: linters, formatters, language
servers, the terminal, Run Command.
"""
import json
import os
import re
import subprocess
import sys
import threading

from PySide6.QtCore import QObject, Signal

WINDOWS = sys.platform.startswith("win")
BIN = "Scripts" if WINDOWS else "bin"
PYTHON = "python.exe" if WINDOWS else "python"
ROOT_MARKERS = (".git", ".hg", ".svn", ".jj")


class ProjectEnvironment:
    def __init__(self, root):
        self.root = root
        self.paths = []      # folders for the front of PATH, in order
        self.variables = {}  # VIRTUAL_ENV ...
        self.parts = []      # (kind, description) for the status bar and the log
        self.unset = set()   # variables to remove (PYTHONHOME)

    def add(self, kind, description, paths=(), variables=None):
        for path in paths:
            if path and os.path.isdir(path) and path not in self.paths:
                self.paths.append(path)
        self.variables.update(variables or {})
        self.parts.append((kind, description))

    def __bool__(self):
        return bool(self.paths or self.variables)

    def summary(self):
        return ", ".join(description for _kind, description in self.parts)

    def environment(self, base):
        """The base environment (a dict) with this one on top."""
        env = dict(base)
        for name in self.unset:
            env.pop(name, None)
        env.update(self.variables)
        path = [p for p in env.get("PATH", "").split(os.pathsep) if p]
        env["PATH"] = os.pathsep.join(self.paths + [p for p in path if p not in self.paths])
        return env

    def __repr__(self):
        return f"<ProjectEnvironment {self.root!r} {self.summary()!r}>"


def _read(path, limit=1 << 20):
    try:
        with open(path, "rb") as f:
            return f.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


def _run(argv, cwd, timeout=5):
    """A version manager's answer (stdout stripped), or "" when it isn't
    there or fails."""
    try:
        result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                                stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def find_up(folder, names, stop=None):
    folder = os.path.abspath(folder)
    while True:
        for name in names:
            path = os.path.join(folder, name)
            if os.path.exists(path):
                return path
        if folder == stop or any(os.path.exists(os.path.join(folder, m)) for m in ROOT_MARKERS):
            return None
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent


# Python -----------------------------------------------------------------------------

def is_venv(folder):
    return (os.path.isfile(os.path.join(folder, "pyvenv.cfg"))
            and os.path.isfile(os.path.join(folder, BIN, PYTHON)))


def _venv_version(folder):
    match = re.search(r"^\s*(?:version|version_info)\s*=\s*([\d.]+)", _read(os.path.join(folder, "pyvenv.cfg")), re.M)
    return match.group(1) if match else ""


def _poetry_venv(root, run):
    """Poetry's environment outside the project (virtualenvs.in-project
    false), as `poetry env info -p` tells it."""
    if not run:
        return None
    path = _run(["poetry", "env", "info", "-p"], root)
    return path if path and is_venv(path) else None


def _pipenv_venv(root, run):
    if not run:
        return None
    path = _run(["pipenv", "--venv"], root)
    return path if path and is_venv(path) else None


def python_environment(root, env_vars=None, run=True):
    """(folder, kind) of the project's virtual environment, or (None, None)."""
    env_vars = os.environ if env_vars is None else env_vars
    for name in (".venv", "venv", ".env", "env", ".virtualenv"):
        folder = os.path.join(root, name)
        if is_venv(folder):
            kind = "uv" if os.path.isfile(os.path.join(root, "uv.lock")) else "venv"
            return folder, kind
    pyproject = _read(os.path.join(root, "pyproject.toml"))
    # uv with UV_PROJECT_ENVIRONMENT set elsewhere.
    if os.path.isfile(os.path.join(root, "uv.lock")) and env_vars.get("UV_PROJECT_ENVIRONMENT"):
        folder = os.path.join(root, env_vars["UV_PROJECT_ENVIRONMENT"])
        if is_venv(folder):
            return folder, "uv"
    if os.path.isfile(os.path.join(root, "poetry.lock")) or re.search(r"^\[tool\.poetry\]", pyproject, re.M):
        folder = _poetry_venv(root, run)
        if folder:
            return folder, "Poetry"
    if os.path.isfile(os.path.join(root, "Pipfile")):
        folder = _pipenv_venv(root, run)
        if folder:
            return folder, "Pipenv"
    # Conda: a local prefix (conda create -p ./env).
    for name in ("env", ".conda", "conda-env"):
        folder = os.path.join(root, name)
        if os.path.isdir(os.path.join(folder, "conda-meta")):
            return folder, "Conda"
    return None, None


# Node -------------------------------------------------------------------------------

def node_version_wanted(root):
    """(version, source) the project asks for: .nvmrc, .node-version,
    package.json's volta.node or engines.node (only an exact one)."""
    for name in (".nvmrc", ".node-version"):
        text = _read(os.path.join(root, name)).strip()
        if text:
            return text.splitlines()[0].strip().lstrip("v"), name
    try:
        package = json.loads(_read(os.path.join(root, "package.json")) or "{}")
    except ValueError:
        package = {}
    if isinstance(package, dict):
        volta = (package.get("volta") or {}).get("node") if isinstance(package.get("volta"), dict) else None
        if volta:
            return str(volta).lstrip("v"), "package.json (volta)"
        engines = package.get("engines") if isinstance(package.get("engines"), dict) else {}
        wanted = str(engines.get("node") or "").strip()
        if re.fullmatch(r"v?\d+(\.\d+){0,2}", wanted):
            return wanted.lstrip("v"), "package.json (engines)"
    return None, None


def _version_key(name):
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-]", name.lstrip("v")))


def _match(installed, wanted):
    """The newest installed version (folder names like v20.11.0) that
    matches a wanted one like 20, 20.11, 20.11.0, lts/*, node."""
    wanted = wanted.strip()
    if wanted in ("node", "latest", "current", "stable") or wanted.startswith("lts"):
        # lts/<name> can't be told from folder names: the newest even major.
        candidates = installed if not wanted.startswith("lts") else [
            v for v in installed if _version_key(v)[0] % 2 == 0]
    else:
        parts = wanted.split(".")
        candidates = [v for v in installed if v.lstrip("v").split(".")[:len(parts)] == parts]
    return max(candidates, key=_version_key) if candidates else None


def node_install_dirs(home=None, env_vars=None):
    """(manager, folder with one subfolder per version, bin below a version)."""
    env_vars = os.environ if env_vars is None else env_vars
    home = home or os.path.expanduser("~")
    nvm = env_vars.get("NVM_DIR") or os.path.join(home, ".nvm")
    data_home = env_vars.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    fnm = env_vars.get("FNM_DIR") or os.path.join(data_home, "fnm")
    volta = env_vars.get("VOLTA_HOME") or os.path.join(home, ".volta")
    n_prefix = env_vars.get("N_PREFIX") or "/usr/local"
    mise = os.path.join(env_vars.get("MISE_DATA_DIR") or os.path.join(home, ".local", "share", "mise"),
                        "installs", "node")
    asdf = os.path.join(env_vars.get("ASDF_DATA_DIR") or os.path.join(home, ".asdf"), "installs", "nodejs")
    if WINDOWS:
        return [("nvm", env_vars.get("NVM_HOME", ""), ""), ("fnm", os.path.join(fnm, "node-versions"), "installation"),
                ("Volta", os.path.join(volta, "tools", "image", "node"), "")]
    return [("nvm", os.path.join(nvm, "versions", "node"), "bin"),
            ("fnm", os.path.join(fnm, "node-versions"), os.path.join("installation", "bin")),
            ("Volta", os.path.join(volta, "tools", "image", "node"), "bin"),
            ("mise", mise, "bin"), ("asdf", asdf, "bin"),
            ("n", os.path.join(n_prefix, "n", "versions", "node"), "bin")]


def node_environment(root, home=None, env_vars=None):
    """(bin folder, version, manager, source) of the Node the project
    asks for, when a version manager has it installed."""
    wanted, source = node_version_wanted(root)
    if not wanted:
        return None, None, None, None
    for manager, folder, bin_sub in node_install_dirs(home, env_vars):
        try:
            installed = [name for name in os.listdir(folder)
                         if re.match(r"v?\d", name)] if folder else []
        except OSError:
            continue
        version = _match(installed, wanted)
        if version:
            path = os.path.join(folder, version, bin_sub) if bin_sub else os.path.join(folder, version)
            if os.path.isdir(path):
                return path, version.lstrip("v"), manager, source
    return None, wanted, None, source


# mise / asdf ------------------------------------------------------------------------

def tool_versions(root):
    """{tool: version} from .tool-versions and mise.toml / .mise.toml's [tools]."""
    result = {}
    for line in _read(os.path.join(root, ".tool-versions")).splitlines():
        line = line.split("#", 1)[0].split()
        if len(line) >= 2:
            result[line[0]] = line[1]
    for name in ("mise.toml", ".mise.toml", os.path.join(".config", "mise.toml"), os.path.join(".mise", "config.toml")):
        text = _read(os.path.join(root, name))
        match = re.search(r"^\[tools\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S)
        if match:
            for key, value in re.findall(r'^\s*"?([\w\-:/@.]+)"?\s*=\s*"([^"]+)"', match.group(1), re.M):
                result[key] = value
    return result


def mise_paths(root, home=None, env_vars=None, run=True):
    """The bin folders of the tools mise or asdf installed for the project."""
    env_vars = os.environ if env_vars is None else env_vars
    home = home or os.path.expanduser("~")
    tools = tool_versions(root)
    paths = []
    data_dirs = [os.path.join(env_vars.get("MISE_DATA_DIR") or os.path.join(home, ".local", "share", "mise"),
                              "installs"),
                 os.path.join(env_vars.get("ASDF_DATA_DIR") or os.path.join(home, ".asdf"), "installs")]
    aliases = {"node": ("node", "nodejs"), "nodejs": ("nodejs", "node"), "python": ("python",),
               "golang": ("golang", "go"), "go": ("go", "golang")}
    for tool, version in tools.items():
        found = None
        for data in data_dirs:
            for name in aliases.get(tool, (tool,)):
                folder = os.path.join(data, name)
                try:
                    installed = os.listdir(folder)
                except OSError:
                    continue
                match = version if version in installed else _match(installed, version)
                if match:
                    found = os.path.join(folder, match, "bin")
                    if tool in ("go", "golang") and not os.path.isdir(found):
                        found = os.path.join(folder, match, "go", "bin")
                    break
            if found:
                break
        if not found and run and tool and version:
            where = _run(["mise", "where", f"{tool}@{version}"], root)
            if where:
                found = os.path.join(where, "bin")
        if found and os.path.isdir(found):
            paths.append((tool, version, found))
    return paths


# Together ---------------------------------------------------------------------------

def project_root(folder):
    """The repository root (or the folder) a file's folder belongs to."""
    folder = os.path.abspath(folder)
    current = folder
    while True:
        if any(os.path.exists(os.path.join(current, m)) for m in ROOT_MARKERS):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return folder
        current = parent


def detect(root, home=None, env_vars=None, run=True):
    """The ProjectEnvironment of a project folder (empty when it has none)."""
    result = ProjectEnvironment(root)
    if not root or not os.path.isdir(root):
        return result
    env_vars = os.environ if env_vars is None else env_vars
    venv, kind = python_environment(root, env_vars, run)
    if venv:
        version = _venv_version(venv)
        label = f"Python {version} ({kind})" if version else f"Python ({kind})"
        result.add("python", label, [os.path.join(venv, BIN)], {"VIRTUAL_ENV": venv})
        result.unset.add("PYTHONHOME")
        if kind == "Conda":
            result.variables["CONDA_PREFIX"] = venv
    node_bin, node_version, manager, source = node_environment(root, home, env_vars)
    if node_bin:
        result.add("node", f"Node {node_version} ({manager}, {source})", [node_bin])
    elif node_version:
        result.parts.append(("node-missing", f"Node {node_version} from {source} is not installed"))
    for tool, version, path in mise_paths(root, home, env_vars, run):
        if tool in ("node", "nodejs") and node_bin:
            continue
        if tool == "python" and venv:
            continue
        result.add(tool, f"{tool} {version} (mise/asdf)", [path])
    local_bins = [os.path.join(root, "node_modules", ".bin")]
    if os.path.isdir(local_bins[0]):
        result.add("node_modules", "node_modules/.bin", local_bins)
    return result


# The window's side --------------------------------------------------------------------

class Watcher(QObject):
    """Detects the environment of the folder the window works in (on a
    thread: Poetry and mise may be asked) and applies it to environ;
    changed(ProjectEnvironment or None) after a change."""

    changed = Signal(object)
    _detected = Signal(object, object)

    def __init__(self, parent=None, enabled=lambda: True):
        super().__init__(parent)
        self.enabled = enabled
        self.folder = None
        self.current = None
        self._generation = 0
        self._detected.connect(self._apply)

    def update(self, folder):
        if not self.enabled():
            folder = None
        if folder == self.folder:
            return
        self.folder = folder
        self._generation += 1
        generation = self._generation
        if not folder:
            self._apply(generation, None)
            return

        def run():
            try:
                result = detect(folder)
            except Exception:  # noqa: BLE001 - a broken config file must not break the window
                result = None
            try:
                self._detected.emit(generation, result)
            except RuntimeError:  # the window is gone
                pass
        threading.Thread(target=run, name="project-env", daemon=True).start()

    def _apply(self, generation, result):
        if generation != self._generation:
            return
        from rinca import environ
        result = result or None
        old = self.current
        self.current = result
        environ.set_project_environment(result)
        if (old.summary() if old else "") != (result.summary() if result else "") or \
                (old.paths if old else []) != (result.paths if result else []):
            self.changed.emit(result)
