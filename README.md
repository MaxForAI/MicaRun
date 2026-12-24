<p align="center">
  <img src="app/web/mark.svg" width="60" height="60" alt="">
</p>

<h1 align="center">MicaRun</h1>

<p align="center">
  <strong>Share one loaded AI model across Mac apps.</strong><br>
  An open-source local AI runtime for Apple silicon. Embed text, speech and video with Swift, the CLI or a local API.
</p>

<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip"><strong>Get the Text kit</strong></a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="docs/integration.md#embed-in-swift">Swift SDK</a> ·
  <a href="#local-api">Local API</a> ·
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg">Download the Mac app</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/tag/v0.19.0">v0.19.0</a> · macOS 14+ · Apple silicon ·
  <a href="LICENSE">Apache 2.0</a> ·
  <a href="licenses/README.md">Model terms</a>
</p>

A writing app is drafting in the background. A second app needs a quick reply. **MicaRun can pause the draft, answer the question using the same model, then resume the draft.** Apps share by invitation. Idle workers unload automatically.

![Two invited apps take turns on one worker. The draft pauses while a question is answered, resumes and finishes, then the model unloads after idle time.](docs/images/handoff-19.svg)

On an M3 Pro, [sharing Gemma across two clients](docs/benchmarks.md#sharing-one-copy) cut combined worker memory by **49.9%** (1,296.4 → 649.9 MiB). In a separate [20-minute test](docs/benchmarks.md#signed-text-kit), drafts resumed in **200/200 rounds**. Both tests used the signed v0.19 Text kit.

[MLX · GGUF · Apple Foundation Models](#models-and-precision) · [Developer kits](#developer-kits) · [Benchmarks](#benchmarks) · [Compare runtimes](#compare-runtimes)

## Quickstart

Download the [Text kit ZIP](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip) and its [SHA-256 file](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip.sha256) into a new folder and open Terminal there. Run the commands in order. Stop if either check fails. The kit includes **Gemma 3 270M IT, 4-bit** for a first offline reply. macOS may need a connection for its first security check.

```sh
shasum -a 256 -c MicaRunKit-Text-0.19.0-arm64.zip.sha256
ditto -x -k MicaRunKit-Text-0.19.0-arm64.zip .
cd MicaRunKit-Text
shasum -a 256 --quiet -c MANIFEST.sha256
./micactl plan chat
./micactl ask "Say hello in one sentence."
```

`plan` checks the current memory budget without loading weights. `ask` starts a private host for one reply. You can run both without opening MicaRun or installing Python.

### Connect two clients to one host

Open two terminals in `MicaRunKit-Text`. **Terminal 1** starts the host. Use a new file in a private directory. It contains credentials. Wait for `Ready`.

```sh
./micactl serve --connection "$HOME/.micarun-demo.json"
```

**Terminal 2** sends two requests from separate CLI processes and checks the host.

```sh
host="$HOME/.micarun-demo.json"
./micactl --connect "$host" ask "Name a planet."
./micactl --connect "$host" ask "Name a moon."
./micactl --connect "$host" status
```

On a fresh library, look for `warm gemma3-270m-dwq` and a single worker. In Terminal 1, type `release` to unload idle models, then `stop` to close the host and remove the connection file. This demo shows reuse. [The handoff test](docs/benchmarks.md#signed-text-kit) runs overlapping requests.

## Developer kits

| Download | Built in | Optional downloads |
| --- | --- | --- |
| [**Text**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip) · 248 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip.sha256) | Streaming chat, model import, shared scheduling and saved jobs | MLX models or compatible GGUF files |
| [**Speech**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Speech-0.19.0-arm64.zip) · 249 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Speech-0.19.0-arm64.zip.sha256) | Text plus macOS voices and Whisper transcription | Whisper weights for transcription |
| [**Full**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-0.19.0-arm64.zip) · 270 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-0.19.0-arm64.zip.sha256) | Speech plus neural voices, Apple Vision video analysis, subtitles and video generation | Fish, VoxCPM2, Whisper and video weights as needed |

Each kit includes the engine, Swift SDK, `micactl`, Gemma and [a sample app](Examples/QuickStart/Sources/QuickStart/Example.swift). With Swift 5.9+, run this from an extracted kit.

```sh
swift run --package-path Examples/QuickStart --scratch-path ../MicaRunExampleBuild \
  -c release QuickStart "$PWD/engine" "Say hello in one sentence."
```

[Embed in Swift](docs/integration.md#embed-in-swift) · [Invite a client](docs/integration.md#share-one-model) · [Save and resume jobs](docs/integration.md#saved-jobs) · [Build from source](docs/integration.md#build-and-test)

## Desktop app

[Download the signed and notarized DMG](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg) · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg.sha256). Drag MicaRun to Applications. Open **Model Library** to import models, compare precision or see what fits before downloading. The desktop app also includes document search and meeting tools.

**Upgrading** · v0.18 supports in-app updates. On v0.17 or earlier, save your work, quit and install the new DMG manually. Keep your library. On v0.11 or v0.12, save the old app or DMG first to [import its bundled models offline](docs/updates.md).

## Local API

In the desktop app, open **Local API**, turn it on and copy the key. In zsh or Bash, run `read -rs MICARUN_API_KEY` by itself, paste the key and press Return. Use the port shown in the app.

```sh
curl -fsS http://127.0.0.1:11439/v1/chat/completions \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma3-270m-dwq","messages":[{"role":"user","content":"Say hello in one sentence."}],"max_tokens":48}'
```

