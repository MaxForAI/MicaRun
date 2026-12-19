#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .build
ref=4979e04f5dcaccb36057e059bbaed8a2f5288315
if [[ ! -d .build/whisper.cpp/.git ]]; then
  git clone --depth 1 --single-branch --branch v1.8.2 https://github.com/ggml-org/whisper.cpp.git .build/whisper.cpp
fi
test "$(git -C .build/whisper.cpp rev-parse HEAD)" = "$ref"
git -C .build/whisper.cpp diff --quiet HEAD --
cmake_cmd=(cmake)
if ! command -v cmake >/dev/null 2>&1; then
  export UV_TOOL_DIR="$PWD/.build/uv-tools" UV_TOOL_BIN_DIR="$PWD/.build/bin"
  cmake_cmd=(uv --cache-dir "$PWD/.build/uv-cache" tool run --from cmake==3.31.6 cmake)
fi
prefix_map="-ffile-prefix-map=\"$PWD\"=."
"${cmake_cmd[@]}" -S .build/whisper.cpp -B .build/whisper-build \
  -DCMAKE_C_FLAGS:STRING="$prefix_map" -DCMAKE_CXX_FLAGS:STRING="$prefix_map" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_OSX_DEPLOYMENT_TARGET=14.0 \
  -DCMAKE_OSX_SYSROOT="$(xcrun --show-sdk-path)" -DBUILD_SHARED_LIBS=OFF \
  -DGGML_NATIVE=OFF -DGGML_METAL=OFF -DGGML_ACCELERATE=ON -DGGML_BLAS=OFF \
  -DGGML_OPENMP=OFF -DGGML_CCACHE=OFF -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF
"${cmake_cmd[@]}" --build .build/whisper-build --target whisper-cli quantize --parallel 4
otool -L .build/whisper-build/bin/whisper-cli
