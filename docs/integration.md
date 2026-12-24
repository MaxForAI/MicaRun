# Integrate MicaRun on macOS

[Home](../README.md) · [Quickstart](../README.md#quickstart) · [Benchmarks](benchmarks.md) · [中文接入指南](runtime-kit.md) · [日本語](../README.ja.md) · [한국어](../README.ko.md)

**Choose who runs the model.** If someone already uses the desktop app, connect to its local API to reuse its library. If you ship your own Mac app, include a MicaRunKit engine and start a private host. A host can let other clients use its loaded model without giving them control of the library.

![A private or shared host schedules requests from Swift, the CLI and HTTP across the available engines.](images/runtime-host.svg)

## Choose a text engine

Start with `./micactl status` in any kit. The bundled 4-bit `gemma3-270m-dwq` model can answer a first question offline. The shipping profiles all include MLX, the llama.cpp worker and a bridge to the on-device Apple model. No separate model server is required.

| Input | How to select it | Limits |
| --- | --- | --- |
| MLX | Import a trusted model directory with its tokenizer and chat template. Select the ID returned by the import. | Weight conversion and per-layer changes depend on the architecture, layout and local calibration. Keep the source weights. |
| GGUF | Import a supported chat model. For split weights, keep every shard in the same directory and choose one shard. | Text only. The runtime reads the existing quantization. Projectors, adapters and standalone vocabularies cannot run by themselves. |
| Apple Foundation Models | Use `apple-foundation` when it appears on macOS 26 or later with Apple Intelligence ready. | The OS manages weights and KV precision. Live chat only. The model cannot resume a saved reply. |

For a GGUF file you trust, replace the example path below. Importing copies the weights into the host's library. Allow for that space on disk and check the model's terms before distribution. Run these commands as the owner, with any host using the same data directory stopped.

```sh
model=$(./micactl import "/path/to/model.gguf" --approve) &&
./micactl plan chat --model "$model" --context auto --kv-bits auto &&
./micactl ask "Name a planet." --model "$model" --context auto --kv-bits auto
```

Use the returned ID in Swift or include it as `model` in a chat request. `GET /v1/models` lists the IDs available on the connected host. CLI and desktop libraries are separate. Import into the host you intend to use. The HTTP interface does not accept a local path for import.

### Context and precision

- **Weight precision** controls the stored model. Only compatible MLX models can produce local lower-bit copies. During generation, Auto can temporarily adjust selected layers on a calibrated model. This leaves the original files intact.
- **KV precision** controls the key/value cache for this conversation. In ordinary chat on supported MLX and GGUF layouts, `--kv-bits auto` may drop from 16 to 8 once per reply when memory is tight and the current window will still fit. The runtime preserves the text already emitted. A switch may pause output or change later tokens. A new reply gets a new decision. Use `--kv-bits 16` or `--kv-bits 8` to pin the format. The runtime can decline an unsupported or oversized request.
- **Context** includes the prompt and reserved output. Auto can count long inputs using the model template before admission. A manual window ranges from 256 to the smaller of 32,768 and the engine limit. Oversized input is rejected by default. Opting into `--overflow compact` can omit details from earlier turns. It keeps the original conversation intact.
- **Quality** depends on the model and language. In the desktop model library, run the optional matched precision check on a local model. Auto can avoid a setting for the affected language when a previously passing check fails. A manual choice remains available. [Worked example](benchmarks.md#precision-and-quality)

Inspect `micarun.diagnostics` in the [HTTP response](api.md) to distinguish time spent counting tokens, waiting, loading and generating. A scheduling reservation is an estimate. An actual process peak can be higher. For the full capability matrix and model test fixtures, see the [v0.19 report](v0.19.0.md#能力与边界).

## Local HTTP

Open **Local API** in the desktop app, turn on the API and copy the session key. The listener is off by default and binds to `127.0.0.1`. Use the port shown by the app. In zsh or Bash, run `read -rs MICARUN_API_KEY` on its own, paste the key and press Return. Input stays hidden.

```sh
base=http://127.0.0.1:11439/v1
curl -fsS "$base/models" -H "Authorization: Bearer $MICARUN_API_KEY"
curl -fsS "$base/runtime" -H "Authorization: Bearer $MICARUN_API_KEY"
curl -fsS "$base/openapi.json" -H "Authorization: Bearer $MICARUN_API_KEY"
```

Use `data` in the model list to pick an installed ID. The runtime response shows workers, loaded models and memory limits. The OpenAPI document lists the routes available on **this host**. A route with `x-micarun-ready: false` needs another model. An explicit request for a missing model returns 404 without starting a download.

Stream text with the bundled model. The events carry partial text in `choices[0].delta.content`.

```sh
curl -fsSN "$base/chat/completions" \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma3-270m-dwq","messages":[{"role":"user","content":"Say hello."}],"max_tokens":48,"stream":true}'
```

### Speech and video

On a desktop or speech-enabled host, the built-in macOS voice can create a WAV file without downloading a model. Run this in the same terminal while the API is enabled.

```sh
voice_dir=$(mktemp -d "${TMPDIR:-/tmp}/micarun-audio.XXXXXX")
curl -fsS "$base/audio/speech" \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"macos-speech","voice":"auto","input":"Hello from your Mac.","response_format":"wav"}' \
  --output "$voice_dir/hello.wav"
printf '%s\n' "$voice_dir/hello.wav"
```

- **Speech synthesis** · `POST /v1/audio/speech` accepts system voices or installed neural models such as Fish and VoxCPM2.
- **Transcription** · `POST /v1/audio/transcriptions` requires a speech-enabled host and Whisper weights.
- **Video analysis** · The desktop app and full kit use Apple Vision at `POST /v1/videos/analysis`. Set `audio=false` for visuals alone, or install Whisper for subtitles.
- **Video generation** · The desktop app and full kit return a silent MP4 from `POST /v1/videos/generations` with an installed FastMetal or FastWan model.

Run `unset MICARUN_API_KEY` when you finish. Turn off the API when finished. The next session uses a new key. Do not save keys or invitation files in source control.

The local API implements a subset of OpenAI-style routes, including chat completions, stateless responses and embeddings. The caller executes tools. Real-time requests end with the session. To continue after a restart, submit a [saved job](#saved-jobs). See the [HTTP reference in Chinese](api.md) for speech, video, schemas and job examples.

## Check a task before submitting

From the root of the **full** kit, check video analysis with and without subtitles. These commands read the current state without opening your media or loading model weights.

```sh
./micactl plan video --persistent
./micactl plan video --persistent --audio
```

Look at `supported`, `modelReady` and `action`. The possible actions are `run`, `evict`, `wait` and `reject`. When no Whisper model is installed, the visual-only job can still run. The CLI defaults to visual-only analysis. HTTP video analysis defaults to subtitles enabled, so pass `"audio":false` in the JSON estimate or `audio=false` in the multipart upload to disable them.

Use `estimateTask` in Swift or `POST /v1/runtime/estimate` over HTTP. The resource estimate covers the current queue, requested capability and model, memory budget, input size and relevant permissions. The scheduler checks again when you submit. A plan does not reserve resources.

## Saved jobs

Use a saved job for work that should survive the end of an HTTP session. Start a host in one terminal as shown [below](#share-one-model). In a second terminal, create a client job key **once** and keep it private.

```sh
host="$HOME/.micarun-local.json"
key="$HOME/.micarun-jobs"
./micactl job-key "$key"
./micactl --connect "$host" --job-key "$key" job submit chat "Say hello." --approve
./micactl --connect "$host" --job-key "$key" job list
```

Set `job` to the returned `job_…` ID. Check the status first. After `completed`, export the result to a new file.

```sh
./micactl --connect "$host" --job-key "$key" job get "$job"
./micactl --connect "$host" --job-key "$key" job result "$job" --output "$HOME/micarun-result.json"
```

- For a paused job, use `./micactl --connect "$host" --job-key "$key" job resume "$job" --approve`. Reopen the same data directory after a restart and use the new connection file with the original job key.
- Kit HTTP clients send a session Bearer key and a separate `X-MicaRun-Job-Key` on every `/v1/jobs` request. The desktop API also accepts its original shared job list without a job key. Distinct keys separate visibility. The host limit of 32 HTTP jobs applies across keys. Inactive records expire after seven days.
- Text resumes from committed tokens, speech synthesis from completed segments, transcription from audio checkpoints, video analysis from sampled frames and generation from saved steps. Keep the original inputs, model files and any required voice permissions. A resumed output can differ.
- The scheduler reserves one waiting slot for a live request when 19 background jobs are waiting. A busy queue can still return HTTP 429. Check `queueFull` and `jobLimit` before retrying.

For the Swift lifecycle and HTTP routes, see the [SDK guide](runtime-kit.md) and [HTTP job reference](api.md#需要跨重启保留时) in Chinese.

## Embed in Swift

Start with a [downloaded kit](../README.md#developer-kits) or [build from source](#build-and-test). Each output directory contains the engine, SDK, CLI and a [standalone Swift example](../Examples/QuickStart/Sources/QuickStart/Example.swift). The text kit is enough for this example.

1. In your Swift package dependencies, add `.package(name: "MicaRunKit", path: "../MicaRunKit-Text/SDK")`. Adjust the relative path to the exported kit.
2. Add `.product(name: "MicaRunKit", package: "MicaRunKit")` to your app target's dependencies.
3. Copy `engine`, `ThirdParty`, `version.txt` and `build.txt` into the app's `Contents/Resources`. Keep the directory layout and executable permissions. Use a separate writable Application Support directory for the app's data.
4. Pass the bundled engine directory and the data directory to this function.

```swift
import Foundation
import MicaRunKit

@MainActor
func greet(engine: URL, data: URL) async throws {
    let runtime = try MicaRuntime(engine: engine, data: data, client: "Writer")
    defer { runtime.close() }

    let info = try await runtime.ready()
    guard info.supports("chat") else { throw MicaError("Missing chat support") }

    let messages = [ChatMessage(.user, "Say hello in one sentence.")]
    let options = ChatOptions(maxTokens: 48, firstTextTimeout: 40)
    for try await packet in try await runtime.chat(messages, options: options) {
        if packet.event == .delta { print(packet.text ?? "", terminator: "") }
    }
    _ = try await runtime.releaseIdle()
}
```

For a long-lived app, keep the runtime alive across turns. `ready()` starts the scheduler. `warm()` asks it to load weights if the budget allows. `estimate` can check token counts before a large request. Use the `started` or `done` event for the model and precision actually used. A private host opens no HTTP listener by default.

All kits support saved jobs for the tasks they can run. The full kit includes video analysis, subtitle generation and video generation. The desktop app adds a workspace for meetings and documents. Use `supports` to check optional features before showing controls. See [profiles](../README.md#developer-kits) and the [Swift source](../SDK/Sources/MicaRunKit).

## Share one model

A standalone `micactl ask` starts a new host each time. To reuse a warm worker, open two terminals in the **same exported kit directory**. Pick a new connection file in a directory only you control.

**Terminal 1** starts the host and keeps it alive.

```sh
./micactl serve --connection "$HOME/.micarun-local.json"
```

Wait for `Ready`. **Terminal 2** uses two separate CLI processes to connect to the same host.

```sh
./micactl --connect "$HOME/.micarun-local.json" ask "Name a planet."
./micactl --connect "$HOME/.micarun-local.json" ask "Name a moon."
./micactl --connect "$HOME/.micarun-local.json" status
```

Back in terminal 1, enter `status` to inspect the worker, `release` to unload idle workers and `stop` to close the endpoint and remove the connection file. The file contains credentials. After an abnormal exit, choose a fresh path if the old file remains.

For native clients, the owner can issue a short-lived invitation scoped to chat. Pass the invitation over a trusted private channel and keep the guest instance alive while sending requests.

```swift
@MainActor
func connectReader(to owner: MicaRuntime) async throws -> MicaRuntime {
    let grant = try await owner.invite(name: "Reader", scopes: [.chat], seconds: 60,
                                        maxQueued: 2, memoryMiB: 3072)
    return try MicaRuntime(invitation: grant)
}
```

Call `close()` on the guest when finished. Only the host manages the library and releases idle workers. Invitations issued through `POST /v1/runtime/invitations` are single-use and valid for up to 300 seconds. Rotating the API key revokes those invitations and their connections. Direct SDK invitations have an independent lifetime.

This example limits new queued work to two jobs and caps the guest’s concurrent memory reservations at 3,072 MiB. The host still checks the overall budget. Use `try await guest.status().usage` for the guest's own counts. Long-waiting work can receive a short turn on the next free worker. This fairness policy does not override severe memory pressure. [Limits for invited clients and HTTP](runtime-kit.md)

## Verify a download

Get the ZIP and matching `.zip.sha256` from the [v0.19.0 release](https://github.com/MicaHub/MicaRun/releases/tag/v0.19.0). For the Text kit, put the two files in an empty writable directory and run the following commands.

```sh
shasum -a 256 -c MicaRunKit-Text-0.19.0-arm64.zip.sha256
ditto -x -k MicaRunKit-Text-0.19.0-arm64.zip .
cd MicaRunKit-Text
shasum -a 256 --quiet -c MANIFEST.sha256
./micactl version
```

The official ZIPs contain Developer ID signed native components. macOS may need to contact Apple on first launch to verify the [notarization ticket for a standalone executable](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow). The desktop DMG includes a stapled ticket. Developer kits do not auto-update. Replace the engine and SDK together and retain the data directory.

## Build and test

The published packages target Apple silicon and macOS 14 or later. To build from source, use a Mac with recent Apple developer tools and a macOS SDK that includes Foundation Models (macOS 26 SDK or newer). Install CMake 3.22+ for llama.cpp, Git, Python 3.11+ and [uv](https://docs.astral.sh/uv/getting-started/installation/). Set `CMAKE` to the full path of the executable if it is outside `PATH`. The prebuilt CLI and app include their runtime dependencies. The standalone Swift sample needs Swift 5.9 or later.

```sh
xcode-select -p
xcrun --sdk macosx --show-sdk-version
"${CMAKE:-cmake}" --version
swift --version
git --version
python3 --version
uv --version
```

If `uv` is already installed but the shell cannot find it, open a new terminal or add the directory containing the executable to `PATH`. For example, if `$HOME/.local/bin/uv` exists, run `export PATH="$HOME/.local/bin:$PATH"`.

```sh
git clone --branch v0.19.0 --depth 1 https://github.com/MicaHub/MicaRun.git
cd MicaRun
make deps
make test sdk-test
make developer-kits
make kit-verify
```

The first build fetches model weights and runtime dependencies. `make developer-kits` exports `dist/MicaRunKit-Text`, `dist/MicaRunKit-Speech` and `dist/MicaRunKit`. To test the smallest profile, start in the repository root.

```sh
cd dist/MicaRunKit-Text
./micactl status
./micactl ask "Hello"
swift run --package-path Examples/QuickStart --scratch-path ../../.build/quickstart \
  -c release QuickStart "$PWD/engine" "Hello"
```

The scratch path keeps Swift build products outside the exported kit so you can run `make kit-verify` again from the repository root. The CLI uses its own data directory by default. Pass `--data "/absolute/path"` before the command to use an isolated directory. The sample app uses temporary storage. You may omit `micactl`, SDK sources and examples from your shipping app. Review [third-party licenses](../licenses/README.md), sign the embedded executables and notarize your app before distribution. The [desktop release](https://github.com/MicaHub/MicaRun/releases/tag/v0.19.0) is distributed separately.
