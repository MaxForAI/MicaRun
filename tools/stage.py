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
import sparkle
from editions import product_info, PREVIEW_NAME

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".build"
sys.path.insert(0, str(ROOT / "runtime"))
from micarun import VERSION
from micarun.catalog import read_catalog, valid
from micarun.kit_config import PROFILES, manifest


def run(*cmd):
    subprocess.run(cmd, cwd=ROOT, check=True)


def copy(src, dest):
    dest.parent.mkdir(exist_ok=True, parents=True)
    shutil.copy2(src, dest)
    dest.chmod(0o755 if src.stat().st_mode & 0o111 else 0o644)


def weights(model):
    name = model["id"]
    if model["kind"]=="generate":
        return BUILD/"video-pack"/name
    default = BUILD / "models" / name
    if not model["bundled"]:
        # A successful developer smoke download can be reused without fetching twice.
        cache = BUILD / ("optional-" + name) / "support/models" / name
        if valid(model, cache):
            return cache
    return default


def notices(dest, site, catalog, *, kit=False):
    shutil.copytree(ROOT / "licenses", dest)
    for name in ["LICENSE", "requirements.lock"]:
        copy(ROOT / name, dest / Path(name).name)
    copy(catalog, dest / "catalog.json")
    if not kit:
        copy(sparkle.SDK / "LICENSE", dest / "Sparkle.txt")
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


def trim_voice(site):
    """Only remove dependencies of MLX Audio and Kokoro. Preserve tokenizer dependencies."""
    excluded = {"onnxruntime", "mlx_audio", "pypinyin", "misaki", "flatbuffers"}
    for entry in site.iterdir():
        name = entry.name
        if name.endswith(".dist-info"):
            name = name.split("-")[0]
        if name in excluded:
            shutil.rmtree(entry)


def assemble(resources, registry, *, kit=False, offline=False, with_video=False, profile="full"):
    """Ship the same verified engine, interpreter and starter model in both products."""
    engine = resources / "engine"
    cache = BUILD / "swift-cache"
    cache.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns("*.pyc", "__pycache__", ".DS_Store")
    shutil.copytree(ROOT / "runtime", engine, ignore=ignore)
    features = PROFILES[profile]
    if kit:
        (engine / "launch.py").unlink()
        if "generate" not in features:
            (engine / "motion.py").unlink()
        (engine / "kit.json").write_text(json.dumps(manifest(profile), indent=2)+"\n")
    if "chat" in features:
        run(sys.executable, "-B", "tools/llama_build.py")
        copy(BUILD/"gguf-worker", engine/"bin/gguf-worker")
        run("swiftc", "-swift-version", "5", "-parse-as-library", "-O", "-module-cache-path", cache,
            "-target", "arm64-apple-macosx14.0", "native/FoundationWorker.swift", "-o", engine/"bin/foundation-worker")
    if "asr" in features:
        copy(BUILD / "whisper-build/bin/whisper-cli", engine / "bin/whisper-cli")
        copy(BUILD / "whisper-build/bin/quantize", engine / "bin/whisper-quantize")
    if "video" in features:
        run("swiftc", "-swift-version", "5", "-parse-as-library", "-O", "-module-cache-path", cache,
            "-target", "arm64-apple-macosx14.0", "native/VideoWorker.swift", "-o", engine/"bin/video-worker")
    if "generate" in features:
        run("swiftc", "-swift-version", "5", "-parse-as-library", "-O", "-module-cache-path", cache,
            "-target", "arm64-apple-macosx14.0", "native/MovieWriter.swift", "-o", engine/"bin/movie-writer")
    if "tts" in features:
        run("swiftc", "-swift-version", "5", "-parse-as-library", "-O", "-module-cache-path", cache,
            "-target", "arm64-apple-macosx14.0", "native/VoiceWorker.swift", "native/VoiceStream.swift", "-o", engine/"bin/voice-worker")
    shutil.copytree(BUILD / "portable", engine / "python", ignore=ignore)
    if "neuralVoice" not in features:
        (engine / "speech.py").unlink()
        trim_voice(engine / "python/lib/python3.13/site-packages")
    # The pinned protobuf wheel contains one unsigned extension. Sign only
    # the staged copy. The Developer ID release process signs it again later.
    protobuf = engine/"python/lib/python3.13/site-packages/google/_upb/_message.abi3.so"
    if protobuf.exists():
        run("codesign","--force","--sign","-",protobuf)
        run("codesign","--verify","--strict",protobuf)
    index = (engine / "python/bin/python3.13", "-I", "-B", ROOT / "tools/kit_index.py", engine)
    run(*index)
    run(*index, "--verify", *(["--compile-imports"] if kit else []))
    for model in registry.values():
        video = with_video and model["id"]=="fastmetal-1-3b-qad"
        if not model["bundled"] and not video and (not offline or model.get("optional")):
            continue
        src = weights(model)
        model["bundled"] = True
        dst = engine / "models" / model["id"]
        for f in model["files"]:
            source, target_file = src / f["name"], dst / f["name"]
            if source.is_symlink() or not source.is_file():
                raise ValueError("Missing verified weight " + str(source))
            target_file.parent.mkdir(exist_ok=True, parents=True)
            # APFS copy-on-write clones preserve independent file identities.
            if subprocess.run(["/bin/cp","-c",source,target_file],
                              stderr=subprocess.DEVNULL).returncode==0:
                target_file.chmod(0o644)
            else:
                copy(source, target_file)
        if not valid(model, dst):
            raise ValueError("Re-fetch invalid model " + model["id"])
    catalog = engine / "catalog.json"
    catalog.write_text(json.dumps(list(registry.values()), indent=2)+"\n")
    notices(resources / "ThirdParty", engine / "python/lib/python3.13/site-packages", catalog, kit=kit)
    (resources / "ThirdParty/Transformers-index.txt").write_text(
        "MicaRun builds a local import index from this exact Transformers wheel and modifies "
        "utils/import_utils.py to read it for the immutable models directory. "
        "All model definitions are retained. Original license in the package metadata.\n")


