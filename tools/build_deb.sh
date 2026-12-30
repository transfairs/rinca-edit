#!/bin/sh
# Build rinca-edit_<version>_amd64.deb here, for Debian, Ubuntu, Mint and
# the like. It brings its own Python (tools/bundle_python.sh) in
# /opt/rinca-edit, since the distributions' PySide6 is older than Rinca
# Edit needs and has no Scintilla binding; Qt's own system libraries come
# from the distribution (Depends).
#
#   tools/build_deb.sh
#
# Needs dpkg-deb. Like the other packages, it is built from the tracked
# files: commit first.
set -e
HERE=$(cd "$(dirname "$0")/.." && pwd)
OUT="$HERE/build-deb"
APP_ID=io.github.transfairs.RincaEdit
PKG=rinca-edit
ARCH=amd64
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$HERE/pyproject.toml" | head -1)
ROOT="$OUT/root"
OPT="$ROOT/opt/$PKG"

rm -rf "$OUT"
mkdir -p "$OPT" "$OUT/src" "$ROOT/DEBIAN" "$ROOT/usr/bin"
cd "$HERE"
git ls-files -z . | xargs -0 -I{} cp --parents {} "$OUT/src"

"$HERE/tools/bundle_python.sh" "$OPT" "$OUT/src"
python3 "$HERE/tools/stage_komodo_data.py" "$OPT/komodo" >/dev/null

cat > "$ROOT/usr/bin/$PKG" <<EOF
#!/bin/sh
unset PYTHONHOME PYTHONPATH PYTHONSTARTUP
export RINCA_KOMODO_ROOT=/opt/$PKG/komodo
export RINCA_DESKTOP_ID=$APP_ID
# the update check offers the next .deb (rinca/updates.py)
export RINCA_PACKAGE=deb
# compiled modules go to the user's cache, not into /opt
export PYTHONPYCACHEPREFIX="\${XDG_CACHE_HOME:-\$HOME/.cache}/rinca/pycache"
exec /opt/$PKG/python/bin/python3 -m rinca "\$@"
EOF
chmod 755 "$ROOT/usr/bin/$PKG"
ln -s "$PKG" "$ROOT/usr/bin/rinca"

# The desktop entry starts the launcher by its path.
install -Dm644 "$HERE/packaging/linux/$APP_ID.desktop" "$ROOT/usr/share/applications/$APP_ID.desktop"
sed -i "s|^Exec=[^ ]*|Exec=/usr/bin/$PKG|" "$ROOT/usr/share/applications/$APP_ID.desktop"
install -Dm644 "$HERE/packaging/linux/$APP_ID.metainfo.xml" "$ROOT/usr/share/metainfo/$APP_ID.metainfo.xml"
for s in 16 24 32 48 64 128 256 512; do
    install -Dm644 "$HERE/packaging/icons/$s.png" "$ROOT/usr/share/icons/hicolor/${s}x${s}/apps/$APP_ID.png"
done
install -Dm644 "$HERE/rinca/resources/app-icon.svg" "$ROOT/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg"
install -Dm644 "$HERE/LICENSE.txt" "$ROOT/usr/share/doc/$PKG/copyright"

SIZE=$(du -sk "$ROOT" | cut -f1)
cat > "$ROOT/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Architecture: $ARCH
Maintainer: Robin Trauer <github@transfairs.de>
Installed-Size: $SIZE
Section: editors
Priority: optional
Homepage: https://transfairs.github.io/rinca-edit/
Depends: libc6 (>= 2.34), libgl1, libegl1, libfontconfig1, libfreetype6, libxkbcommon0,
 libxkbcommon-x11-0, libxcb-cursor0, libxcb-icccm4, libxcb-keysyms1, libxcb-shape0,
 libdbus-1-3, libglib2.0-0t64 | libglib2.0-0
Recommends: libenchant-2-2, git
Description: A code editor with teeth
 Rinca Edit is a code editor for whatever you write, from a quick script
 to a whole project. Go to Anything finds any file before you finish
 typing, and when the code bites back, the debugger, the terminal and an
 AI are right there.
 .
 Old Komodo hand? Rinca Edit grew out of Komodo Edit, so your key
 bindings, color schemes and menus are where you left them.
EOF

DEB="$HERE/${PKG}_${VERSION}_$ARCH.deb"
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$DEB" >/dev/null
echo "$DEB"
