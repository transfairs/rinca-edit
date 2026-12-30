#!/bin/sh
# Put a relocatable CPython (python-build-standalone) with Rinca Edit and
# its dependencies into PREFIX/python, for the Linux packages that bring
# their own interpreter: the AppImage, the .deb and the classic snap.
#
#   tools/bundle_python.sh PREFIX SRC
#
# SRC is a copy of the project (the tracked files). The Python download is
# pinned and checked against its SHA-256 sum and kept in
# $RINCA_BUILD_CACHE (default ~/.cache/rinca-build); pip needs the network
# for the dependencies' wheels.
set -e
PREFIX=$1
SRC=$2
[ -n "$PREFIX" ] && [ -n "$SRC" ] || { echo "usage: $0 PREFIX SRC" >&2; exit 2; }
CACHE=${RINCA_BUILD_CACHE:-$HOME/.cache/rinca-build}

PY_RELEASE=20261215
PY_VERSION=3.13.18
PY_MINOR=3.13
case "$(uname -m)" in
    x86_64) PY_ARCH=x86_64
            PY_SHA=f047c0214cc4e037b2189b0d48be9e499bb51d8342fe981d4584b2e1414f9740 ;;
    *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac
PY_FILE="cpython-$PY_VERSION+$PY_RELEASE-$PY_ARCH-install_only.tar.gz"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/$PY_RELEASE/cpython-$PY_VERSION%2B$PY_RELEASE-$PY_ARCH-unknown-linux-gnu-install_only.tar.gz"

mkdir -p "$CACHE/python"
if [ ! -f "$CACHE/python/$PY_FILE" ]; then
    curl -fL --retry 3 -o "$CACHE/python/$PY_FILE.part" "$PY_URL"
    mv "$CACHE/python/$PY_FILE.part" "$CACHE/python/$PY_FILE"
fi
echo "$PY_SHA  $CACHE/python/$PY_FILE" | sha256sum -c --quiet - || { echo "checksum mismatch: $PY_FILE" >&2; exit 1; }

mkdir -p "$PREFIX"
rm -rf "$PREFIX/python"
tar -xzf "$CACHE/python/$PY_FILE" -C "$PREFIX"
PY="$PREFIX/python/bin/python3"
"$PY" -m pip install --no-warn-script-location --disable-pip-version-check --no-compile "$SRC"
# Not needed at run time: pip itself, the C headers, the test suite and
# IDLE/tkinter of the interpreter.
"$PY" -m pip uninstall -y -q pip
rm -rf "$PREFIX/python/include" "$PREFIX/python/share" \
       "$PREFIX/python/lib/python$PY_MINOR/test" "$PREFIX/python/lib/python$PY_MINOR/idlelib" \
       "$PREFIX/python/lib/python$PY_MINOR/tkinter" "$PREFIX/python/lib/python$PY_MINOR/turtledemo"
find "$PREFIX/python" -name __pycache__ -type d -prune -exec rm -rf {} +
