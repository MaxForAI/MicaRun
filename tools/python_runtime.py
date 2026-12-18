"""Prepare a relocatable, version-locked interpreter tree for the Apple Silicon app."""

import argparse
import importlib.metadata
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


def prepare(venv=None):
    BUILD.mkdir(exist_ok=True)
    uv = ["uv", "--cache-dir", str(BUILD / "uv-cache")]
    if venv:
        launcher = Path(venv).resolve() / "bin/python"
        site = Path(venv).resolve() / f"lib/python{ABI}/site-packages"
    else:
        subprocess.run([*uv, "python", "install", VERSION, "--no-bin"], check=True)
        launcher = Path(subprocess.check_output(
            [*uv, "python", "find", "--managed-python", VERSION], text=True).strip())
        site = BUILD / "site"
        subprocess.run([*uv, "pip", "install", "--python", str(launcher), "--target", str(site),
                        "--only-binary", ":all:", "--no-deps", "-r", str(ROOT / "requirements.lock")],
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
        shutil.copytree(lib / f"python{ABI}", std,
                        ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc",
                                                     "ensurepip", "turtledemo", "idlelib"))
        shutil.copytree(site, std / "site-packages",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_virtualenv.*",
                                                     "bin", ".lock", ".git", "CACHEDIR.TAG"))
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
