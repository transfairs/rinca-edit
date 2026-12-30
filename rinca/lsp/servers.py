"""Which language server serves which file.

Each ServerSpec names the commands that can start the server (the first
one found wins), the languages and file extensions it serves, the LSP
language id per language, and the files that mark a project's root.
Executables are looked up on PATH, in the project's node_modules/.bin
and virtualenv, and in Rinca Edit's own Python environment.

The pref "lsp_servers" (a list of dicts) adds servers or overrides those
here by id; "lsp_disabled_servers" lists ids not to use.
"""
import os
import shutil
import sys
from dataclasses import dataclass, field

PREF_ENABLED = "lsp_enabled"
PREF_SERVERS = "lsp_servers"
PREF_DISABLED = "lsp_disabled_servers"
PREF_SETTINGS = "lsp_settings"  # {server id: settings}


@dataclass
class ServerSpec:
    id: str
    name: str
    commands: list  # [[argv...], ...]
    languages: dict = field(default_factory=dict)  # Rinca Edit language -> LSP languageId
    extensions: dict = field(default_factory=dict)  # ".ext" -> LSP languageId
    root_markers: list = field(default_factory=list)
    install_hint: str = ""
    initialization_options: dict = None
    settings: dict = None
    env: dict = None

    def language_id(self, language, path):
        if language in self.languages:
            return self.languages[language]
        ext = os.path.splitext(path or "")[1].lower()
        return self.extensions.get(ext)

    def serves(self, language, path):
        return self.language_id(language, path) is not None

    @classmethod
    def from_dict(cls, data):
        commands = data.get("commands") or ([data["command"]] if data.get("command") else [])
        commands = [c.split() if isinstance(c, str) else list(c) for c in commands]
        return cls(id=data["id"], name=data.get("name") or data["id"], commands=commands,
                   languages=dict(data.get("languages") or {}), extensions={
                       (e if e.startswith(".") else "." + e).lower(): v
                       for e, v in (data.get("extensions") or {}).items()},
                   root_markers=list(data.get("root_markers") or []),
                   install_hint=data.get("install_hint", ""),
                   initialization_options=data.get("initialization_options"),
                   settings=data.get("settings"), env=data.get("env"))

    def to_dict(self):
        return {"id": self.id, "name": self.name, "commands": [list(c) for c in self.commands],
                "languages": dict(self.languages), "extensions": dict(self.extensions),
                "root_markers": list(self.root_markers), "install_hint": self.install_hint,
                **({"initialization_options": self.initialization_options} if self.initialization_options else {}),
                **({"settings": self.settings} if self.settings else {})}


PY = {"Python": "python", "Python3": "python"}
PY_ROOTS = ["pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "pyrightconfig.json",
            ".git"]
JS = {"JavaScript": "javascript", "Node.js": "javascript", "TypeScript": "typescript", "JSX": "javascriptreact"}
JS_EXT = {".ts": "typescript", ".tsx": "typescriptreact", ".jsx": "javascriptreact", ".mjs": "javascript",
          ".cjs": "javascript", ".mts": "typescript", ".cts": "typescript"}

