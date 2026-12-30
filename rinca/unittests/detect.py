"""Test frameworks found in a folder, without a saved configuration:
pytest, Jest, Vitest, node --test, Deno, go test and cargo test, from the
files a project of that kind has. And the test at the caret, as the
arguments that run only it."""

import json
import os
import re

DETECTED_PREFIX = "detected:"
# The frameworks test_at can pick single tests for.
PICKABLE = {"pytest", "pytest3", "jest", "vitest", "node", "deno", "go", "goall", "cargo"}

# Add-on frameworks' detectors: handler id -> callable(folder) -> bool.
ADDON_DETECTORS = {}

PYTEST_MARKERS = ("pytest.ini", "conftest.py", "tox.ini", "setup.cfg", "pyproject.toml")


def _read(path, limit=200000):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def _package_json(folder):
    try:
        with open(os.path.join(folder, "package.json"), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _uses_pytest(folder):
    if os.path.exists(os.path.join(folder, "pytest.ini")) or os.path.exists(os.path.join(folder, "conftest.py")):
        return True
    if "[tool.pytest" in _read(os.path.join(folder, "pyproject.toml")):
        return True
    for name in ("tox.ini", "setup.cfg"):
        if "[pytest]" in _read(os.path.join(folder, name)) or "[tool:pytest]" in _read(os.path.join(folder, name)):
            return True
    if "pytest" in _read(os.path.join(folder, "pyproject.toml")):
        return True
    for name in ("requirements-dev.txt", "requirements_dev.txt", "dev-requirements.txt", "requirements.txt"):
        if re.search(r"^pytest\b", _read(os.path.join(folder, name)), re.MULTILINE):
            return True
    return os.path.isdir(os.path.join(folder, "tests")) and any(
        name.startswith("test_") and name.endswith(".py")
        for name in _listdir(os.path.join(folder, "tests")))


def _listdir(folder):
    try:
        return os.listdir(folder)
    except OSError:
        return []


def _node_runner(folder):
    """"vitest", "jest", "node" or None, from package.json."""
    package = _package_json(folder)
    if package is None:
        return None
    dependencies = {}
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        value = package.get(key)
        if isinstance(value, dict):
            dependencies.update(value)
    scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
    test_script = str(scripts.get("test", ""))
    if "vitest" in dependencies or "vitest" in test_script:
        return "vitest"
    if "jest" in dependencies or re.search(r"\bjest\b", test_script) or "jest" in package:
        return "jest"
    if "node --test" in test_script:
        return "node"
    return None


def frameworks(folder):
    """The handler ids for the folder, the most specific first."""
    found = []
    if not folder or not os.path.isdir(folder):
        return found
    runner = _node_runner(folder)
    if runner:
        found.append(runner)
    if os.path.exists(os.path.join(folder, "deno.json")) or os.path.exists(os.path.join(folder, "deno.jsonc")):
        found.append("deno")
    if os.path.exists(os.path.join(folder, "Cargo.toml")):
        found.append("cargo")
    if os.path.exists(os.path.join(folder, "go.mod")):
        found.append("goall")
    if _uses_pytest(folder):
        found.append("pytest3")
    for handler_id, detector in list(ADDON_DETECTORS.items()):
        try:
            if detector(folder) and handler_id not in found:
                found.insert(0, handler_id)
        except Exception:  # an add-on's bug must not break the list
            pass
    return found


def find_project_folder(path, stop=None):
    """The nearest folder at or above path with a project file, up to
    stop."""
    markers = ("package.json", "deno.json", "deno.jsonc", "Cargo.toml", "go.mod", "pyproject.toml",
               "pytest.ini", "setup.cfg", "tox.ini", "conftest.py", "setup.py")
    current = path if os.path.isdir(path) else os.path.dirname(path)
    stop = os.path.abspath(stop) if stop else None
    while current:
        if any(os.path.exists(os.path.join(current, marker)) for marker in markers):
            # A Cargo or Go workspace member: prefer the workspace root.
            return current
        parent = os.path.dirname(current)
        if parent == current or (stop and os.path.abspath(current) == stop):
            return None
        current = parent
    return None


def detected_configs(folder, handlers):
    """[(id, config)] that are not saved: one per framework found."""
    configs = []
    for handler_id in frameworks(folder):
        handler = handlers.get(handler_id)
        if handler is None:
            continue
        configs.append((DETECTED_PREFIX + handler_id + ":" + folder, {
            "name": f"{handler.label} ({os.path.basename(folder.rstrip(os.sep)) or folder})",
            "handler": handler_id, "path": folder, "saveTo": "detected", "language": handler.language}))
    return configs


# The test at the caret ----------------------------------------------------------

PY_DEF_RX = re.compile(r"^(\s*)(?:async\s+)?def\s+(test\w*)\s*\(")
PY_CLASS_RX = re.compile(r"^(\s*)class\s+(Test\w*|\w+(?:Test|Tests|TestCase))\b")
JS_TEST_RX = re.compile(r"""^\s*(?:it|test|describe)(?:\.(?:only|skip|each\(.*?\)))?\s*\(\s*(['"`])(.*?)\1""")
JS_DESCRIBE_RX = re.compile(r"""^(\s*)describe(?:\.\w+)?\s*\(\s*(['"`])(.*?)\2""")
GO_TEST_RX = re.compile(r"^func\s+(Test\w*|Benchmark\w*|Example\w*|Fuzz\w*)\s*\(")
RUST_FN_RX = re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)\s*\(")
RUST_TEST_ATTR_RX = re.compile(r"^\s*#\[(?:\w+::)*test\b")


def test_at(handler_id, path, lines, line):
    """The arguments that run only the test at line (0-based) of the
    file, or of the whole file when the caret is in no test; None if
    the framework can't do either."""
    relative = path
    line = max(0, min(line, len(lines) - 1)) if lines else 0
    if handler_id in ("pytest", "pytest3"):
        name, classes = None, []
        threshold = _indent_at(lines, line)
        for index in range(line, -1, -1):
            text = lines[index]
            if not text.strip():
                continue
            indent = len(text) - len(text.lstrip())
            if indent >= threshold and index != line:
                continue
            match = PY_DEF_RX.match(text)
            if match and name is None and not classes:
                name, threshold = match.group(2), len(match.group(1))
                continue
            match = PY_CLASS_RX.match(text)
            if match:
                classes.insert(0, match.group(2))
            threshold = min(threshold, indent)
            if indent == 0:
                break
        return ["::".join([relative] + classes + ([name] if name else []))]
    if handler_id in ("jest", "vitest"):
        names, test_name = [], None
        threshold = _indent_at(lines, line) + 1
        for index in range(line, -1, -1):
            text = lines[index]
            if not text.strip():
                continue
            indent = len(text) - len(text.lstrip())
            if indent >= threshold:
                continue
            match = JS_DESCRIBE_RX.match(text)
            if match:
                names.insert(0, match.group(3))
                threshold = indent
                continue
            match = JS_TEST_RX.match(text)
            if match and test_name is None and not names:
                test_name, threshold = match.group(2), indent
        if test_name:
            names.append(test_name)
        args = [relative]
        if names:
            args += ["-t", "^" + " ".join(_js_escape(n) for n in names) + ("$" if test_name else "")]
        return args
    if handler_id in ("node", "deno"):
        args = [relative]
        for index in range(line, -1, -1):
            match = JS_TEST_RX.match(lines[index])
            if match:
                args = (["--test-name-pattern", _js_escape(match.group(2))] if handler_id == "node"
                        else ["--filter", match.group(2)]) + args
                break
        return args
    if handler_id in ("go", "goall"):
        package = "./" + os.path.dirname(relative) if os.path.dirname(relative) else "."
        for index in range(line, -1, -1):
            match = GO_TEST_RX.match(lines[index])
            if match:
                return ["-run", "^" + match.group(1) + "$", package]
            if lines[index].startswith("}") and index != line:
                break
        return [package]
    if handler_id == "cargo":
        for index in range(line, -1, -1):
            match = RUST_FN_RX.match(lines[index])
            if match:
                previous = [lines[i] for i in range(max(0, index - 4), index)]
                if any(RUST_TEST_ATTR_RX.match(text) for text in previous):
                    return [match.group(1)]
                break
        stem = os.path.splitext(os.path.basename(relative))[0]
        if os.path.basename(os.path.dirname(relative)) == "tests":
            return ["--test", stem]
        return [] if stem in ("lib", "main", "mod") else [stem]
    return None


def _js_escape(text):
    """A JavaScript regular expression matching text literally."""
    return re.sub(r"([.*+?^${}()|\[\]\\/])", r"\\\1", text)


def _indent_at(lines, line):
    text = lines[line] if lines else ""
    if not text.strip():
        return 10 ** 6
    return len(text) - len(text.lstrip())
