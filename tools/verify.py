"""Fail packaging for an unsupported architecture, OS, path, signature or model."""
import argparse
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
from collections import Counter

from python_runtime import ABI, validate, validate_speech_runtime
import sparkle
from editions import product_info

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "runtime"))
from micarun.catalog import read_catalog, valid


def check_macho(file):
    build = subprocess.check_output(["vtool", "-arch", "arm64", "-show-build", file], text=True)
    target = re.search(r"minos\s+([\d.]+)", build)
    if not target or tuple(map(int, target[1].split(".")[:2])) > (14, 0):
        raise ValueError(f"Minimum OS too high or unknown: {file} {target}")
    out = subprocess.check_output(["otool", "-arch", "arm64", "-l", file], text=True)
    # LC_ID_DYLIB contains only the library's own name, never a runtime lookup.
    for cmd in re.split(r"Load command \d+\n", out):
        if not re.search(r"cmd LC_(LOAD.*DYLIB|RPATH|REEXPORT_DYLIB)\b", cmd):
            continue
        name = re.search(r"\b(?:name|path) (.*) \(offset", cmd)
        if name and name[1]=="@loader_path" and "cmd LC_RPATH" in cmd:
            # ONNX Runtime looks for siblings in its own signed directory.
            continue
        if not name or not name[1].startswith(("@loader_path/","@rpath/","@executable_path/",
                                               "/System/Library/","/usr/lib/")):
            raise ValueError(f"Non-relocatable dependency in {file}: {cmd}")
    return target[1]


def verify(app):
    subprocess.run(["codesign", "--verify", "--strict", "--deep", app], check=True)
    bundle = app / "Contents"
    sparkle.verify_layout(app)
    info = plistlib.loads((bundle / "Info.plist").read_bytes())
    source_info = plistlib.loads((BASE / "app/Info.plist").read_bytes())
    edition = info.get(sparkle.EDITION)
    if info != product_info(source_info, edition):
        raise ValueError("App version, public key or update policy differs from source")
    engine = bundle / "Resources/engine"
    site = engine / f"python/lib/python{ABI}/site-packages"
    validate(site)
    validate_speech_runtime(site)
    notices = bundle / "Resources/ThirdParty"
    if not (notices / "Sparkle.txt").is_file():
        raise ValueError("Sparkle license missing")
    for file in (BASE / "requirements.lock", BASE / "licenses/README.md", BASE / "licenses/llama.cpp.txt"):
        if (notices / file.name).read_bytes() != file.read_bytes():
            raise ValueError(f"Rebuild stale package notice: {file.name}")
    for source, frozen in [(BASE/"app/web",bundle/"Resources/web"), (BASE/"runtime",engine)]:
        for item in source.rglob("*"):
            if item.suffix not in {".py",".css",".html",".svg",".js",".json"} or "__pycache__" in item.parts:
                continue
            copied = frozen/item.relative_to(source)
            if copied.read_bytes() != item.read_bytes():
                raise ValueError(f"Rebuild stale resource: {copied}")
            if item.suffix==".py":
                compile(copied.read_bytes(), str(copied), "exec")
            if item.suffix==".js" and shutil.which("node"):
                subprocess.run(["node","--check",copied],check=True)
    # Defer scripts share one global lexical scope in WebKit. Per-file syntax
    # checks miss a function/const collision and can ship an empty window.
    if shutil.which("node"):
        web=bundle/"Resources/web"
        scripts=re.findall(r'<script defer src="([A-Za-z0-9_.-]+\.js)"></script>',
                           (web/"index.html").read_text())
        if not scripts or scripts[-1]!="ui.js" or len(scripts)!=len(set(scripts)):
            raise ValueError("Unexpected application script list")
        subprocess.run(["node","--check","-"],check=True,text=True,
                       input="\n;\n".join((web/name).read_text() for name in scripts))
    components = [bundle / "MacOS/MicaRun", engine / "bin/gguf-worker", engine / "bin/foundation-worker", engine / "bin/whisper-cli", engine / "bin/whisper-quantize", engine / "bin/video-worker",
                  engine / "bin/movie-writer", engine / "bin/voice-worker", engine / "python/bin/python3.13",
                  *engine.rglob("*.so"), *engine.rglob("*.dylib")]
    targets = Counter(check_macho(f) for f in components)
    print("Mac targets", info["CFBundleShortVersionString"], "arm64", dict(targets))
    registry = read_catalog(engine / "catalog.json")
    standard = read_catalog(BASE / "resources/catalog.json")
    full = {k:dict(v,bundled=not v.get("optional",False)) for k,v in standard.items()}
    video = {k:dict(v,bundled=v["bundled"] or k=="fastmetal-1-3b-qad") for k,v in full.items()}
    if registry not in (standard,full,video):
        raise ValueError("Packaged catalog does not match the project registry")
    if edition not in (("full", "preview") if registry == standard else ("offline",)):
        raise ValueError("Update channel does not match bundled model inventory")
    print("Edition", "offline with video" if registry == video else edition)
    if registry == standard:
        bundled = [m for m in registry.values() if m["bundled"]]
        if len(bundled) != 1 or bundled[0]["kind"] != "chat" or not bundled[0].get("starter"):
            raise ValueError("Unexpected weights in the single-model edition")
    if (bundle / "Resources/Messages.json").read_bytes() != (BASE / "app/Messages.json").read_bytes():
        raise ValueError("Missing or stale localization")
    for lang in info["CFBundleLocalizations"]:
        rel = Path(lang + ".lproj") / "InfoPlist.strings"
        if (bundle / "Resources" / rel).read_bytes() != (BASE / "app" / rel).read_bytes():
            raise ValueError(f"Missing or stale privacy text for {lang}")
    if read_catalog(bundle/"Resources/ThirdParty/catalog.json") != registry:
        raise ValueError("Incorrect notice catalog")
    for notice in ("Notice.txt", "Gemma-Terms.html", "Gemma-Prohibited-Use.html",
                   "llama.cpp.txt", "llama-json.txt"):
        if (bundle / "Resources/ThirdParty" / notice).read_bytes() != (BASE / "licenses" / notice).read_bytes():
            raise ValueError(f"Missing or stale model notice: {notice}")
    folders = {f.name for f in (engine / "models").iterdir()}
    if folders != {m["id"] for m in registry.values() if m["bundled"]}:
        raise ValueError("Model directories do not match the bundled set")
    for model in registry.values():
        folder = engine / "models" / model["id"]
        if model["bundled"]:
            if not valid(model, folder):
                raise ValueError(f"Corrupt bundled model: {model['id']}")
            print("Model verified", model["id"], model["bytes"])
        elif folder.exists():
            raise ValueError("Optional model unexpectedly included")
    needles = [bytes(BASE), bytes(Path.home()) + b"/"]
    for f in bundle.rglob("*"):
        if f.is_symlink() and f.is_relative_to(app / sparkle.FRAMEWORK):
            continue  # All framework links were checked against a fixed allowlist.
        if f.is_symlink() or f.name in {".env", ".git", ".venv", "__pycache__", ".DS_Store"}:
            raise ValueError(f"Unexpected file in application: {f}")
        if f.is_file() and not f.is_relative_to(engine / "models"):
            with f.open("rb") as file:
                previous = b""
                while data := file.read(1024 * 1024):
                    chunk = previous + data
                    if any(needle in chunk for needle in needles):
                        raise ValueError(f"Development path in {f}")
                    previous = chunk[-max(map(len, needles)):]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("app", nargs="?", type=Path, default=BASE / "dist/MicaRun.app")
    verify(parser.parse_args().app)
