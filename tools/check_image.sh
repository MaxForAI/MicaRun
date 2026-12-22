#!/bin/bash
# Run the packaged runtime from a read-only volume using a disposable home.
set -euo pipefail
cd "$(dirname "$0")/.."
version=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" app/Info.plist)
variant=""
if [[ "${1:-}" == full ]]; then variant=-full; fi
suffix=""
if [[ "${1:-}" == preview || "${1:-}" == preview-snapshot ]]; then
    variant=-local-preview
    if [[ "$1" == preview-snapshot ]]; then
        build=$(/usr/libexec/PlistBuddy -c "Print :CFBundleVersion" app/Info.plist)
        [[ "$build" =~ ^[0-9]+$ ]]
        suffix="-$build"
    fi
fi
name="MicaRun-${version}${variant}${suffix}-arm64.dmg"
(cd dist && shasum -a 256 -c "$name.sha256")
mount=$(mktemp -d "$PWD/.build/mount.XXXXXXXX")
hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$mount" "dist/$name"
cleanup() {
    hdiutil detach -quiet "$mount"
    if [[ -d "$mount" ]]; then rmdir "$mount"; fi
}
trap cleanup EXIT
if [[ "$variant" == -local-preview ]]; then
    test ! -e "$mount/Applications" && test ! -L "$mount/Applications"
    app="$mount/MicaRun Preview.app"
    codesign --verify --deep --strict "$app"
    python3 -B tools/verify.py "$app"
    mkdir -p .build/logs
    python3 -B -u tools/starter_smoke.py --app "$app" --output ".build/logs/preview-starter${suffix}.json"
    python3 -B -u tools/api_smoke.py --app "$app"
    exit 0
fi
test "$(readlink "$mount/Applications")" = /Applications
python3 -B tools/verify.py "$mount/MicaRun.app"
python3 -B tools/smoke.py --app "$mount/MicaRun.app"
python3 -B tools/api_smoke.py --app "$mount/MicaRun.app"
python3 -B tools/video_smoke.py --app "$mount/MicaRun.app"
python3 -B tools/routing_smoke.py --app "$mount/MicaRun.app"
