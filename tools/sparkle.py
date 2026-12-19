"""Pinned upstream Sparkle SDK. Embed only its runtime, preserve framework links."""
from pathlib import Path
import hashlib
import os
import plistlib
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "2.11.0"
SHA256 = "34940e60a4f8a0b1c3bcbb8a6ecc15a0708b55d0b667e9a3bfc732df354bb89e"
CACHE = ROOT / ".build/sparkle"
SDK = CACHE / VERSION
ARCHIVE = CACHE / f"Sparkle-{VERSION}.tar.xz"
URL = f"https://github.com/sparkle-project/Sparkle/releases/download/{VERSION}/{ARCHIVE.name}"
FRAMEWORK = Path("Contents/Frameworks/Sparkle.framework")
EDITION = "MicaRunEdition"
LINKS = {key: "Versions/Current/" + key for key in
         ("Autoupdate", "Resources", "Sparkle", "Updater.app", "XPCServices")}
LINKS["Versions/Current"] = "B"


def _check(archive):
    if archive.is_symlink() or not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Unexpected Sparkle archive. Verify the upstream release before retrying.")


def prepare():
    CACHE.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        scratch = Path(tmp)
        if not ARCHIVE.exists():
            download = scratch / ARCHIVE.name
            subprocess.run(["/usr/bin/curl", "-q", "--fail", "--location", "--proto", "=https",
                            "--proto-redir", "=https", "--retry", "2", "--max-time", "300",
                            "--show-error", "--silent", "-o", download, URL], check=True)
            _check(download)
            download.replace(ARCHIVE)
        _check(ARCHIVE)
        unpacked = scratch / VERSION
        unpacked.mkdir()
        subprocess.run(["/usr/bin/tar", "-xf", ARCHIVE, "-C", unpacked, "./Sparkle.framework",
                        "./LICENSE", "./bin/generate_keys", "./bin/sign_update"], check=True)
        if SDK.exists():
            if SDK.is_symlink() or not (SDK / "Sparkle.framework").is_dir():
                raise ValueError("Unexpected Sparkle cache path")
            SDK.rename(scratch / "old")
        unpacked.rename(SDK)
    return SDK


def embed(app):
    dest = app / FRAMEWORK
    shutil.copytree(SDK / "Sparkle.framework", dest, symlinks=True,
                    ignore=shutil.ignore_patterns("Headers", "PrivateHeaders", "Modules"))
    # Headers, module maps and their top-level links are build-only resources.
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", "--options", "runtime", dest], check=True)
    verify_layout(app)


def verify_layout(app):
    framework = app / FRAMEWORK
    if framework.resolve() != app.resolve() / FRAMEWORK:
        raise ValueError("Invalid Sparkle framework path")
    links = {str(f.relative_to(framework)): os.readlink(f)
             for f in framework.rglob("*") if f.is_symlink()}
    if links != LINKS or any(not (framework / name).exists() for name in LINKS):
        raise ValueError("Unexpected Sparkle symlinks")
    info = plistlib.loads((framework / "Versions/B/Resources/Info.plist").read_bytes())
    if info["CFBundleShortVersionString"] != VERSION or info["CFBundleIdentifier"] != "org.sparkle-project.Sparkle":
        raise ValueError("Wrong Sparkle version or identifier")
    for item in signing_order(app):
        if not item.exists():
            raise ValueError(f"Missing Sparkle component: {item.name}")


def signing_order(app):
    framework = app / FRAMEWORK
    version = framework / "Versions/B"
    return [version / "Autoupdate", version / "Updater.app",
            version / "XPCServices/Downloader.xpc", version / "XPCServices/Installer.xpc", framework]


if __name__ == "__main__":
    print(prepare())