DEFAULT_SERVERS = [
    ServerSpec("basedpyright", "basedpyright", [["basedpyright-langserver", "--stdio"]], PY,
               {".py": "python", ".pyi": "python"}, PY_ROOTS, "pip install basedpyright"),
    ServerSpec("pyright", "Pyright", [["pyright-langserver", "--stdio"]], PY,
               {".py": "python", ".pyi": "python"}, PY_ROOTS, "pip install pyright (or npm install -g pyright)"),
    ServerSpec("pylsp", "python-lsp-server", [["pylsp"]], PY, {".py": "python"}, PY_ROOTS,
               "pip install python-lsp-server"),
    ServerSpec("jedi", "jedi-language-server", [["jedi-language-server"]], PY, {".py": "python"}, PY_ROOTS,
               "pip install jedi-language-server"),
    ServerSpec("typescript", "TypeScript", [["typescript-language-server", "--stdio"]], JS, JS_EXT,
               ["tsconfig.json", "jsconfig.json", "package.json", ".git"],
               "npm install -g typescript typescript-language-server"),
    ServerSpec("gopls", "gopls", [["gopls"]], {"Go": "go"}, {".go": "go"}, ["go.work", "go.mod", ".git"],
               "go install golang.org/x/tools/gopls@latest"),
    ServerSpec("rust-analyzer", "rust-analyzer", [["rust-analyzer"]], {"Rust": "rust"}, {".rs": "rust"},
               ["Cargo.toml", ".git"], "rustup component add rust-analyzer"),
    ServerSpec("clangd", "clangd", [["clangd"]], {"C": "c", "C++": "cpp"},
               {".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp",
                ".m": "objective-c", ".mm": "objective-cpp"},
               ["compile_commands.json", "compile_flags.txt", ".clangd", ".git"], "apt install clangd"),
    ServerSpec("bash", "bash-language-server", [["bash-language-server", "start"]],
               {"Bash": "shellscript", "Bourne shell": "shellscript"},
               {".sh": "shellscript", ".bash": "shellscript"}, [".git"],
               "npm install -g bash-language-server"),
    ServerSpec("html", "HTML", [["vscode-html-language-server", "--stdio"]], {"HTML": "html", "HTML5": "html"},
               {".html": "html", ".htm": "html"}, ["package.json", ".git"],
               "npm install -g vscode-langservers-extracted",
               initialization_options={"provideFormatter": True}),
    ServerSpec("css", "CSS", [["vscode-css-language-server", "--stdio"]],
               {"CSS": "css", "SCSS": "scss", "Less": "less"}, {".css": "css", ".scss": "scss", ".less": "less"},
               ["package.json", ".git"], "npm install -g vscode-langservers-extracted",
               initialization_options={"provideFormatter": True}),
    ServerSpec("json", "JSON", [["vscode-json-language-server", "--stdio"]], {"JSON": "json"},
               {".json": "json", ".jsonc": "jsonc"}, ["package.json", ".git"],
               "npm install -g vscode-langservers-extracted",
               initialization_options={"provideFormatter": True}),
    ServerSpec("yaml", "YAML", [["yaml-language-server", "--stdio"]], {"YAML": "yaml"},
               {".yaml": "yaml", ".yml": "yaml"}, [".git"], "npm install -g yaml-language-server"),
    ServerSpec("taplo", "Taplo (TOML)", [["taplo", "lsp", "stdio"]], {"TOML": "toml"}, {".toml": "toml"},
               [".git"], "cargo install taplo-cli --features lsp"),
    ServerSpec("lua", "lua-language-server", [["lua-language-server"]], {"Lua": "lua"}, {".lua": "lua"},
               [".luarc.json", ".git"], "see github.com/LuaLS/lua-language-server"),
    ServerSpec("intelephense", "Intelephense", [["intelephense", "--stdio"]], {"PHP": "php"}, {".php": "php"},
               ["composer.json", ".git"], "npm install -g intelephense"),
    ServerSpec("ruby-lsp", "Ruby LSP", [["ruby-lsp"], ["solargraph", "stdio"]], {"Ruby": "ruby"},
               {".rb": "ruby", ".rake": "ruby"}, ["Gemfile", ".git"], "gem install ruby-lsp"),
    ServerSpec("perlnavigator", "Perl Navigator", [["perlnavigator", "--stdio"]], {"Perl": "perl"},
               {".pl": "perl", ".pm": "perl", ".t": "perl"}, [".git"], "npm install -g perlnavigator-server"),
    ServerSpec("jdtls", "Eclipse JDT LS", [["jdtls"]], {"Java": "java"}, {".java": "java"},
               ["pom.xml", "build.gradle", "build.gradle.kts", ".git"], "see github.com/eclipse-jdtls"),
    ServerSpec("kotlin", "Kotlin", [["kotlin-language-server"]], {"Kotlin": "kotlin"},
               {".kt": "kotlin", ".kts": "kotlin"}, ["build.gradle.kts", "build.gradle", ".git"],
               "see github.com/fwcd/kotlin-language-server"),
    ServerSpec("csharp", "C#", [["csharp-ls"], ["OmniSharp", "-lsp"]], {"C#": "csharp"}, {".cs": "csharp"},
               ["*.sln", "*.csproj", ".git"], "dotnet tool install -g csharp-ls"),
    ServerSpec("zls", "zls", [["zls"]], {"Zig": "zig"}, {".zig": "zig"}, ["build.zig", ".git"],
               "see github.com/zigtools/zls"),
    ServerSpec("nil", "nil (Nix)", [["nil"], ["nixd"]], {"Nix": "nix"}, {".nix": "nix"},
               ["flake.nix", ".git"], "nix profile install nixpkgs#nil"),
    ServerSpec("docker", "Dockerfile", [["docker-langserver", "--stdio"]], {"Docker": "dockerfile"},
               {".dockerfile": "dockerfile"}, [".git"], "npm install -g dockerfile-language-server-nodejs"),
    ServerSpec("terraform", "Terraform", [["terraform-ls", "serve"]], {"Terraform": "terraform"},
               {".tf": "terraform", ".tfvars": "terraform"}, [".terraform", ".git"],
               "see github.com/hashicorp/terraform-ls"),
    ServerSpec("marksman", "Marksman (Markdown)", [["marksman", "server"]], {"Markdown": "markdown"},
               {".md": "markdown", ".markdown": "markdown"}, [".marksman.toml", ".git"],
               "see github.com/artempyanykh/marksman"),
    ServerSpec("svelte", "Svelte", [["svelteserver", "--stdio"]], {"Svelte": "svelte"}, {".svelte": "svelte"},
               ["package.json", ".git"], "npm install -g svelte-language-server"),
    ServerSpec("vue", "Vue", [["vue-language-server", "--stdio"]], {"Vue": "vue"}, {".vue": "vue"},
               ["package.json", ".git"], "npm install -g @vue/language-server"),
    # Serves nothing by default (it lints, but completes nothing): give it
    # languages in the pref "lsp_servers" to use it instead of the above.
    ServerSpec("ruff", "Ruff", [["ruff", "server"]], {}, {}, PY_ROOTS, "pip install ruff"),
]


