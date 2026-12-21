"""Bundle identities for the release, offline and independent local preview."""
from pathlib import Path
import plistlib
import sparkle

_product = plistlib.loads((Path(__file__).resolve().parents[1]/"app/Info.plist").read_bytes())
_series = _product["CFBundleShortVersionString"].split(".")[:2]
PREVIEW_ID = "app.micarun.preview.v" + "".join(_series)
PREVIEW_NAME = "MicaRun Preview"


def product_info(source, edition):
    if edition not in {"preview", "full", "offline"}:
        raise ValueError("Unrecognized app edition")
    info = {**source, sparkle.EDITION: edition}
    if edition == "preview":
        info.update(CFBundleIdentifier=PREVIEW_ID, CFBundleDisplayName=PREVIEW_NAME,
                    CFBundleName=PREVIEW_NAME,MicaRunPreviewDirectory=PREVIEW_NAME+" "+".".join(_series))
        info.pop("SUFeedURL", None)
    return info
