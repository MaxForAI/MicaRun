"""Build the private, stdio-only GGUF worker. No daemon or user installation."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".build"
CACHE = BUILD / "r19"
TAG = "b13654"
REV = "b73db588ec6e54fec6a08850c596d951e0731901"
SHA256 = "ba6b09299b4406c9faeafe970552a49a8b8b0a50d02256d84684a741996cf826"
CONFIG = ["-DCMAKE_OSX_DEPLOYMENT_TARGET=14.0", "-DCMAKE_BUILD_TYPE=Release",
          "-DBUILD_SHARED_LIBS=OFF", "-DLLAMA_BUILD_COMMON=OFF", "-DLLAMA_BUILD_TOOLS=OFF",
          "-DLLAMA_BUILD_TESTS=OFF", "-DLLAMA_BUILD_EXAMPLES=OFF", "-DLLAMA_BUILD_SERVER=OFF",
          "-DLLAMA_OPENSSL=OFF", "-DGGML_NATIVE=OFF", "-DGGML_OPENMP=OFF",
          "-DGGML_METAL=ON", "-DGGML_METAL_EMBED_LIBRARY=ON", "-DGGML_CCACHE=OFF"]


def run(*command):
    subprocess.run(command, cwd=ROOT, check=True)


def main():
    CACHE.mkdir(exist_ok=True, parents=True)
    target = BUILD / "gguf-worker"
    worker = ROOT / "native/GGUFWorker.cpp"
    stamp = CACHE / "gguf-build-id"
    notices = {"LICENSE": "llama.cpp.txt", "licenses/LICENSE-jsonhpp": "llama-json.txt"}
    packaged = {key: (ROOT / "licenses" / name).read_bytes() for key, name in notices.items()}
    build = hashlib.sha256(worker.read_bytes() + Path(__file__).read_bytes()
                           + b"".join(packaged.values())).hexdigest()
    if target.is_file() and stamp.is_file() and stamp.read_text() == build:
        return
    cmake = os.environ.get("CMAKE") or shutil.which("cmake")
    if not cmake:
        raise SystemExit("Building GGUF requires CMake 3.22+ on the build system (or set CMAKE).")
    archive = CACHE / "llama-source.tar.gz"
    source = CACHE / "llama"
    out = CACHE / "llama-build"
    if not archive.exists():
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            download = Path(tmp) / "source.tar.gz"
            run("curl", "-fsSL", "--retry", "3", "-o", download,
                "https://codeload.github.com/ggml-org/llama.cpp/tar.gz/" + REV)
            if hashlib.sha256(download.read_bytes()).hexdigest() != SHA256:
                raise ValueError("Unexpected llama.cpp source archive")
            download.replace(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Stale llama.cpp archive. Remove the local .build/r19 cache.")
    if not (source / "CMakeLists.txt").exists():
        source.mkdir(exist_ok=True)
        run("tar", "-xzf", archive, "-C", source, "--strip-components=1")
    for name, content in packaged.items():
        if (source / name).read_bytes() != content:
            raise ValueError(f"llama.cpp notice changed: {name}")
    flags=[f"-DCMAKE_{lang}_FLAGS=-ffile-prefix-map={ROOT}=." for lang in
           ("C", "CXX", "OBJC", "OBJCXX", "ASM")]
    run(cmake, "-S", source, "-B", out, *CONFIG, *flags)
    run(cmake, "--build", out, "--target", "llama", "-j", "5")
    libs = [out/"src/libllama.a", *sorted((out/"ggml/src").rglob("libggml*.a"))]
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:
        binary = Path(temp) / target.name
        run("xcrun", "clang++", "-std=c++17", "-O2", "-DNDEBUG", "-mmacosx-version-min=14.0", f"-ffile-prefix-map={ROOT}=.",
            "-I", source/"include", "-I", source/"ggml/include", "-I", source/"vendor",
            worker, *libs, "-framework", "Accelerate", "-framework", "Foundation",
            "-framework", "Metal", "-o", binary)
        run("codesign", "--force", "--sign", "-", binary)
        binary.replace(target)
        stamp.write_text(build)


if __name__ == "__main__":
    main()