def install_cli(kit):
    target = kit / "micactl"
    copy(ROOT / "SDK/.build/release/micactl", target)
    # SwiftPM leaves the developer's absolute object paths in the symbol
    # table even in release mode. Strip only the exported copy, then re-seal it.
    run("strip", "-S", target)
    run("codesign", "--force", "--sign", "-", target)
    run("codesign", "--verify", "--strict", target)
    if (bytes(Path.home()) + b"/" in target.read_bytes() or
            subprocess.check_output([target, "version"], text=True).strip() != VERSION):
        raise ValueError("Unexpected CLI build path or version")


def export_kit(registry, profile="full", cli=False):
    """A developer can copy these two resource directories into any native app."""
    name = "MicaRunKit" if profile == "full" else "MicaRunKit-"+profile.capitalize()
    target = ROOT / "dist" / name
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        kit = Path(temp) / "MicaRunKit"
        assemble(kit, registry, kit=True, profile=profile)
        for folder in ("SDK", "Examples/QuickStart"):
            # Export only Swift package inputs. Developer overrides, generated
            # metadata and local configuration never belong to a consumer kit.
            src = ROOT / folder
            copy(src / "Package.swift", kit / folder / "Package.swift")
            for group in ("Sources", "Tests"):
                for file in (src / group).rglob("*.swift"):
                    if file.is_symlink() or src not in file.resolve().parents:
                        raise RuntimeError("Unexpected Swift source link")
                    copy(file, kit / folder / file.relative_to(src))
        overview = (ROOT / "docs/runtime-kit.md").read_text().replace("](api.md)", "](docs/api.md)")
        (kit / "README.md").write_text(overview)
        # Keep desktop-only reference material out of the SDK. Point the
        # historical catalog and repository test harness to their public tag.
        guide = (ROOT / "docs/api.md").read_text()
        for source in ("v0.13-models.md", "../tools/sdk_smoke.py"):
            repo_path = (ROOT/"docs"/source).resolve().relative_to(ROOT)
            guide = guide.replace(f"]({source})",f"](https://github.com/MicaHub/MicaRun/blob/v{VERSION}/{repo_path})")
        copy(ROOT / "docs/images/api-jobs-14.png", kit / "docs/images/api-jobs-14.png")
        (kit / "docs/api.md").write_text(guide)
        copy(ROOT / "docs/runtime-kit.md", kit / "docs/runtime-kit.md")
        copy(ROOT / "LICENSE", kit / "LICENSE")
        if cli:
            install_cli(kit)
        (kit / "version.txt").write_text(VERSION + "\n")
        build = plistlib.loads((ROOT / "app/Info.plist").read_bytes())["CFBundleVersion"]
        (kit / "build.txt").write_text(build + "\n")
        from kit_archive import MANIFEST, manifest as file_manifest
        (kit/MANIFEST).write_text(file_manifest(kit))
        if target.is_symlink() or target.exists() and not (target / "engine/embedded.py").is_file():
            raise ValueError("Unexpected output folder")
        if target.exists():
            target.rename(Path(temp) / "previous")
        kit.rename(target)
    print(target)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qa", action="store_true", help="Compile the local UI check harness")
    parser.add_argument("--profile", choices=tuple(PROFILES), help="Kit components (default full)")
    parser.add_argument("--with-cli", action="store_true", help="Copy built micactl into the kit")
    parser.add_argument("--snapshot", action="store_true", help="Keep the live preview intact, write a versioned build")
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--kit", action="store_true", help="Export native SDK resources without the console")
    variant.add_argument("--preview",action="store_true",help="Separate local preview, no update feed")
    variant.add_argument("--full",action="store_true",help="Full product with one small LLM")
    variant.add_argument("--offline",action="store_true",help="Preload three local text variants")
    parser.add_argument("--with-video", action="store_true", help="Include the verified developer video cache")
    parser.add_argument("--fetch-extras", action="store_true", help="Cache the offline text variants and stop")
    args = parser.parse_args()
    if args.snapshot and (not args.preview or args.qa or args.fetch_extras):
        parser.error("--snapshot requires a standalone --preview build")
    if (args.profile or args.with_cli) and not args.kit:
        parser.error("--profile and --with-cli require --kit")
    if args.with_video and not args.offline:
        parser.error("--with-video requires --offline")
    registry = read_catalog(ROOT / "resources/catalog.json")
    if args.fetch_extras:
        from micarun.catalog import fetch_files
        import threading
        for model in registry.values():
            if not model["bundled"] and not model.get("optional"):
                path = weights(model)
                if not valid(model, path):
                    print("Downloading",model["id"],flush=True)
                    fetch_files(model,path,lambda n,t:print(f"\r{n}/{t}",end="",flush=True),threading.Event())
                print("Verified",model["id"])
        return
    if args.kit:
        export_kit(registry, args.profile or "full", args.with_cli)
        return
    sparkle.prepare()
    target = BUILD / "desktop-check" if args.qa else ROOT / "dist"
    if args.preview:
        folder = "preview"
        if args.snapshot:
            build = plistlib.loads((ROOT/"app/Info.plist").read_bytes())["CFBundleVersion"]
            if not build.isdecimal():
                raise ValueError("Expected a numeric build number")
            folder += "-" + build
        target = target / folder / (PREVIEW_NAME + ".app")
    else:
        target = target / ("offline" if args.offline else "full" if args.full else "") / "MicaRun.app"
    target.parent.mkdir(exist_ok=True, parents=True)
    icons = BUILD / "MicaRun.icns"
    cache = BUILD / "swift-cache"
    if not icons.exists() or icons.stat().st_mtime < (ROOT / "tools/Icon.swift").stat().st_mtime:
        run("swiftc", "-module-cache-path", cache, "tools/Icon.swift", "-o", BUILD / "icon")
        run(BUILD / "icon", BUILD / "MicaRun.iconset")
        run("iconutil", "-c", "icns", BUILD / "MicaRun.iconset", "-o", icons)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        app = Path(tmp) / target.name
        executable = app / "Contents/MacOS/MicaRun"
        executable.parent.mkdir(parents=True)
        resources = app / "Contents/Resources"
        extras = ["-D", "UI_CHECKS", "tools/UICheck.swift", "tools/WorkspaceCheck.swift","tools/InputCheck.swift","tools/LayoutCheck.swift","tools/LocaleCheck.swift","tools/NotesCheck.swift"] if args.qa else ["-O"]
        run("swiftc", "-swift-version", "5", "-module-cache-path", cache, "-target",
            "arm64-apple-macosx14.0", "-F", sparkle.SDK, "-framework", "Sparkle",
            "-Xlinker", "-rpath", "-Xlinker", "@executable_path/../Frameworks",
            *sorted((ROOT / "app").glob("*.swift")),
            *sorted((ROOT / "SDK/Sources/MicaRunKit").glob("*.swift")), *extras, "-o", executable)
        info = plistlib.loads((ROOT / "app/Info.plist").read_bytes())
        assert info["CFBundleShortVersionString"] == VERSION
        info = product_info(info, "preview" if args.preview else "offline" if args.offline else "full")
        if not args.offline:
            shipped = [m for m in registry.values() if m["bundled"]]
            if len(shipped) != 1 or not shipped[0].get("starter") or shipped[0]["kind"] != "chat":
                raise ValueError("Standard bundle must contain only the starter text model")
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
        sparkle.embed(app)
        copy(icons, resources / "MicaRun.icns")
        copy(ROOT / "app/Messages.json", resources / "Messages.json")
        for lang in info["CFBundleLocalizations"]:
            translations = ROOT / "app" / (lang + ".lproj")
            shutil.copytree(translations, resources / translations.name)
        ignore = shutil.ignore_patterns("*.pyc", "__pycache__", ".DS_Store")
        shutil.copytree(ROOT / "app/web", resources / "web", ignore=ignore)
        assemble(resources, registry, offline=args.offline, with_video=args.with_video)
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