def _prefs_get(prefs, name, default=None):
    value = prefs.get(name) if prefs is not None else None
    return default if value is None else value


# Servers add-ons registered (addons.Addon.register_language_server): id -> spec.
ADDON_SERVERS = {}


def register_addon_server(spec):
    ADDON_SERVERS[spec.id] = spec


def unregister_addon_server(server_id, spec=None):
    if spec is None or ADDON_SERVERS.get(server_id) is spec:
        ADDON_SERVERS.pop(server_id, None)


def all_servers(prefs=None):
    """The default servers, then the add-ons', then the pref's ones,
    merged by id."""
    by_id = {spec.id: spec for spec in DEFAULT_SERVERS}
    by_id.update(ADDON_SERVERS)
    for data in _prefs_get(prefs, PREF_SERVERS, []) or []:
        try:
            spec = ServerSpec.from_dict(data)
        except (KeyError, TypeError, AttributeError):
            continue
        by_id[spec.id] = spec
    return list(by_id.values())


def search_dirs(root=None):
    """Where server executables are looked for besides PATH."""
    dirs = []
    if root:
        dirs += [os.path.join(root, "node_modules", ".bin"), os.path.join(root, ".venv", "bin"),
                 os.path.join(root, "venv", "bin"), os.path.join(root, ".venv", "Scripts")]
    dirs.append(os.path.dirname(sys.executable))
    home = os.path.expanduser("~")
    dirs += [os.path.join(home, ".local", "bin"), os.path.join(home, ".cargo", "bin"),
             os.path.join(home, "go", "bin"), os.path.join(home, ".npm-global", "bin")]
    gopath = os.environ.get("GOPATH")
    if gopath:
        dirs.append(os.path.join(gopath, "bin"))
    return dirs


def find_executable(name, root=None):
    if os.path.isabs(name):
        return name if os.access(name, os.X_OK) else None
    from rinca import environ
    found = shutil.which(name, path=environ.user_environment().get("PATH")) or shutil.which(name)
    if found:
        return found
    for directory in search_dirs(root):
        found = shutil.which(name, path=directory)
        if found:
            return found
    return None


def command_for(spec, root=None):
    """The argv to start the spec's server, or None if none is installed."""
    for argv in spec.commands:
        if not argv:
            continue
        exe = find_executable(argv[0], root)
        if exe:
            return [exe] + list(argv[1:])
    return None


def find_root(path, markers, fallback=None):
    """The nearest folder above path with one of the markers; else the
    fallback (the project's folder) or the file's folder."""
    import glob
    directory = os.path.dirname(os.path.abspath(path))
    while True:
        for marker in markers:
            if ("*" in marker and glob.glob(os.path.join(directory, marker))) or (
                    "*" not in marker and os.path.exists(os.path.join(directory, marker))):
                return directory
        parent = os.path.dirname(directory)
        if parent == directory:
            break
        directory = parent
    if fallback and os.path.abspath(path).startswith(os.path.abspath(fallback) + os.sep):
        return fallback
    return os.path.dirname(os.path.abspath(path))


def server_for(language, path, prefs=None, root_hint=None):
    """(spec, argv) of the first installed server for the file, or
    (spec, None) for the first that would serve it but isn't installed,
    or (None, None)."""
    disabled = set(_prefs_get(prefs, PREF_DISABLED, []) or [])
    candidate = None
    for spec in all_servers(prefs):
        if spec.id in disabled or not spec.serves(language, path):
            continue
        root = find_root(path, spec.root_markers, root_hint) if path else root_hint
        argv = command_for(spec, root)
        if argv:
            return spec, argv
        if candidate is None:
            candidate = spec
    return candidate, None


def settings_for(spec, prefs=None):
    """The server's workspace settings: its defaults, then the pref's."""
    settings = dict(spec.settings or {})
    user = (_prefs_get(prefs, PREF_SETTINGS, {}) or {}).get(spec.id)
    if isinstance(user, dict):
        settings.update(user)
    return settings
