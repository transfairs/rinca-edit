#!/bin/sh
# Starts qtedit in the Flatpak. The developer tools the host has (git,
# compilers, interpreters, linters, language servers) get a link to
# host-shim.sh in a folder at the front of PATH, so qtedit finds and runs
# the host's own; what the host lacks stays missing.
export QTEDIT_KOMODO_ROOT=/app/share/qtedit/komodo
export PYTHONPYCACHEPREFIX="${XDG_CACHE_HOME:-$HOME/.cache}/pycache"
TOOLS="git hg svn bzr cvs p4 git-lfs gh glab
node npm npx pnpm yarn deno bun tsc eslint prettier typescript-language-server vscode-json-language-server
python python2 pip pip3 pipx uv poetry ruff black flake8 pylint mypy pytest pyright pyright-langserver pylsp jedi-language-server
perl perltidy perlcritic cpanm php composer phpcs php-cs-fixer phpstan intelephense
ruby gem bundle rake rails rubocop solargraph
go gofmt gopls cargo rustc rustfmt rust-analyzer clippy-driver
gcc g++ cc c++ clang clang++ clangd clang-format make cmake ninja meson gdb lldb
java javac mvn gradle kotlin dotnet lua luarocks tclsh wish
docker podman devcontainer kubectl
shellcheck shfmt hadolint yamllint markdownlint
xdg-open"
BIN="${XDG_RUNTIME_DIR:-/tmp}/app/${FLATPAK_ID:-io.github.transfairs.qtedit}/host-bin"
rm -rf "$BIN" && mkdir -p "$BIN"
for tool in $(flatpak-spawn --host sh -c 'for t in "$@"; do command -v "$t" >/dev/null 2>&1 && echo "$t"; done' sh $TOOLS 2>/dev/null); do
    ln -s /app/libexec/qtedit/host-shim.sh "$BIN/$tool"
done
export PATH="$BIN:$PATH"
exec python3 -m qtedit "$@"
