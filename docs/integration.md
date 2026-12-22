# Integrate MicaRun on macOS

[Home](../README.md) · [Quickstart](../README.md#quickstart) · [Benchmarks](benchmarks.md) · [中文接入指南](runtime-kit.md)

**Choose who runs the model.** If someone already uses the desktop app, connect to its local API to reuse its library. If you ship your own Mac app, include a MicaRunKit engine and start a private host. A host can let other clients use its loaded model without giving them control of the library.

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
- **Video analysis** · The desktop app uses Apple Vision at `POST /v1/videos/analysis`. Set `audio=false` for visuals alone, or install Whisper for subtitles.
- **Video generation** · The desktop app returns a silent MP4 from `POST /v1/videos/generations` with an installed FastMetal or FastWan model.

Run `unset MICARUN_API_KEY` when you finish. Turn off the API when finished. The next session uses a new key. Do not save keys or invitation files in source control.

The desktop API implements a subset of OpenAI-style routes, including chat completions, stateless responses and embeddings. The caller executes tools. Real-time requests end with the session. For work that needs to survive a restart, submit a desktop job to `/v1/jobs` and keep its ID. The desktop retains up to 32 jobs and keeps completed results for seven days. See the [HTTP reference in Chinese](api.md) for speech, video, schemas and job examples.

## Embed in Swift

[Build the kits](#build-and-test) first. Each output directory contains the engine, SDK, CLI and a [standalone Swift example](../Examples/QuickStart/Sources/QuickStart/Example.swift). The text kit is enough for this example.

1. In your Swift package dependencies, add `.package(name: "MicaRunKit", path: "../MicaRunKit-Text/SDK")`. Adjust the relative path to the exported kit.
2. Add `.product(name: "MicaRunKit", package: "MicaRunKit")` to your app target's dependencies.
3. Copy `engine`, `ThirdParty` and `version.txt` into the app's `Contents/Resources`. Keep the directory layout and executable permissions. Use a separate writable Application Support directory for the app's data.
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

The SDK can persist text jobs. Video, the workspace and durable HTTP jobs belong to the desktop app. Use `supports` to check optional features before showing controls. See [profiles](../README.md#how-it-works) and the [Swift source](../SDK/Sources/MicaRunKit).

## Share one model

A standalone `micactl ask` starts a new host each time. To reuse a warm worker, open two terminals in the **same exported kit directory**. Pick a new connection file in a directory only you control.

**Terminal 1** starts the host and keeps it alive.

```sh
./micactl serve --connection "$HOME/.micarun-local.json"
```

**Terminal 2** connects to that host.

```sh
./micactl --connect "$HOME/.micarun-local.json" ask "Say hello."
./micactl --connect "$HOME/.micarun-local.json" status
```

Back in terminal 1, enter `status` to inspect the worker, `release` to unload idle workers and `stop` to close the endpoint and remove the connection file. The file contains credentials. After an abnormal exit, choose a fresh path if the old file remains.

For native clients, the owner can issue a short-lived invitation scoped to chat. Pass the invitation over a trusted private channel and keep the guest instance alive while sending requests.

```swift
@MainActor
func connectReader(to owner: MicaRuntime) async throws -> MicaRuntime {
    let grant = try await owner.invite(name: "Reader", scopes: [.chat], seconds: 60)
    return try MicaRuntime(invitation: grant)
}
```

Call `close()` on the guest when finished. Only the host manages the library and releases idle workers. Invitations issued through `POST /v1/runtime/invitations` are single-use and valid for up to 300 seconds. Rotating the API key revokes those invitations and their connections. Direct SDK invitations have an independent lifetime.

## Build and test

Use an Apple silicon Mac running macOS 14 or later, Xcode Command Line Tools, Swift 5.9+, Git, Python 3.11+ and [uv](https://docs.astral.sh/uv/getting-started/installation/). These tools are for **building**. End users can run the bundled engine offline.

```sh
xcode-select -p
swift --version
git --version
python3 --version
uv --version
```

If `uv` is already installed but the shell cannot find it, open a new terminal or add the directory containing the executable to `PATH`. For example, if `$HOME/.local/bin/uv` exists, run `export PATH="$HOME/.local/bin:$PATH"`.

```sh
git clone --branch v0.17.0 --depth 1 https://github.com/MaxForAI/MicaRun.git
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

The scratch path keeps Swift build products outside the exported kit so you can run `make kit-verify` again from the repository root. The CLI uses its own data directory by default. Pass `--data "/absolute/path"` before the command to use an isolated directory. The sample app uses temporary storage. You may omit `micactl`, SDK sources and examples from your shipping app. Review [third-party licenses](../licenses/README.md), sign the embedded executables and notarize your app before distribution. The [desktop release](https://github.com/MaxForAI/MicaRun/releases/tag/v0.17.0) is distributed separately.
