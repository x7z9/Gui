#!/usr/bin/env bash
# Build FoamFlow Studio.app (and a .dmg if hdiutil is available) on macOS.
#   ./gui/packaging/macos/build-macos.sh
# PyInstaller produces a unix executable + bundle; we then add the Info.plist bits
# macOS needs to treat it as an application (window, dock icon, bundle id).
set -euo pipefail
cd "$(dirname "$0")/../../.."
VERSION="$(python3 -c "import re,sys;print(re.search(r'VERSION = \"([^\"]+)\"', open('gui/backend/version.py').read()).group(1))")"
OUT="dist/macos"
rm -rf "$OUT" build/pyinstaller-macos
mkdir -p "$OUT"
python3 -m pip install --quiet --disable-pip-version-check pyinstaller
python3 -m PyInstaller --name "FoamFlow Studio" --windowed --noconfirm \
  --distpath dist --workpath build/pyinstaller-macos \
  --add-data "gui/frontend:gui/frontend" \
  --add-data "gui/automation:gui/automation" \
  --add-data "gui/backend/demo:gui/backend/demo" \
  --add-data "gui/backend/content:gui/backend/content" \
  --hidden-import uvicorn.logging --hidden-import uvicorn.loops.auto \
  --hidden-import uvicorn.protocols.http.auto --hidden-import uvicorn.protocols.websockets.auto \
  gui/foamflow/entry.py
APP="dist/FoamFlow Studio.app"
test -d "$APP" || { echo "PyInstaller did not produce $APP" >&2; exit 1; }
/usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier studio.foamflow.app" "$APP/Contents/Info.plist" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $VERSION" "$APP/Contents/Info.plist" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :CFBundleName string FoamFlow Studio" "$APP/Contents/Info.plist" 2>/dev/null || true
ditto -c -k --sequesterRsrc --keepParent "$APP" "$OUT/FoamFlow-Studio-$VERSION-macos.zip"
echo "zip -> $OUT/FoamFlow-Studio-$VERSION-macos.zip"
if command -v hdiutil >/dev/null; then
  hdiutil create -volname "FoamFlow Studio" -srcfolder "$APP" -ov -format UDZO "$OUT/FoamFlow-Studio-$VERSION-macos.dmg" >/dev/null
  echo "dmg -> $OUT/FoamFlow-Studio-$VERSION-macos.dmg"
fi
(cd "$OUT" && shasum -a 256 ./*.zip ./*.dmg 2>/dev/null > SHA256SUMS || true)
