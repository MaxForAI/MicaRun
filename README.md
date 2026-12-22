<p align="center">
  <img src="app/web/mark.svg" width="64" height="64" alt="">
</p>

<h1 align="center">MicaRun</h1>

<p align="center">
  <strong>An open-source local AI runtime for Apple silicon.</strong><br>
  Embed text, speech and video in a Mac app. Use Swift, the CLI or a local HTTP API.
</p>

<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg"><strong>Download for Mac</strong></a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="#developer-kits">Developer kits</a> ·
  <a href="#benchmarks">Benchmarks</a> ·
  <a href="#compare-runtimes">Compare runtimes</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/tag/v0.18.0">v0.18.0</a> · macOS 14+ · Apple silicon ·
  <a href="LICENSE">Apache 2.0</a> ·
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg.sha256">SHA-256</a>
</p>

**Two apps can use one copy of a model.** When a voice assistant needs a quick reply, MicaRun can pause a writing app’s background draft, answer the question and resume the draft. Idle workers unload automatically.

**MicaRunKit** runs without the desktop console. Hosts are private by default. Invited clients share a model, a queue and a memory budget. The **desktop app** adds a model library, document search and meeting tools.

**New in [v0.18.0](https://github.com/MicaHub/MicaRun/releases/tag/v0.18.0)** · Download a ready-to-run developer kit, check whether a task fits before submitting it, and resume saved text, speech or video jobs after a restart. [Integration guide](docs/integration.md)

## Quickstart

[Desktop](#try-the-desktop-app) · [Command line](#run-without-the-gui) · [Local API](#call-the-local-api) · [Swift](docs/integration.md#embed-in-swift)

### Try the desktop app

1. [Download the signed and notarized DMG](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg), then drag MicaRun to Applications and open it. If you’re upgrading from v0.17 or earlier, save your work and quit the old app before replacing it. Older builds cannot follow the update redirect after the move to MicaHub.
2. Send a greeting. **Gemma 3 270M IT, 4-bit** is the only bundled model. No account, Python setup or extra model download is required.
3. Open **Model Library** to add models. For everyday writing, try Qwen3 4B Instruct if it fits your Mac’s memory budget.

### Run without the GUI

Download [MicaRunKit-Text](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip) and its [checksum](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip.sha256). Extract the ZIP, open Terminal in the folder containing `micactl` and run the following commands. macOS may need a network connection to verify the command-line tools on first launch.

```sh
shasum -a 256 --quiet -c MANIFEST.sha256
./micactl status
./micactl plan chat --persistent
./micactl ask "Say hello in one sentence."
```

A new library starts with `0 workers`. The plan checks the model and budget without loading weights. The first question loads Gemma. To reuse a worker across calls, use [`serve` and `--connect`](docs/integration.md#share-one-model) or pipe independent prompts into `./micactl ask --jsonl`.

### Call the local API

The desktop app supports a subset of OpenAI-compatible endpoints. In **Local API**, choose **Turn on API** and **Copy key**. In zsh or Bash, run `read -rs MICARUN_API_KEY` on its own, paste the key and press Return. Use the port shown in the app if it differs from `11439`.

```sh
curl -fsS http://127.0.0.1:11439/v1/chat/completions \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma3-270m-dwq","messages":[{"role":"user","content":"Say hello in one sentence."}],"max_tokens":48}'
```

Read `choices[0].message.content` in the response. The API listens only on this Mac. It is off by default and issues a fresh key each time you enable it.

[Stream text](docs/integration.md#local-http) · [Generate speech or process video](docs/integration.md#speech-and-video) · [Save and resume jobs](docs/integration.md#saved-jobs)

## Developer kits

Each ZIP includes a matching engine, Swift SDK, `micactl`, Gemma and a [runnable Swift example](Examples/QuickStart/Sources/QuickStart/Example.swift). Choose one kit.

| Download | Included | Add as needed |
| --- | --- | --- |
| [Text](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip) · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip.sha256) | Streaming chat, model selection, local quantization, shared scheduling and saved jobs | Other MLX text models |
| [Speech](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-Speech-0.18.0-arm64.zip) · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-Speech-0.18.0-arm64.zip.sha256) | Text features, macOS system voices and Whisper transcription | Whisper models |
| [Full](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-0.18.0-arm64.zip) · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-0.18.0-arm64.zip.sha256) | Speech features, neural voices, Apple Vision video analysis, subtitles and video generation | Fish, VoxCPM2, Whisper, FastMetal or FastWan weights |

To run the Swift sample with Swift 5.9+ in an extracted kit, use a separate build directory.

```sh
swift run --package-path Examples/QuickStart --scratch-path ../MicaRunExampleBuild \
  -c release QuickStart "$PWD/engine" "Hello"
```

[Embed the runtime](docs/integration.md#embed-in-swift) · [Build from source](docs/integration.md#build-and-test) · [Release files](https://github.com/MicaHub/MicaRun/releases/tag/v0.18.0)

## How it works

![A Swift app, micactl and a local HTTP client can share a MicaRun host. The scheduler checks memory, queues work and manages model workers.](docs/images/runtime-host.svg)

Choose a fixed precision or let **Auto** pick from installed variants. On compatible models, Auto can lower precision on selected layers under memory pressure. Local quantization keeps the original weights. The scheduler checks estimated model costs against a shared budget. Total macOS memory use can be higher.

In the full kit, `./micactl plan video --persistent` checks whether a saved video analysis job can run. Add `--audio` to include subtitles. A plan describes conditions now. The scheduler checks resources again on submission.

## Benchmarks

All measurements below come from one **Apple M3 Pro with 36 GiB** of unified memory. [Methods, controls and data](docs/benchmarks.md)

### What happens when a client stops generating?

A second client asked a short question immediately after the first client stopped. Across HTTP disconnects and desktop stops, v0.17.0 reloaded the worker in **24 of 24** trials. The first v0.18.0 test build reloaded it in **0 of 24**. Build 1802 repeated the test with no reloads.

| Build 1802 · English | HTTP disconnect | Desktop stop |
| --- | ---: | ---: |
| Gemma 3 270M IT | 46.88 ms | 27.73 ms |
| Qwen3 4B Instruct | 174.63 ms | 140.60 ms |

Each cell is the median wait for the second client’s first text chunk over three trials. These runs measure recovery after interruption. [English and Chinese samples](docs/benchmarks.md#interruption-and-recovery) · [Build 1802 data](docs/measurements/runtime-18-1802.json)

### How much does a cached prefix save?

The v0.17 test used Qwen3 4B Instruct at 4-bit.

![Qwen3 4B first-text latency with and without reuse of 512 prefix tokens. All four measurements are lower with caching. See the data table in the benchmark report.](docs/images/prefix-latency.svg)

On warm English requests, reusing 512 tokens cut Qwen3 4B’s median wait from **1,697.7 to 938.3 ms**. After unloading, an SSD hit still requires loading the weights. It helped Qwen3 4B in both languages. For Gemma 270M in English, the median rose from 1,468.6 to 1,501.7 ms. [All cache measurements](docs/benchmarks.md#prefix-reuse)

### Memory, speech and model choice

| Other measurements | Result | Evidence |
| --- | --- | --- |
| Two clients, one model · v0.16 | Combined worker memory fell from 1,295 to 644.6 MiB when sharing | [Memory test](docs/benchmarks.md#sharing-a-worker) |
| Mixed traffic for 20 minutes · v0.17 | 800 requests, 200 background resumes, zero workers left after idle eviction | [Soak test](docs/benchmarks.md#mixed-traffic) |
| Foreground text and system speech · v0.17 | English first text in 129 ms, first PCM audio in 237 ms | [Interactive test](docs/benchmarks.md#speech-and-foreground-work) |
| Qwen3 4B vs 8B · v0.14 | 42.28 vs 24.53 tok/s in English, with both passing 16 of 20 short checks across four languages | [Model test](docs/benchmarks.md#choosing-a-model) |

[Full benchmark tables and reproduction steps](docs/benchmarks.md) · [Five models across four languages](docs/benchmarks.md#choosing-a-model) · [Raw v0.17 results](docs/measurements/runtime-17.json)

## Compare runtimes

If your users should be able to open a Mac app and ask a question offline, start with the text kit. For other deployment needs, compare the workflows below. Links point to each project’s documentation. The timings above cover MicaRun only.

| Runtime | Typical workflow | Scheduling and memory |
| --- | --- | --- |
| **[MicaRun](docs/integration.md)** | Ship a Swift app with text, speech and video or call a local API | Share a model by invitation, give interactive work priority and release idle workers |
| [Ollama](https://docs.ollama.com/cli) | Run models in a terminal or call the [chat API](https://docs.ollama.com/api/chat) from a script | [Parallel requests and per-call `keep_alive`](https://docs.ollama.com/faq) |
| [LM Studio](https://lmstudio.ai/docs/app) | Try GGUF or MLX in a GUI or use headless `llmster` with [SDKs and HTTP](https://lmstudio.ai/docs/developer) | [Load on demand, set idle timeouts and evict unused models](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict) |
| [oMLX](https://github.com/jundot/omlx) | Serve long, repeated prompts from a Mac menu bar app | [Continuous batching](https://github.com/jundot/omlx#continuous-batching) and a KV cache across RAM and SSD |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | Link a C/C++ library for GGUF inference or use its HTTP server | [Parallel decoding and continuous batching](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) |
| [LocalAI](https://localai.io/) | Host text, image, speech and video backends behind one API | [Idle timers, model eviction and memory controls](https://localai.io/docs/administration/runtime-settings/index.html) |
| [Lemonade](https://github.com/lemonade-sdk/lemonade) | Serve text, images and speech on a range of devices | [Limit loaded models by type and evict the least recently used](https://lemonade-server.ai/docs/guide/configuration/multi-model/) |

## Privacy and distribution

- Inference runs locally. Fetching models and checking for updates use the network. The local API never downloads a missing model on request.
- SSD prefix caching is opt-in. Cached data can contain sensitive information and has no separate encryption. The cache holds up to 24 entries and 512 MiB in total. Entries expire after 24 hours. Turning off writes leaves existing entries until you clear them or they expire.
- The [Apache 2.0 license](LICENSE) covers MicaRun source code. The bundled Gemma weights have [separate terms](https://gemma.ai/resources/terms/) and [use restrictions](https://gemma.ai/resources/prohibited-use/). Review the [third-party notices](licenses/README.md) before distributing a kit.

## Documentation

[Integration guide](docs/integration.md) · [Benchmark report](docs/benchmarks.md) · [Release downloads](https://github.com/MicaHub/MicaRun/releases) · [Contributing](CONTRIBUTING.md)

Detailed references in Chinese · [Swift and CLI](docs/runtime-kit.md) · [HTTP API](docs/api.md) · [Upgrades and model migration](docs/updates.md) · [Build 1802 test report](docs/v0.18.0-1802.md) · [Version history](README.zh-CN.md#设计与版本)
