"""Assemble the entire Mac application without absolute dependency paths."""
from pathlib import Path
import argparse
import importlib.metadata
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".build"
sys.path.insert(0, str(ROOT / "runtime"))
from micarun import VERSION
from micarun.catalog import read_catalog, valid


def run(*cmd):
    subprocess.run(cmd, cwd=ROOT, check=True)


def copy(src, dest):
    dest.parent.mkdir(exist_ok=True, parents=True)
    shutil.copy2(src, dest)
    dest.chmod(0o755 if src.stat().st_mode & 0o111 else 0o644)


def notices(dest, site):
    shutil.copytree(ROOT / "licenses", dest)
    for name in ["LICENSE", "requirements.lock", "resources/catalog.json"]:
        copy(ROOT / name, dest / Path(name).name)
    entries = []
    for pkg in importlib.metadata.distributions(path=[str(site)]):
        meta = pkg.metadata
        license = meta.get("License-Expression") or meta.get("License") or "See package metadata"
        entries.append(f"{pkg.name} {pkg.version}\n{license}\n")
    (dest / "Packages.txt").write_text("\n".join(sorted(entries)))
    # Embedded libraries in whisper.cpp's CLI.
    code = BUILD / "whisper.cpp/examples"
    for file in ["miniaudio.h", "stb_vorbis.c"]:
        tail = (code / file).read_text(errors="replace").splitlines()[-56:]
        (dest / (file + ".txt")).write_text("\n".join(tail) + "\n")
    mit = (dest / "whisper-model.txt").read_text()
    (dest / "nlohmann-json.txt").write_text(
        mit.replace("Copyright (c) 2022 OpenAI", "Copyright (c) 2013-2022 Niels Lohmann"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qa", action="store_true", help="Compile the local UI check harness")
    args = parser.parse_args()
    target = (BUILD / "desktop-check" if args.qa else ROOT / "dist") / "MicaRun.app"
    target.parent.mkdir(exist_ok=True, parents=True)
    icons = BUILD / "MicaRun.icns"
    cache = BUILD / "swift-cache"
    if not icons.exists() or icons.stat().st_mtime < (ROOT / "tools/Icon.swift").stat().st_mtime:
        run("swiftc", "-module-cache-path", cache, "tools/Icon.swift", "-o", BUILD / "icon")
        run(BUILD / "icon", BUILD / "MicaRun.iconset")
        run("iconutil", "-c", "icns", BUILD / "MicaRun.iconset", "-o", icons)
    registry = read_catalog(ROOT / "resources/catalog.json")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        app = Path(tmp) / target.name
        executable = app / "Contents/MacOS/MicaRun"
        executable.parent.mkdir(parents=True)
        resources = app / "Contents/Resources"
        engine = resources / "engine"
        extras = ["-D", "UI_CHECKS", "tools/UICheck.swift"] if args.qa else ["-O"]
        run("swiftc", "-swift-version", "5", "-module-cache-path", cache, "-target",
            "arm64-apple-macosx14.0", *sorted((ROOT / "app").glob("*.swift")), *extras, "-o", executable)
        assert plistlib.loads((ROOT / "app/Info.plist").read_bytes())["CFBundleShortVersionString"] == VERSION
        copy(ROOT / "app/Info.plist", app / "Contents/Info.plist")
        copy(icons, resources / "MicaRun.icns")
        ignore = shutil.ignore_patterns("*.pyc", "__pycache__", ".DS_Store")
        shutil.copytree(ROOT / "app/web", resources / "web", ignore=ignore)
        shutil.copytree(ROOT / "runtime", engine, ignore=ignore)
        copy(ROOT / "resources/catalog.json", engine / "catalog.json")
        copy(BUILD / "whisper-build/bin/whisper-cli", engine / "bin/whisper-cli")
        shutil.copytree(BUILD / "portable", engine / "python", ignore=ignore)
        for model in registry.values():
            if not model["bundled"]:
                continue
            src = BUILD / "models" / model["id"]
            dst = engine / "models" / model["id"]
            for f in model["files"]:
                copy(src / f["name"], dst / f["name"])
            if not valid(model, dst):
                raise ValueError("Re-fetch invalid model " + model["id"])
        notices(resources / "ThirdParty", engine / "python/lib/python3.13/site-packages")
        # Keep the development copy intact until the replacement is assembled and verified.
        run("xattr", "-cr", app)
        run("codesign", "--force", "--sign", "-", app)
        run("codesign", "--verify", "--deep", "--strict", app)
        if target.is_symlink():
            raise ValueError("Output must not be a symlink")
        if target.exists():
            if not (target / "Contents/MacOS/MicaRun").is_file():
                raise ValueError("Unexpected output folder")
            target.rename(Path(tmp) / "previous.app")
        app.rename(target)
    print(target)


if __name__ == "__main__":
    main()
