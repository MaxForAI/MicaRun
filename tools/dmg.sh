#!/bin/bash
# Create a read-only drag-to-install image. No privileged installer or daemon.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -B tools/verify.py dist/MicaRun.app
version=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" dist/MicaRun.app/Contents/Info.plist)
name="MicaRun-${version}-arm64"
tmp=$(mktemp -d .build/image.XXXXXXXX)
mkdir -p "$tmp/volume"
ditto dist/MicaRun.app "$tmp/volume/MicaRun.app"
ln -s /Applications "$tmp/volume/Applications"
hdiutil create -quiet -volname "MicaRun $version" -srcfolder "$tmp/volume" -fs HFS+ \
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
