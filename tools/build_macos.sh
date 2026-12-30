#!/bin/sh
# Build "Rinca Edit.app" and RincaEdit-<version>-<arch>.dmg on macOS (14 or
# newer, Apple Silicon or Intel: the machine's own architecture).
#
#   tools/build_macos.sh
#
# The app holds a relocatable CPython (python-build-standalone) with
# Rinca Edit and its dependencies installed, the Komodo data it reads
# (tools/stage_komodo_data.py) and a launcher. The interpreter sits in
# Contents/MacOS, where macOS looks for an app's code, so the menu bar and
# the Dock say "Rinca Edit"; its standard library is Contents/lib, which
# the interpreter finds from there (@executable_path/../lib).
#
# The app is signed ad hoc, not with a Developer ID, and not notarized:
# macOS asks once before the first start (System Settings, Privacy &
# Security, Open Anyway).
#
# The Python download is pinned and checked against its SHA-256 sum and
# kept in $RINCA_BUILD_CACHE (default ~/.cache/rinca-build). pip needs the
# network for the dependencies' wheels. Built from the committed files
# (git archive HEAD): commit first.
set -e
HERE=$(cd "$(dirname "$0")/.." && pwd)
CACHE=${RINCA_BUILD_CACHE:-$HOME/.cache/rinca-build}
OUT="$HERE/build-macos"
APP_NAME="Rinca Edit"
APP="$OUT/$APP_NAME.app"
APP_ID=io.github.transfairs.RincaEdit

case "$(uname -m)" in
    arm64) PY_ARCH=aarch64; ARCH=arm64
           PY_SHA=181427362c2020b901e316118aecf7f1c8960a5cba34981c597e2dde35b01793 ;;
    x86_64) PY_ARCH=x86_64; ARCH=x86_64
            PY_SHA=7acd7e68e2acfc14a3ef90b9b542083a098cd2a34372827cc3169482b7516391 ;;
    *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac
PY_RELEASE=20261215
PY_VERSION=3.13.18
PY_MINOR=3.13
PY_FILE="cpython-$PY_VERSION+$PY_RELEASE-$PY_ARCH-apple-darwin-install_only.tar.gz"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/$PY_RELEASE/cpython-$PY_VERSION%2B$PY_RELEASE-$PY_ARCH-apple-darwin-install_only.tar.gz"

mkdir -p "$CACHE/python"
if [ ! -f "$CACHE/python/$PY_FILE" ]; then
    curl -fL --retry 3 -o "$CACHE/python/$PY_FILE.part" "$PY_URL"
    mv "$CACHE/python/$PY_FILE.part" "$CACHE/python/$PY_FILE"
fi
echo "$PY_SHA  $CACHE/python/$PY_FILE" | shasum -a 256 -c --quiet - || { echo "checksum mismatch: $PY_FILE" >&2; exit 1; }

VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$HERE/pyproject.toml" | head -1)
rm -rf "$OUT"
mkdir -p "$OUT/src" "$OUT/python" "$APP/Contents/MacOS" "$APP/Contents/Resources"

# The committed files only (no virtualenvs, no build leftovers).
git -C "$HERE" archive HEAD | tar -x -C "$OUT/src"

tar -xzf "$CACHE/python/$PY_FILE" -C "$OUT/python"
cp -R "$OUT/python/python/lib" "$APP/Contents/lib"
cp "$OUT/python/python/bin/python$PY_MINOR" "$APP/Contents/MacOS/python3"
PY="$APP/Contents/MacOS/python3"
# Not needed at run time: Tcl/Tk with IDLE and tkinter, the test suite.
rm -rf "$APP/Contents/lib/"*tcl* "$APP/Contents/lib/"itcl* "$APP/Contents/lib/"tk* \
       "$APP/Contents/lib/pkgconfig" "$APP/Contents/lib/libpython$PY_MINOR.tbd.in" \
       "$APP/Contents/lib/python$PY_MINOR/test" "$APP/Contents/lib/python$PY_MINOR/idlelib" \
       "$APP/Contents/lib/python$PY_MINOR/tkinter" "$APP/Contents/lib/python$PY_MINOR/turtledemo" \
       "$APP/Contents/lib/python$PY_MINOR/lib-dynload/_tkinter"*

# Only wheels: a source build needs compilers and libraries a user's Mac
# (and the runner) may not have. cryptography (for paramiko) stopped
# shipping Intel Mac wheels after 48.0.1, so Intel builds keep that one.
CONSTRAINTS="$OUT/constraints.txt"
: > "$CONSTRAINTS"
[ "$ARCH" = x86_64 ] && echo "cryptography<49" > "$CONSTRAINTS"
"$PY" -m pip install --no-warn-script-location --disable-pip-version-check --no-compile \
    --only-binary=:all: --constraint "$CONSTRAINTS" "$OUT/src"
"$PY" -m pip uninstall -y -q pip
find "$APP/Contents" -name __pycache__ -type d -prune -exec rm -rf {} +

"$PY" "$OUT/src/tools/stage_komodo_data.py" "$APP/Contents/Resources/komodo" >/dev/null
cp "$HERE/packaging/macos/app.icns" "$APP/Contents/Resources/RincaEdit.icns"

cat > "$APP/Contents/MacOS/RincaEdit" <<'EOF'
#!/bin/sh
HERE=$(cd "$(dirname "$0")" && pwd)
unset PYTHONHOME PYTHONPATH PYTHONSTARTUP
export RINCA_KOMODO_ROOT="$HERE/../Resources/komodo"
export RINCA_PACKAGE=mac
# compiled modules go to the user's cache, not into the app
export PYTHONPYCACHEPREFIX="$HOME/Library/Caches/RincaEdit/pycache"
exec "$HERE/python3" -m rinca "$@"
EOF
chmod +x "$APP/Contents/MacOS/RincaEdit"

cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleIdentifier</key><string>$APP_ID</string>
  <key>CFBundleExecutable</key><string>RincaEdit</string>
  <key>CFBundleIconFile</key><string>RincaEdit.icns</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.developer-tools</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSSupportsAutomaticGraphicsSwitching</key><true/>
  <key>CFBundleDocumentTypes</key>
  <array>
    <dict>
      <key>CFBundleTypeName</key><string>Text and source code</string>
      <key>CFBundleTypeRole</key><string>Editor</string>
      <key>LSHandlerRank</key><string>Alternate</string>
      <key>LSItemContentTypes</key>
      <array>
        <string>public.text</string>
        <string>public.plain-text</string>
        <string>public.source-code</string>
        <string>public.script</string>
        <string>public.shell-script</string>
        <string>public.python-script</string>
        <string>public.xml</string>
        <string>public.json</string>
        <string>public.html</string>
        <string>public.data</string>
      </array>
    </dict>
  </array>
</dict>
</plist>
EOF

# Ad hoc: macOS on Apple Silicon runs no unsigned code.
codesign --force --deep --sign - "$APP" || echo "warning: ad hoc signing failed" >&2

DMG="$HERE/RincaEdit-$VERSION-$ARCH.dmg"
mkdir -p "$OUT/dmg"
cp -R "$APP" "$OUT/dmg/"
ln -s /Applications "$OUT/dmg/Applications"
rm -f "$DMG"
hdiutil create -volname "$APP_NAME" -srcfolder "$OUT/dmg" -ov -format UDZO "$DMG" >/dev/null
echo "$DMG"
