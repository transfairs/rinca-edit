#!/bin/sh
# Build Rinca Edit as a Flatpak: a bundle RincaEdit-<version>-x86_64.flatpak
# here and an install for this user (flatpak run
# io.github.transfairs.RincaEdit).
#
#   tools/build_flatpak.sh [--no-install]
#
# Needs flatpak-builder and org.freedesktop.Sdk//26.08 (flatpak install
# --user flathub org.freedesktop.Sdk//26.08). Like the snap, it is built
# from the tracked files plus the staged Komodo data: commit first.
set -e
HERE=$(cd "$(dirname "$0")/.." && pwd)
APP_ID=io.github.transfairs.RincaEdit
OUT="$HERE/build-flatpak"
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$HERE/pyproject.toml" | head -1)
rm -rf "$OUT/src" "$OUT/app"
mkdir -p "$OUT/src"
cd "$HERE"
git ls-files -z . | xargs -0 -I{} cp --parents {} "$OUT/src"
python3 tools/stage_komodo_data.py "$OUT/src/build-data/komodo" >/dev/null
INSTALL="--user --install"
[ "$1" = "--no-install" ] && INSTALL=""
flatpak-builder --force-clean --disable-rofiles-fuse --state-dir="$OUT/state" --repo="$OUT/repo" $INSTALL \
    "$OUT/app" "packaging/flatpak/$APP_ID.yml"
flatpak build-bundle "$OUT/repo" "$HERE/RincaEdit-$VERSION-x86_64.flatpak" "$APP_ID"
echo "$HERE/RincaEdit-$VERSION-x86_64.flatpak"
