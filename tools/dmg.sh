#!/bin/bash
# Create a read-only drag-to-install image. No privileged installer or daemon.
set -euo pipefail
cd "$(dirname "$0")/.."
source_app=dist/MicaRun.app
variant=""
app_name="MicaRun"
suffix=""
if [[ "${1:-}" == preview || "${1:-}" == preview-snapshot ]]; then
  if [[ "$1" == preview-snapshot ]]; then
    build=$(/usr/libexec/PlistBuddy -c "Print :CFBundleVersion" app/Info.plist)
    [[ "$build" =~ ^[0-9]+$ ]]
    suffix="-$build"
  fi
  app_name="MicaRun Preview"
  source_app="dist/preview$suffix/$app_name.app"
  variant=-local-preview
elif [[ "${1:-}" == full ]]; then
  source_app=dist/full/MicaRun.app
  variant=-full
fi
python3 -B tools/verify.py "$source_app"
version=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$source_app/Contents/Info.plist")
name="MicaRun-${version}${variant}${suffix}-arm64"
tmp=$(mktemp -d .build/image.XXXXXXXX)
mkdir -p "$tmp/volume"
ditto "$source_app" "$tmp/volume/$app_name.app"
if [[ "$variant" != -local-preview ]]; then
  ln -s /Applications "$tmp/volume/Applications"
fi
hdiutil create -quiet -volname "$app_name $version" -srcfolder "$tmp/volume" -fs HFS+ \
  -format UDZO -imagekey zlib-level=6 "$tmp/$name.dmg"
hdiutil verify -quiet "$tmp/$name.dmg"
mv "$tmp/$name.dmg" dist/
python3 - "$tmp" <<'PY'
from pathlib import Path
import shutil
import sys
p = Path(sys.argv[1])
assert p.parent == Path(".build") and p.name.startswith("image.") and not p.is_symlink()
shutil.rmtree(p)
PY
(cd dist && shasum -a 256 "$name.dmg" > "$name.dmg.sha256" && cat "$name.dmg.sha256")
