"""Prepare a relocatable, version-locked interpreter tree for the Apple Silicon app."""

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".build"
VERSION = "3.13.3"
ABI = "3.13"


def key(name):
    return re.sub("[-_.]+", "-", name.lower())


def locked():
    return dict(line.split("==") for line in (ROOT / "requirements.lock").read_text().splitlines()
                if line and not line.startswith("#"))


def validate(site):
    packages = {key(dist.name): dist.version for dist in
                importlib.metadata.distributions(path=[str(site)])}
    wanted = locked()
    if packages != wanted:
        diff = set(packages.items()) ^ set(wanted.items())
        raise SystemExit(f"Unexpected dependencies: {sorted(diff)}")


def validate_speech_runtime(site):
    """The runtime must be self-contained, including the upstream license notice."""
    license_file = f"mlx_audio-{locked()['mlx-audio']}.dist-info/licenses/LICENSE"
    for name in ("mlx_audio/tts/models/voxcpm2/voxcpm2.py",
                 "mlx_audio/tts/models/qwen3_tts/qwen3_tts.py", "mlx_audio/codec/models/mimi/modules/__init__.py",
                 "mlx_audio/tts/models/fish_qwen3_omni/fish_speech.py",
                 "mlx_audio/codec/models/fish_s1_dac/fish_s1_dac.py", license_file,
                 "misaki/transcription.py", "misaki/data/us_gold.json",
                 "misaki/data/us_silver.json", "onnxruntime/LICENSE",
                 "onnxruntime/capi/onnxruntime_pybind11_state.so", "pypinyin/__init__.py"):
        if not (site / name).is_file() or (site / name).stat().st_size == 0:
            raise ValueError(f"Missing speech component {name}")


def speech_runtime(site):
    """Ship just the local MLX Audio speech paths used by our isolated worker."""
    audio = site / "mlx_audio"
    # Upstream imports a dozen unrelated codecs at package import time. Their
    # optional DSP, microphone and server dependencies aren't used for WAV output.
    # Keep upstream model files intact, including the MIT license in dist-info.
    for root, keep in [("codec/models", {"fish_s1_dac", "mimi"}),
                       ("tts/models", {"fish_qwen3_omni", "voxcpm2", "qwen3_tts"})]:
        for child in (audio / root).iterdir():
            if child.is_dir() and child.name not in keep:
                shutil.rmtree(child)
    for name in ("codec", "codec/models"):
        (audio / name / "__init__.py").write_text(
            '"""MicaRun local build. Import only the required codecs."""\n')
    # Keep Misaki's Mandarin transcription module and two US dictionaries.
    # The full text pipeline imports unrelated server and NLP dependencies.
    for file in (site / "misaki").rglob("*"):
        if file.is_file() and file.name not in {
                "__init__.py", "transcription.py", "us_gold.json", "us_silver.json"}:
            file.unlink()
    for name in ("tools", "datasets", "transformers", "quantization", "backend"):
        folder = site / "onnxruntime" / name
        if folder.is_dir():
            shutil.rmtree(folder)
    validate_speech_runtime(site)


def prepare(venv=None):
    BUILD.mkdir(exist_ok=True)
    uv = ["uv", "--cache-dir", str(BUILD / "uv-cache")]
    if venv:
        launcher = Path(venv).resolve() / "bin/python"
        site = Path(venv).resolve() / f"lib/python{ABI}/site-packages"
    else:
        find = [*uv, "python", "find", "--managed-python", VERSION]
        installed = subprocess.run(find, text=True, capture_output=True)
        if installed.returncode:
            env = dict(os.environ, UV_PYTHON_INSTALL_DIR=str(BUILD / "cpython"))
            subprocess.run([*uv, "python", "install", VERSION, "--no-bin"], check=True, env=env)
            launcher = Path(subprocess.check_output(find, text=True, env=env).strip())
        else:
            launcher = Path(installed.stdout.strip())
        site = BUILD / "site-mac14"
        locks = (ROOT / "requirements.lock").read_text()
        wheels = json.loads((ROOT / "tools/mlx_wheels.json").read_text())
        for name, wheel in wheels.items():
            if locked()[name] != wheel["version"]:
                raise ValueError("Update tools/mlx_wheels.json with the lock")
            # A plain pip install on a newer host silently raises the minimum OS.
            locks = locks.replace(f"{name}=={wheel['version']}\n",
                                  f"{name} @ {wheel['url']}#sha256={wheel['sha256']}\n")
        resolved = BUILD / "mac14.lock"
        resolved.write_text(locks)
        subprocess.run([*uv, "pip", "install", "--python", str(launcher), "--target", str(site),
                        "--only-binary", ":all:", "--no-deps", "-r", str(resolved)],
                       check=True)
    validate(site)
    py = launcher.resolve()
    if subprocess.check_output([str(py), "-V"], text=True).strip() != "Python " + VERSION:
        raise SystemExit("Expected a managed CPython " + VERSION)
    prefix = py.parents[1]
    lib = prefix / "lib"
    out = BUILD / "portable"
    with tempfile.TemporaryDirectory(dir=BUILD) as work:
        target = Path(work) / "python"
        std = target / "lib" / f"python{ABI}"
        (target / "bin").mkdir(parents=True)
        (target / "lib").mkdir()
        shutil.copy2(py, target / "bin/python3.13")
        shutil.copy2(lib / f"libpython{ABI}.dylib", target / "lib")
        dylib = target / "lib" / f"libpython{ABI}.dylib"
        subprocess.run(["install_name_tool", "-id", "@rpath/" + dylib.name, dylib], check=True)
        subprocess.run(["codesign", "--force", "--sign", "-", dylib], check=True)
        shutil.copytree(lib / f"python{ABI}", std,
                        ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc",
                                                     "ensurepip", "turtledemo", "idlelib"))
        # uv records its install prefix in the managed interpreter's build metadata.
        # Resolve the prefix relative to the actual bundle when the module is used.
        for config in std.glob("_sysconfigdata_*.py"):
            data = config.read_text().replace(str(prefix), "@MICARUN_PREFIX@")
            data += """
import sys as _sys
build_time_vars = {
    key: value.replace("@MICARUN_PREFIX@", _sys.base_prefix) if isinstance(value, str) else value
    for key, value in build_time_vars.items()
}
"""
            config.write_text(data)
        shutil.copytree(site, std / "site-packages",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_virtualenv.*",
                                                     "bin", ".lock", ".git", "CACHEDIR.TAG"))
        speech_runtime(std / "site-packages")
        # Do not copy venv bootstrapping hooks, launchers or editable project references.
        if any((std / "site-packages").glob("*.pth")):
            raise SystemExit("Unexpected .pth hook")
        validate(std / "site-packages")
        if out.exists():
            shutil.rmtree(out)
        target.rename(out)
    print("Portable interpreter ready:", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--venv", help="Use an existing exact match for the lock instead of fetching wheels")
    prepare(parser.parse_args().venv)
