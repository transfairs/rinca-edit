"""The project's own formatter: which tool a file's project formats with,
found from its configuration files (pyproject.toml's [tool.ruff], a
.prettierrc, a biome.json, a .clang-format ...), and the command line
that runs it on standard input.

Tools that are their language's standard (gofmt, rustfmt, zig fmt,
terraform fmt) format without a configuration file; opinionated ones
(ruff, black, prettier, biome, clang-format, taplo, stylua) only where
the project chose them, so a file is never reformatted by a tool its
project doesn't use. A tool in the project (node_modules/.bin, .venv)
comes before one on the PATH.
"""
import json
import os
import re
import shutil
import sys

WINDOWS = sys.platform.startswith("win")

# Where the search for configuration files stops going up.
ROOT_MARKERS = (".git", ".hg", ".svn", ".jj")

PRETTIER_CONFIGS = (".prettierrc", ".prettierrc.json", ".prettierrc.json5", ".prettierrc.yaml", ".prettierrc.yml",
                    ".prettierrc.toml", ".prettierrc.js", ".prettierrc.cjs", ".prettierrc.mjs", ".prettierrc.ts",
                    "prettier.config.js", "prettier.config.cjs", "prettier.config.mjs", "prettier.config.ts")
BIOME_CONFIGS = ("biome.json", "biome.jsonc")
DPRINT_CONFIGS = ("dprint.json", ".dprint.json", "dprint.jsonc", ".dprint.jsonc")

PYTHON_EXTS = {".py", ".pyi", ".pyw"}
PRETTIER_EXTS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".json", ".jsonc", ".json5",
                 ".css", ".scss", ".less", ".html", ".htm", ".vue", ".svelte", ".astro", ".yaml", ".yml",
                 ".md", ".markdown", ".mdx", ".graphql", ".gql", ".hbs", ".handlebars"}
BIOME_EXTS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".json", ".jsonc", ".css",
              ".graphql", ".gql", ".html", ".vue", ".svelte", ".astro"}
CLANG_EXTS = {".c", ".h", ".cc", ".cpp", ".cxx", ".c++", ".hh", ".hpp", ".hxx", ".h++", ".m", ".mm",
              ".proto", ".cu", ".cuh"}
SHELL_EXTS = {".sh", ".bash", ".zsh", ".ksh", ".bats"}

# Languages whose files (untitled ones too) the detection looks at, by
# the extension it assumes for the language.
LANGUAGE_EXTS = {"Python": ".py", "Python3": ".py", "JavaScript": ".js", "Node.js": ".js", "JSX": ".jsx",
                 "TypeScript": ".ts", "TSX": ".tsx", "JSON": ".json", "CSS": ".css", "SCSS": ".scss",
                 "Less": ".less", "HTML": ".html", "HTML5": ".html", "YAML": ".yaml", "Markdown": ".md",
                 "Vue": ".vue", "Svelte": ".svelte", "GraphQL": ".graphql", "Go": ".go", "Rust": ".rs",
                 "C": ".c", "C++": ".cpp", "Objective-C": ".m", "Bash": ".sh", "TOML": ".toml",
                 "Lua": ".lua", "Zig": ".zig", "Terraform": ".tf", "Dart": ".dart", "Elixir": ".ex",
                 "Nix": ".nix", "Kotlin": ".kt", "Swift": ".swift"}


class Tool:
    """A detected formatter: its name, its argv (the file name already
    in), the folder it runs in, and whether it formats a selection."""

    def __init__(self, name, argv, cwd=None):
        self.name = name
        self.argv = argv
        self.cwd = cwd

    def __repr__(self):
        return f"<Tool {self.name} {self.argv!r}>"


def _parents(folder, stop=None):
    """The folder and the ones above it, up to the repository root (the
    first with a ROOT_MARKER), the stop folder or the file system root."""
    folder = os.path.abspath(folder)
    stop = os.path.abspath(stop) if stop else None
    while True:
        yield folder
        if folder == stop or any(os.path.exists(os.path.join(folder, m)) for m in ROOT_MARKERS):
            return
        parent = os.path.dirname(folder)
        if parent == folder:
            return
        folder = parent


def find_up(folder, names, stop=None):
    """The first of the names found going up from the folder."""
    for parent in _parents(folder, stop):
        for name in names:
            path = os.path.join(parent, name)
            if os.path.exists(path):
                return path
    return None


def _read(path, limit=1 << 20):
    try:
        with open(path, "rb") as f:
            return f.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


def _toml_table(text, table):
    """Whether a TOML text has the table ([tool.ruff], [tool.ruff.format] ...)."""
    return re.search(r"^\s*\[\s*" + re.escape(table) + r"(\s*\]|\.)", text, re.M) is not None


def _package_json(folder, stop=None):
    """(path, data) of the nearest package.json."""
    path = find_up(folder, ("package.json",), stop)
    if not path:
        return None, {}
    try:
        data = json.loads(_read(path))
    except ValueError:
        data = {}
    return path, data if isinstance(data, dict) else {}


def _has_dependency(package, name):
    return any(name in (package.get(key) or {}) for key in ("dependencies", "devDependencies", "peerDependencies"))


def executable(name, folder=None, stop=None, path=None):
    """The tool: in the project (node_modules/.bin, .venv/bin, venv/bin
    going up from the folder), then on the PATH."""
    suffixes = (".cmd", ".exe", "") if WINDOWS else ("",)
    if folder:
        bins = ("node_modules/.bin", ".venv/Scripts" if WINDOWS else ".venv/bin",
                "venv/Scripts" if WINDOWS else "venv/bin")
        for parent in _parents(folder, stop):
            for sub in bins:
                for suffix in suffixes:
                    candidate = os.path.join(parent, sub, name + suffix)
                    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                        return candidate
    return shutil.which(name, path=path)


