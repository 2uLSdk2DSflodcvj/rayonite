#!/usr/bin/env bash
# Turn the PyInstaller output (dist/Rayonite) into an AppImage and a .tar.gz.
#   packaging/linux/build_appimage.sh 1.0.0
set -euo pipefail
VERSION="${1:-dev}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DIST="${DIST:-$ROOT/dist}"
APPDIR="${APPDIR:-$ROOT/build/Rayonite.AppDir}"
TOOL="${APPIMAGETOOL:-$ROOT/build/appimagetool-x86_64.AppImage}"

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -a "$DIST/Rayonite/." "$APPDIR/usr/bin/"
cp "$ROOT/packaging/linux/rayonite.desktop" "$APPDIR/rayonite.desktop"
cp "$ROOT/packaging/linux/rayonite.desktop" "$APPDIR/usr/share/applications/rayonite.desktop"
cp "$ROOT/rayonite/assets/rayonite.png" "$APPDIR/rayonite.png"
cp "$ROOT/rayonite/assets/rayonite.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/rayonite.png"
cat > "$APPDIR/AppRun" <<'APPRUN'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/rayonite" "$@"
APPRUN
chmod +x "$APPDIR/AppRun"

if [ ! -x "$TOOL" ]; then
  mkdir -p "$(dirname "$TOOL")"
  curl -fsSL -o "$TOOL" https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x "$TOOL"
fi
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --no-appstream "$APPDIR" "$DIST/Rayonite-$VERSION-x86_64.AppImage"
tar -C "$DIST" -czf "$DIST/Rayonite-$VERSION-linux-x86_64.tar.gz" Rayonite
echo "Built $DIST/Rayonite-$VERSION-x86_64.AppImage"
