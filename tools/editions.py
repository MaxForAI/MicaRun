"""Bundle identities for the release, offline and independent local preview."""
import sparkle

PREVIEW_ID = "app.micarun.preview.v016"
PREVIEW_NAME = "MicaRun Preview"


def product_info(source, edition):
    if edition not in {"preview", "full", "offline"}:
        raise ValueError("Unrecognized app edition")
    info = {**source, sparkle.EDITION: edition}
    if edition == "preview":
        info.update(CFBundleIdentifier=PREVIEW_ID, CFBundleDisplayName=PREVIEW_NAME,
                    CFBundleName=PREVIEW_NAME)
        info.pop("SUFeedURL", None)
    return info
