# Runtime comparison notes

[English](../README.md#compare-runtimes) · [简体中文](../README.zh-CN.md#项目对比) · [日本語](../README.ja.md#他のランタイムとの比較) · [한국어](../README.ko.md#런타임-비교)

The matrix compares **MicaRun v0.19.0** with public documentation and code reviewed on 23 December 2026 (UTC). Links to other projects are snapshots where available. A source tree may contain features ahead of the latest binary. The [benchmark report](benchmarks.md) measures MicaRun on one Mac.

- ✅ The project describes or implements the workflow. A supported backend, a particular model or an opt-in setting may be required.
- ◐ The documented path requires a separate engine, as with oMLX and Splash for GGUF.
- ❌ The documented workflow falls outside the criterion, for example when a restarted step generates the reply from the beginning.
- — The sources below do not establish this workflow. A newer release, custom client or extension may support it.

The Swift and bundled-weight rows refer to the standard macOS distribution. Other rows include documented setups on any supported platform. For MicaRun, speech and video refer to the desktop app or the corresponding kit. Check OS, hardware and model requirements before choosing a runtime.

## What counts

| Feature | What a developer can do |
| :--- | :--- |
| Pause a draft for chat | Submit a live question while a background answer is already streaming. The runtime pauses the draft, answers the question and automatically resumes the draft. Queue ordering, parallel decoding and eviction on a full cache are separate behaviors. |
| Resume partial text after restart | Continue interrupted text generation from saved progress after the runtime restarts. Keeping only completed turns or reusing a prompt cache is insufficient. |
| Adjust layer weights live | Let memory pressure trigger a temporary reduction in weight precision on selected layers during generation. The runtime can restore precision when memory recovers. Offline conversion and KV compression are separate features. |
| Swift library for Mac | Bundle the engine using a project-supplied Swift package or an Apple framework with a documented Swift integration. Community clients and calls over HTTP alone are outside this row. |
| Chat model included | Get usable local chat weights with the standard Mac download, without a separate model fetch or a custom repack. |
| Video generation | Generate new video frames from a prompt. Video input, analysis and subtitles alone are insufficient. |
| Speech input & output | Use local transcription and speech synthesis through the runtime. The two directions can use different models. |
| Reuse KV after reload | Save the model’s key/value state and reuse it for a matching prompt after unloading and reloading the weights. Explicit save and restore count. |
| Unload idle models | Configure automatic release of idle model weights after a timeout. |
| Chat Completions API | Send a local chat request to `/v1/chat/completions`. Supported fields vary by project. |
| GGUF text models | Run a text model from GGUF through the runtime or a documented backend. |

## Evidence by project

### MicaRun

On the [signed v0.19 Text kit](benchmarks.md#signed-text-kit), an invited client started a draft using Gemma 3 270M IT. After its first chunk, the host asked a short question while HTTP and CLI requests arrived. The [test](../tools/kit_soak.py#L26-L56) checked every draft resumed and its streamed text matched the completed answer. See [worker memory](benchmarks.md#sharing-a-worker) and [GGUF handoff](benchmarks.md#gguf-handoff) for separate tests.

- The [Swift kit](integration.md#embed-in-swift) can [share a loaded model](integration.md#share-one-model) by invitation. The app and all three kits include Gemma. They support [MLX directories](../runtime/micarun/imported.py), [GGUF files and the optional macOS model](../runtime/micarun/native_chat.py). The [llama.cpp worker](../tools/llama_build.py) ships in each kit. See [engine requirements](integration.md#choose-a-text-engine).
- [Saved text jobs](integration.md#saved-jobs) on MLX or GGUF can resume from committed tokens. Reopen the same data directory and keep the job key. Apple Foundation Models and ordinary HTTP streams support live sessions only.
- The [memory policy](../runtime/micarun/elastic.py) adjusts eligible MLX layers on calibrated models in Auto mode. Fixed weight precision disables this behavior. [KV switching](benchmarks.md#live-kv-switch) is a separate capability on compatible MLX and GGUF chat models.
- [SSD prefix reuse](benchmarks.md#prefix-reuse) is opt-in. The [full kit](integration.md#speech-and-video) supports speech and video generation with the required weights. [Idle eviction](benchmarks.md#mixed-traffic) releases workers.

### Ollama

The [CLI](https://docs.ollama.com/cli) downloads models. Ollama lists [Python and JavaScript libraries](https://github.com/ollama/ollama/blob/01e16e34323215cfaa20e58ff1bac4785997b9c7/README.md#L41-L46) and a [community Swift client](https://github.com/ollama/ollama/blob/01e16e34323215cfaa20e58ff1bac4785997b9c7/README.md#L252). See [GGUF imports](https://docs.ollama.com/import), [chat compatibility](https://docs.ollama.com/api/openai-compatibility), [audio input](https://docs.ollama.com/capabilities/audio) and [speech output](https://docs.ollama.com/capabilities/speech). The [FAQ](https://docs.ollama.com/faq) covers parallel requests and `keep_alive`. The MLX runner has a [checkpoint restart and restore test](https://github.com/ollama/ollama/blob/01e16e34323215cfaa20e58ff1bac4785997b9c7/mlxrunner/checkpoint_test.go#L69-L133).

### LM Studio

The [app guide](https://lmstudio.ai/docs/app) describes downloading GGUF and MLX models. See the [SDKs](https://lmstudio.ai/docs/developer), [API routes](https://lmstudio.ai/docs/developer/openai-compat), [continuous batching](https://lmstudio.ai/docs/app/advanced/parallel-requests) and [idle eviction](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict). The [MLX disk cache](https://lmstudio.ai/blog/mlx-engine-agentic-workloads) reuses prefixes while a model is loaded and clears its index on unload.

### oMLX

The [server guide](https://github.com/jundot/omlx/blob/afdf706e904599741c600d87d135a55014186df9/README.md) covers the first model download, continuous batching, SSD cache reuse across restarts, idle timeouts and chat. See the [audio routes](https://github.com/jundot/omlx/blob/afdf706e904599741c600d87d135a55014186df9/omlx/api/audio_routes.py#L5-L9) for transcription and synthesis. [Splash](https://github.com/jundot/omlx/blob/afdf706e904599741c600d87d135a55014186df9/docs/Splash.md) is a separate engine for supported GGUF models. [oQ conversion](https://github.com/jundot/omlx/blob/afdf706e904599741c600d87d135a55014186df9/docs/admin-api.md) creates quantized weights.

### llama.cpp

The project publishes a [Swift-compatible XCFramework](https://github.com/ggml-org/llama.cpp/blob/5c9cd370bbf6c9fa4aaf4a73fd28c89df47d6098/docs/xcframework.md) and loads [GGUF models](https://github.com/ggml-org/llama.cpp/blob/5c9cd370bbf6c9fa4aaf4a73fd28c89df47d6098/docs/models.md). Its [server](https://github.com/ggml-org/llama.cpp/blob/5c9cd370bbf6c9fa4aaf4a73fd28c89df47d6098/tools/server/README.md) provides chat, real-time transcription, speech synthesis, an optional disk prompt cache and idle sleep. [KV preemption](https://github.com/ggml-org/llama.cpp/blob/5c9cd370bbf6c9fa4aaf4a73fd28c89df47d6098/tools/server/README.md#L176) responds to a full cache.

### LocalAI

[Request priority](https://github.com/mudler/LocalAI/blob/d1b74a3ca79951de4858d57a47ba9df879e951af/docs/content/models/capabilities/text/text-generation.md#L74-L103) affects waiting requests. The [paged backend](https://github.com/mudler/LocalAI/blob/d1b74a3ca79951de4858d57a47ba9df879e951af/docs/content/models/capabilities/text/text-generation.md#L909-L913) can also pause work when its KV pool fills. [Chat recovery](https://github.com/mudler/LocalAI/blob/d1b74a3ca79951de4858d57a47ba9df879e951af/docs/content/administration/chats-deployment.md#L120-L124) can continue a partially saved reply after restart. See [models and APIs](https://github.com/mudler/LocalAI/blob/d1b74a3ca79951de4858d57a47ba9df879e951af/README.md), [video generation](https://localai.io/docs/models/capabilities/vision/video-generation/), [disk prompt caching](https://localai.io/docs/models/disk-prompt-cache/) and the [idle watchdog](https://localai.io/docs/advanced/vram-management/).

### Lemonade

Lemonade [restores a job after a restart](https://github.com/lemonade-sdk/lemonade/blob/734ab44e2622abb8f6a496ba1c9ff02e4c17ec66/docs/dev/job-system.md#L176-L191) and runs its interrupted step again. A chat step starts over, so this falls outside the partial-reply criterion. The [server](https://github.com/lemonade-sdk/lemonade) supports GGUF, [chat and speech](https://lemonade-server.ai/docs/api/openai/), [video jobs](https://lemonade-server.ai/docs/api/lemonade/) and [idle eviction](https://lemonade-server.ai/docs/guide/configuration/multi-model/). Its [llama.cpp slot API](https://github.com/lemonade-sdk/lemonade/blob/734ab44e2622abb8f6a496ba1c9ff02e4c17ec66/docs/api/llamacpp.md#L385-L404) supports explicit cache save and restore. Developers can [bundle the service](https://github.com/lemonade-sdk/lemonade/blob/734ab44e2622abb8f6a496ba1c9ff02e4c17ec66/docs/embeddable/README.md) and [add their own weights](https://github.com/lemonade-sdk/lemonade/blob/734ab44e2622abb8f6a496ba1c9ff02e4c17ec66/docs/embeddable/models.md) to an installer.