def _python_tool(folder, stop):
    """("ruff" | "black", config folder): the nearest folder going up
    that configures either (a pyproject.toml without them doesn't stop
    the search: a monorepo's root may configure ruff)."""
    for parent in _parents(folder, stop):
        if any(os.path.isfile(os.path.join(parent, n)) for n in ("ruff.toml", ".ruff.toml")):
            return "ruff", parent
        pyproject = os.path.join(parent, "pyproject.toml")
        if os.path.isfile(pyproject):
            text = _read(pyproject)
            if _toml_table(text, "tool.ruff"):
                return "ruff", parent
            if _toml_table(text, "tool.black"):
                return "black", parent
    return None, None


def _web_tool(folder, ext, stop):
    """("biome" | "prettier" | "dprint", config folder) for a web file."""
    biome = find_up(folder, BIOME_CONFIGS, stop)
    prettier = find_up(folder, PRETTIER_CONFIGS, stop)
    package_path, package = _package_json(folder, stop)
    candidates = []
    if biome and ext in BIOME_EXTS:
        candidates.append((len(biome), "biome", os.path.dirname(biome)))
    if prettier and ext in PRETTIER_EXTS:
        candidates.append((len(prettier), "prettier", os.path.dirname(prettier)))
    if package_path:
        if "prettier" in package and ext in PRETTIER_EXTS:
            candidates.append((len(package_path), "prettier", os.path.dirname(package_path)))
        elif not candidates:
            if _has_dependency(package, "@biomejs/biome") and ext in BIOME_EXTS:
                candidates.append((len(package_path), "biome", os.path.dirname(package_path)))
            elif _has_dependency(package, "prettier") and ext in PRETTIER_EXTS:
                candidates.append((len(package_path), "prettier", os.path.dirname(package_path)))
    if not candidates:
        dprint = find_up(folder, DPRINT_CONFIGS, stop)
        if dprint:
            return "dprint", os.path.dirname(dprint)
        return None, None
    # The nearest configuration wins.
    _length, name, where = max(candidates)
    return name, where


def _rust_edition(folder, stop):
    cargo = find_up(folder, ("Cargo.toml",), stop)
    match = re.search(r'^\s*edition\s*=\s*"(\d{4})"', _read(cargo), re.M) if cargo else None
    return match.group(1) if match else "2021"


def detect(path, language=None, stop=None, env_path=None):
    """The Tool that formats the file in its project, or None. path may
    be None (an untitled buffer): the language's extension and the
    current folder (stop) stand in."""
    if path:
        folder = os.path.dirname(os.path.abspath(path))
        file_name = os.path.abspath(path)
        ext = os.path.splitext(path)[1].lower()
        base = os.path.basename(path)
    else:
        folder = os.path.abspath(stop) if stop else None
        ext = LANGUAGE_EXTS.get(language or "", "")
        base = "untitled" + ext
        file_name = os.path.join(folder, base) if folder else base
    if not ext and language in LANGUAGE_EXTS:
        ext = LANGUAGE_EXTS[language]
    if not folder or not os.path.isdir(folder):
        return None

    def tool(name, argv_after, cwd=None, exe=None):
        program = executable(exe or name, folder, stop, env_path)
        if not program:
            return None
        return Tool(name, [program] + argv_after, cwd or folder)

    if ext in PYTHON_EXTS:
        name, where = _python_tool(folder, stop)
        if name == "ruff":
            return tool("ruff", ["format", "--stdin-filename", file_name, "-"], where)
        if name == "black":
            return tool("black", ["-q", "--stdin-filename", file_name, "-"], where)
        return None
    if ext in PRETTIER_EXTS or ext in BIOME_EXTS:
        name, where = _web_tool(folder, ext, stop)
        if name == "biome":
            return tool("biome", ["format", f"--stdin-file-path={file_name}"], where)
        if name == "prettier":
            return tool("prettier", ["--stdin-filepath", file_name], where)
        if name == "dprint":
            return tool("dprint", ["fmt", "--stdin", file_name], where)
        return None
    if ext == ".go":
        return tool("gofmt", [])
    if ext == ".rs":
        return tool("rustfmt", ["--emit", "stdout", "--edition", _rust_edition(folder, stop)])
    if ext == ".zig":
        return tool("zig", ["fmt", "--stdin"])
    if ext in (".tf", ".tfvars"):
        return tool("terraform", ["fmt", "-"]) or tool("tofu", ["fmt", "-"])
    if ext == ".dart":
        return tool("dart", ["format", "--output", "show"])
    if ext in CLANG_EXTS:
        config = find_up(folder, (".clang-format", "_clang-format"), stop)
        return tool("clang-format", [f"--assume-filename={file_name}"], os.path.dirname(config)) if config else None
    if ext in SHELL_EXTS or (not ext and language == "Bash"):
        return tool("shfmt", ["--filename", file_name, "-"])
    if ext == ".toml":
        config = find_up(folder, ("taplo.toml", ".taplo.toml"), stop)
        return tool("taplo", ["fmt", "--stdin-filepath", file_name, "-"], os.path.dirname(config)) if config else None
    if ext == ".lua":
        config = find_up(folder, ("stylua.toml", ".stylua.toml"), stop)
        return tool("stylua", ["--stdin-filepath", file_name, "-"], os.path.dirname(config)) if config else None
    if ext == ".nix":
        return tool("nixfmt", [])
    if ext in (".ex", ".exs", ".heex"):
        if find_up(folder, (".formatter.exs",), stop):
            return tool("mix", ["format", "--stdin-filename", file_name, "-"])
        return None
    return None
