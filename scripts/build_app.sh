#!/bin/zsh
set -euo pipefail

PROJECT="${0:A:h:h}"
APP="${PROJECT}/dist/Startup Control.app"
RESOURCES="${APP}/Contents/Resources"
SOURCE="${PROJECT}/native/StartupControl.swift"
OUTPUT="${APP}/Contents/MacOS/Startup Control"

if [[ -d "${APP}" ]]; then
    rm -rf -- "${APP}"
fi
mkdir -p "${APP}/Contents/MacOS" "${RESOURCES}"

/usr/bin/xcrun swiftc "${SOURCE}" -framework AppKit -o "${OUTPUT}"
chmod +x "${OUTPUT}"
cp "${PROJECT}/resources/Info.plist" "${APP}/Contents/Info.plist"
cp "${PROJECT}/resources/AppIcon.icns" "${RESOURCES}/AppIcon.icns"
cp "${PROJECT}/src/control.py" "${RESOURCES}/control.py"
cp -R "${PROJECT}/src/static" "${RESOURCES}/static"
cp "${PROJECT}/LICENSE" "${RESOURCES}/LICENSE.txt"
/usr/bin/plutil -lint "${APP}/Contents/Info.plist" >/dev/null
/usr/bin/codesign --force --deep --sign - "${APP}"

print -r -- "Built: ${APP}"
