<p align="center">
  <img src="app/web/mark.svg" width="64" height="64" alt="">
</p>

<h1 align="center">MicaRun</h1>

<p align="center">
  <strong>An open-source local AI runtime for Apple silicon.</strong><br>
  Embed text and speech in a Mac app, or run text, speech and video from the desktop console.
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.17.0/MicaRun-0.17.0-full-arm64.dmg"><strong>Download for Mac</strong></a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="docs/integration.md">Swift SDK</a> ·
  <a href="#benchmarks">Benchmarks</a> ·
  <a href="#compare-runtimes">Compare runtimes</a> ·
  <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/tag/v0.17.0">v0.17.0</a> · macOS 14+ · Apple silicon ·
  <a href="LICENSE">Apache 2.0</a> ·
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.17.0/MicaRun-0.17.0-full-arm64.dmg.sha256">SHA-256</a>
</p>

**Two apps can use one copy of a model.** When a voice assistant needs a quick reply, MicaRun can pause a writing app’s background draft, answer the question and resume the draft. Idle workers unload automatically.

**MicaRunKit** lets a Swift app run offline on first launch. Each host is private by default. Invited clients can share the model, queue and memory budget. The **desktop console** adds document search, meeting notes and video tools. Both offer a local HTTP API.

## Quickstart

[Install the app](#try-the-desktop-app) · [Send an HTTP request](#call-the-local-api) · [Run without the GUI](#build-a-headless-app)

### Try the desktop app

1. [Download the signed and notarized DMG](https://github.com/MicaHub/MicaRun/releases/download/v0.17.0/MicaRun-0.17.0-full-arm64.dmg), drag MicaRun to Applications and open it.
2. Send a short greeting. The only bundled model is **Gemma 3 270M IT, 4-bit**. No account, Python install or model download is needed for this step.
3. Open **Model Library** for larger models. For everyday writing, try Qwen3 4B Instruct if it fits your Mac's memory budget.

> **Upgrading from v0.17 or earlier?** Older builds cannot follow the update redirect after the move to MicaHub. When a newer version is available, download its DMG from [Releases](https://github.com/MicaHub/MicaRun/releases/latest), save your work, quit MicaRun and replace the app in Applications.

### Call the local API

MicaRun supports a subset of OpenAI-compatible endpoints. In **Local API**, choose **Turn on API** and **Copy key**. In a terminal, run `read -rs MICARUN_API_KEY`, paste the key and press Return. Use the port shown in the app if it differs from `11439`.

```sh
curl -fsS http://127.0.0.1:11439/v1/chat/completions \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma3-270m-dwq","messages":[{"role":"user","content":"Say hello in one sentence."}],"max_tokens":48}'
```

Read `choices[0].message.content` in the response. The API listens only on this Mac. It is off by default and issues a fresh key each time you enable it.

[Stream text](docs/integration.md#local-http) · [Generate speech or process video](docs/integration.md#speech-and-video)

### Build a headless app

Build the developer kits from source. You’ll need Xcode Command Line Tools, Swift 5.9+, Git, Python 3.11+ and [uv](https://docs.astral.sh/uv/getting-started/installation/). The first build needs internet access. Check `uv --version` before you start. [Build prerequisites](docs/integration.md#build-and-test)

```sh
git clone --branch v0.17.0 --depth 1 https://github.com/MicaHub/MicaRun.git
cd MicaRun
make deps
make developer-kits
cd dist/MicaRunKit-Text
./micactl status
./micactl ask "Say hello in one sentence."
swift run --package-path Examples/QuickStart --scratch-path ../../.build/quickstart \
  -c release QuickStart "$PWD/engine" "Hello"
```

`status` should report zero workers on a fresh install. The first question loads the bundled model. The [Swift example](Examples/QuickStart/Sources/QuickStart/Example.swift) streams the reply and releases the idle worker. Both commands work with the desktop app closed.

[Embed the runtime in Swift](docs/integration.md#embed-in-swift) · [Connect two clients](docs/integration.md#share-one-model) · [Build and test](docs/integration.md#build-and-test)

## How it works

![A Swift app, micactl and a local HTTP client can share a MicaRun host. The scheduler checks memory, queues work and manages model workers.](docs/images/runtime-host.svg)

| Package | Included | Add as needed |
| --- | --- | --- |
| `MicaRunKit-Text` | Streaming chat, model selection, local quantization and resumable text jobs | Other MLX text models |
| `MicaRunKit-Speech` | Text features, macOS speech synthesis and Whisper transcription | Whisper models |
| `MicaRunKit` | Speech features plus neural voices, including streaming Fish and VoxCPM2 | Voice models and reference audio |
| Desktop console | Model library, chat, speech, document search, meetings, video analysis and generation, durable HTTP jobs | Whisper, neural voices and video models |

Choose a fixed precision or let **Auto** pick from installed variants. On compatible models, Auto can also lower precision on selected layers under memory pressure. Local quantization saves a separate copy and keeps the source files. The scheduler checks estimated model costs against a shared budget. Total macOS memory use can be higher.

## Benchmarks

All measurements below come from one **Apple M3 Pro with 36 GiB** of unified memory. Unless noted, latency is the wait for the first text chunk. [See methods and raw data](docs/benchmarks.md)

### What happens when a second app sends too much text?

Two clients shared Gemma 3 270M IT at 4-bit with a 4,096-token context. The guest sent a long prompt. We timed the host's next short request after either a successful guest response or a context error. Each cell is the median of three runs.

| Guest request | Host language | v0.16.0 | v0.17.0 |
| --- | --- | ---: | ---: |
| Within budget | English | 11.9 ms | 11.8 ms |
| Within budget | Chinese | 11.7 ms | 11.8 ms |
| Over budget | English | 1,372.8 ms | **11.5 ms** |
| Over budget | Chinese | 1,331.2 ms | **12.3 ms** |

After the error, v0.16 reloaded the worker in 6 of 6 trials. v0.17 kept it in all six. The time saved comes from avoiding a reload. [Test method and control runs](docs/benchmarks.md#context-errors)

### How much does a cached prefix save?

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
| **[MicaRun](docs/integration.md)** | Ship an offline Swift app with its own engine or call the local API | Share a model by invitation, give interactive work priority and release idle workers |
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

Detailed references in Chinese · [Swift and CLI](docs/runtime-kit.md) · [HTTP API](docs/api.md) · [Upgrades and model migration](docs/updates.md) · [Release notes](docs/v0.17.0.md) · [Version history](README.zh-CN.md#设计与版本)