Read `choices[0].message.content`. The API is local to this Mac, off by default and uses a fresh key when enabled. See [OpenAI-compatible endpoints](docs/integration.md#local-http) and [speech and video](docs/integration.md#speech-and-video).

## Models and precision

| Text engine | What you can run | Precision and recovery |
| --- | --- | --- |
| **MLX** | Bundled Gemma and compatible MLX directories | Local quantization and calibrated layer adjustments on supported models. Saved text jobs can resume. |
| **GGUF** · llama.cpp | Supported single or split GGUF files | Uses the file’s weights. Supports KV controls and saved text jobs. No GGUF requantization. |
| **Apple Foundation Models** | System model on macOS 26+ when Apple Intelligence is ready | Live chat only. macOS manages precision. |

**New in v0.19** · Auto can switch a compatible MLX or GGUF chat from 16-bit to 8-bit KV cache once mid-reply if the same context still fits. This can pause output and change later tokens. Weight precision is separate. Fixed KV settings stay fixed. [How it works](docs/integration.md#choose-a-text-engine)

<details>
<summary>See Auto catch a quality regression in one language</summary>

A local Qwen3 0.6B check scored 6/24 with both cache formats. KV8 gained one Japanese answer and lost one Korean rewrite. Auto avoided KV8 for Korean after this test. Manual selection remained available. [Test data](docs/measurements/precision-1907.json)

<img src="docs/images/quality-19.png" width="570" alt="The model library compares four languages and flags the Korean rewrite that regressed under KV8.">

</details>

## Benchmarks

Apple M3 Pro · 36 GiB · macOS 27.3. [Methods and raw results](docs/benchmarks.md). All figures measure MicaRun.

| Test | Result | What it measures |
| --- | --- | --- |
| [Signed Text kit](docs/benchmarks.md#signed-text-kit) · 1907 | **800 requests**, 200 drafts resumed, 0 workers after idle eviction | 20 minutes with Gemma 3 270M IT and four client requests per round |
| [GGUF handoff](docs/benchmarks.md#gguf-handoff) · v0.19 development | **500 → 62 ms** EN · **521 → 63 ms** ZH | Median time to first text over three runs per language with Qwen3 0.6B. Reloading weights vs keeping them loaded. |
| [32K window](docs/benchmarks.md#memory-and-prefill) · v0.19 development | MLX **4.62 → 3.51 GiB** · GGUF **3.72 → 2.08 GiB** | Median sampled worker peak over three runs at KV16 and KV8. Prefill took longer at KV8. |
| [Mid-reply budget cut](docs/benchmarks.md#live-kv-switch) · 1905 → 1906 | **0/12 → 12/12** replies completed | Controlled test where only the 8-bit cache fit. This measures recovery under a specific limit. |

[Model selection](docs/benchmarks.md#choosing-a-model) · [SSD prefix reuse](docs/benchmarks.md#prefix-reuse) · [Speech latency](docs/benchmarks.md#speech-and-foreground-work) · [Reproduce the tests](docs/benchmarks.md#reproduce-the-results)

## Compare runtimes

✅ Documented · ◐ Separate backend · ❌ Outside the stated scope · — Unconfirmed. [Criteria and project sources](docs/runtime-comparison.md)

| Feature | **[MicaRun](docs/integration.md)** | Ollama | LM Studio | oMLX | llama.cpp | LocalAI | Lemonade |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Pause a draft for chat** | ✅ | — | — | — | — | — | — |
| **Resume partial text after restart** | ✅ | — | — | — | — | ✅ | ❌ |
| **Adjust layer weights live** | ✅ | — | — | — | — | — | — |
| Embed with Swift | ✅ | — | — | — | ✅ | — | — |
| Chat weights included | ✅ | ❌ | ❌ | ❌ | ❌ | — | — |
| Generate video | ✅ | — | — | — | — | ✅ | ✅ |
| Speech in and out | ✅ | ✅ | — | ✅ | ✅ | ✅ | ✅ |
| Reuse KV after unload | ✅ | ✅ | ❌ | ✅ | ✅ | ✅ | ✅ |
| Unload idle models | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Chat Completions API | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| GGUF text | ✅ | ✅ | ✅ | ◐ | ✅ | ✅ | ✅ |

The first three rows concern a live draft, a saved job and individual model layers. MicaRun can adjust weights on calibrated MLX layers. Feature availability depends on the backend, model and platform.

## Privacy and distribution

- Inference runs locally. Model downloads and update checks use the network. API requests never download missing models.
- SSD prefix caching is opt-in. Entries may contain sensitive data and have no separate encryption. Turning off writes leaves existing entries until cleared or expired. [Limits and controls](docs/benchmarks.md#prefix-reuse)
- [Apache 2.0](LICENSE) covers the source. Review the [Gemma terms](https://gemma.ai/resources/terms/), [use restrictions](https://gemma.ai/resources/prohibited-use/) and [third-party notices](licenses/README.md) before distributing.

## Documentation

[Integration guide](docs/integration.md) · [Benchmarks](docs/benchmarks.md) · [Release notes](https://github.com/MicaHub/MicaRun/releases/tag/v0.19.0) · [Contributing](CONTRIBUTING.md)

Chinese references · [Swift and CLI](docs/runtime-kit.md) · [HTTP API](docs/api.md) · [Build 1907](docs/v0.19.0.md) · [Version history](README.zh-CN.md#设计与版本)
