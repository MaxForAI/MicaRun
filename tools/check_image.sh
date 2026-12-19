#!/bin/bash
# Run the packaged runtime from a read-only volume using a disposable home.
set -euo pipefail
cd "$(dirname "$0")/.."
version=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" app/Info.plist)
variant=""
if [[ "${1:-}" == full ]]; then variant=-full; fi
name="MicaRun-${version}${variant}-arm64.dmg"
(cd dist && shasum -a 256 -c "$name.sha256")
mount=$(mktemp -d "$PWD/.build/mount.XXXXXXXX")
hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$mount" "dist/$name"
cleanup() {
    hdiutil detach -quiet "$mount"
    if [[ -d "$mount" ]]; then rmdir "$mount"; fi
}
trap cleanup EXIT
test "$(readlink "$mount/Applications")" = /Applications
python3 -B tools/verify.py "$mount/MicaRun.app"
python3 -B tools/smoke.py --app "$mount/MicaRun.app"
python3 -B tools/api_smoke.py --app "$mount/MicaRun.app"
python3 -B tools/video_smoke.py --app "$mount/MicaRun.app"
python3 -B tools/routing_smoke.py --app "$mount/MicaRun.app"
