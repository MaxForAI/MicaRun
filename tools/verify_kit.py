"""Sanity-check a relocated developer kit as its consumer would see it."""
import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"runtime"))
from micarun.kit_config import load, PROFILES
from micarun.catalog import read_catalog, valid
from micarun import VERSION


def integrity(kit):
    engine = kit/"engine"
    profile = load(engine)
    flags = PROFILES[profile]
    assert (kit/"version.txt").read_text().strip() == VERSION
    assert not (engine/"launch.py").exists() and not (engine/"motion.py").exists()
    assert (engine/"bin/whisper-cli").is_file() == ("asr" in flags)
    assert (engine/"bin/voice-worker").is_file() == ("tts" in flags)
    assert not (engine/"bin/video-worker").exists()
    packages = engine/"python/lib/python3.13/site-packages"
    for module in ("onnxruntime", "mlx_audio", "pypinyin", "misaki"):
        assert (packages/module).is_dir() == ("neuralVoice" in flags)
    registry = read_catalog(engine/"catalog.json")
    starter, = [r for r in registry.values() if r["bundled"]]
    assert starter["kind"] == "chat" and starter["starter"] and valid(starter, engine/"models"/starter["id"])
    assert list((engine/"models").iterdir()) == [engine/"models"/starter["id"]]
    assert (kit/"ThirdParty/Packages.txt").is_file() and (kit/"Examples/QuickStart/Package.swift").is_file()
    count = size = weights = 0
    for path in kit.rglob("*"):
        assert not path.is_symlink() and path.name not in (".build", ".git", ".env", ".DS_Store"), path
        if path.is_file():
            count += 1
            size += path.stat().st_size
            if path.is_relative_to(engine/"models"):
                weights += path.stat().st_size
            else:
                data = path.read_bytes()
                assert os.fsencode(Path.home())+b"/" not in data and os.fsencode(ROOT) not in data, path
    print(profile, count, "files", size, "bytes", "starter", weights, flush=True)
    return dict(profile=profile, files=count, bytes=size, modelBytes=weights)


def smoke(kit, *, example=False):
    report = integrity(kit)
    with tempfile.TemporaryDirectory(prefix="SDK 验证 ") as tmp:
        base = Path(tmp)
        dest = base/"Portable Engine"
        subprocess.run(["/bin/cp","-cR",kit,dest], check=True)
        cli = dest/"micactl"

        def run(*args, cwd=base, timeout=180):
            output = subprocess.check_output(args, text=True, cwd=cwd, timeout=timeout)
            return output.strip()

        assert run(cli,"version") == VERSION
        command = [cli, "--data",base/"temporary"]
        text = run(*command,"status")
        assert "0 workers" in text and report["profile"] in text
        assert "gemma3-270m-dwq" in run(*command,"recommend","chat")
        entries = run(*command,"catalog").splitlines()
        report["catalog"] = len(entries)
        test = run(*command,"check")
        assert "PASS guest stream" in test and "PASS" in test.splitlines()[-1]
        print("PASS relocated command-line client", report["profile"], len(entries), "catalog entries", flush=True)
        if example:
            source = dest/"Examples/QuickStart"
            run("swift","build","-c","release",cwd=source,timeout=300)
            # Type-check the actual public guide against this relocated package,
            # including package layouts used by both SwiftPM build systems.
            example_code = re.findall(r"```swift\n(.*?)\n```",(dest/"README.md").read_text(),re.S)
            assert len(example_code) >= 3
            doc = base/"Guide.swift"
            doc.write_text("\n".join(example_code))
            product = source/".build/release"
            modules = product/"Modules" if (product/"Modules").exists() else product
            run("swiftc","-target","arm64-apple-macosx14.0","-typecheck","-I",modules,doc,cwd=base)
            report["checkedSnippets"] = len(example_code)
            exe = source/".build/release/QuickStart"
            message = run(exe,dest/"engine","请用一句中文说早上好。")
            assert message
            report["example"] = message
            print("PASS external package", message[:120], flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kits", nargs="+", type=Path)
    parser.add_argument("--compile-example", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--integrity-only", action="store_true")
    args = parser.parse_args()
    runs = []
    for index, source in enumerate(args.kits):
        runs.append(integrity(source.resolve()) if args.integrity_only else
                    smoke(source.resolve(), example=index==0 and args.compile_example))
    if args.output:
        args.output.write_text(json.dumps(runs, indent=2, ensure_ascii=False)+"\n")
