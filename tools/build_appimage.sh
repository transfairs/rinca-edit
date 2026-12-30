#!/bin/sh
# Build qtedit-<version>-x86_64.AppImage in qtedit/: a relocatable CPython
# (python-build-standalone) with qtedit and its dependencies installed,
# the Komodo data qtedit reads (tools/stage_komodo_data.py), a launcher,
# the desktop entry and the icon, packed by appimagetool.
#
#   tools/build_appimage.sh
#
# The downloads (Python, appimagetool, the AppImage runtime) are pinned
# and checked against their SHA-256 sums; they are kept in
# $QTEDIT_BUILD_CACHE (default ~/.cache/qtedit-build). pip needs the
# network for the dependencies' wheels. Like the snap, the AppImage is
# built from the tracked files: commit first.
set -e
HERE=$(cd "$(dirname "$0")/.." && pwd)
CACHE=${QTEDIT_BUILD_CACHE:-$HOME/.cache/qtedit-build}
OUT="$HERE/build-appimage"
APPDIR="$OUT/qtedit.AppDir"
APP_ID=io.github.transfairs.qtedit
ARCH=x86_64

PY_RELEASE=20261215
PY_VERSION=3.13.18
PY_FILE="cpython-$PY_VERSION+$PY_RELEASE-$ARCH-install_only.tar.gz"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/$PY_RELEASE/cpython-$PY_VERSION%2B$PY_RELEASE-$ARCH-unknown-linux-gnu-install_only.tar.gz"
PY_SHA=f047c0214cc4e037b2189b0d48be9e499bb51d8342fe981d4584b2e1414f9740
TOOL_FILE="appimagetool-1.9.1-$ARCH.AppImage"
TOOL_URL="https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-$ARCH.AppImage"
TOOL_SHA=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
RUNTIME_FILE="runtime-20251108-$ARCH"
RUNTIME_URL="https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-$ARCH"
RUNTIME_SHA=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

fetch() {  # fetch DIR FILE URL SHA256
    mkdir -p "$CACHE/$1"
    if [ ! -f "$CACHE/$1/$2" ]; then
        curl -fL --retry 3 -o "$CACHE/$1/$2.part" "$3"
        mv "$CACHE/$1/$2.part" "$CACHE/$1/$2"
    fi
    echo "$4  $CACHE/$1/$2" | sha256sum -c --quiet - || { echo "checksum mismatch: $2" >&2; exit 1; }
}

fetch python "$PY_FILE" "$PY_URL" "$PY_SHA"
fetch appimagetool "$TOOL_FILE" "$TOOL_URL" "$TOOL_SHA"
fetch runtime "$RUNTIME_FILE" "$RUNTIME_URL" "$RUNTIME_SHA"
chmod +x "$CACHE/appimagetool/$TOOL_FILE"

VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$HERE/pyproject.toml" | head -1)
rm -rf "$OUT"
mkdir -p "$APPDIR/usr" "$OUT/src"

# The tracked files only (no virtualenvs, no build leftovers).
cd "$HERE"
git ls-files -z . | xargs -0 -I{} cp --parents {} "$OUT/src"

tar -xzf "$CACHE/python/$PY_FILE" -C "$APPDIR/usr"
PY="$APPDIR/usr/python/bin/python3"
"$PY" -m pip install --no-warn-script-location --disable-pip-version-check --no-compile \
    "$OUT/src"
# Not needed at run time: pip itself, the C headers, the test suite and
# IDLE/tkinter of the interpreter.
"$PY" -m pip uninstall -y -q pip
rm -rf "$APPDIR/usr/python/include" "$APPDIR/usr/python/share" \
       "$APPDIR/usr/python/lib/python3.13/test" "$APPDIR/usr/python/lib/python3.13/idlelib" \
       "$APPDIR/usr/python/lib/python3.13/tkinter" "$APPDIR/usr/python/lib/python3.13/turtledemo"
find "$APPDIR/usr/python" -name __pycache__ -type d -prune -exec rm -rf {} +

python3 "$HERE/tools/stage_komodo_data.py" "$APPDIR/usr/komodo" >/dev/null

cat > "$APPDIR/AppRun" <<EOF
#!/bin/sh
HERE=\$(dirname "\$(readlink -f "\$0")")
unset PYTHONHOME PYTHONPATH PYTHONSTARTUP
export QTEDIT_KOMODO_ROOT="\$HERE/usr/komodo"
export QTEDIT_DESKTOP_ID=$APP_ID
# compiled modules go to the user's cache, not into the read-only image
export PYTHONPYCACHEPREFIX="\${XDG_CACHE_HOME:-\$HOME/.cache}/qtedit/pycache"
exec "\$HERE/usr/python/bin/python3" -m qtedit "\$@"
EOF
chmod +x "$APPDIR/AppRun"

install -Dm644 "$HERE/packaging/linux/$APP_ID.desktop" "$APPDIR/$APP_ID.desktop"
install -Dm644 "$HERE/packaging/linux/$APP_ID.desktop" "$APPDIR/usr/share/applications/$APP_ID.desktop"
install -Dm644 "$HERE/packaging/linux/$APP_ID.metainfo.xml" "$APPDIR/usr/share/metainfo/$APP_ID.appdata.xml"
install -Dm644 "$HERE/packaging/icons/256.png" "$APPDIR/$APP_ID.png"
for s in 16 24 32 48 64 128 256 512; do
    install -Dm644 "$HERE/packaging/icons/$s.png" "$APPDIR/usr/share/icons/hicolor/${s}x${s}/apps/$APP_ID.png"
done
install -Dm644 "$HERE/qtedit/resources/app-icon.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg"
ln -sf "$APP_ID.png" "$APPDIR/.DirIcon"

cd "$OUT"
ARCH=$ARCH APPIMAGE_EXTRACT_AND_RUN=1 "$CACHE/appimagetool/$TOOL_FILE" --no-appstream \
    --runtime-file "$CACHE/runtime/$RUNTIME_FILE" \
    "$APPDIR" "$HERE/qtedit-$VERSION-$ARCH.AppImage"
echo "$HERE/qtedit-$VERSION-$ARCH.AppImage"
