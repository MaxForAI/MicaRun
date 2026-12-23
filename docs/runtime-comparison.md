# Runtime comparison notes

[English](../README.md#compare-runtimes) · [简体中文](../README.zh-CN.md#项目对比) · [日本語](../README.ja.md#他のランタイムとの比較) · [한국어](../README.ko.md#런타임-비교)

Reviewed 23 December 2026 (UTC) for **MicaRun v0.18.0**. The grid compares project documentation and public implementations. Some projects document features ahead of a release. The [benchmarks](benchmarks.md) measure MicaRun on one Mac.

- ✅ The project describes or implements the workflow. A supported backend, a particular model or an opt-in setting may be required.
- ❌ We found no matching workflow in the sources below. A custom client or a community extension may still provide it.

The Mac library and bundled model rows refer to macOS distribution. Other rows count a documented configuration on any supported platform. Check backend availability before choosing a runtime for a particular device.

## What counts

| Feature | What a developer can do |
| :--- | :--- |
| Pause drafts for chat | Submit a live question while a background answer is already streaming. The runtime pauses the draft, answers the question and automatically resumes the draft. Queue ordering, parallel decoding and eviction on a full cache are separate behaviors. |
| Resume after restart | Continue interrupted text generation from saved progress after the runtime restarts. Keeping only completed turns or reusing a prompt cache is insufficient. |
| Adaptive precision | Let memory pressure trigger a temporary reduction in weight precision on selected layers during generation. The runtime can restore precision when memory recovers. Offline conversion and KV compression are separate features. |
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

In the [v0.18.0 release test](https://github.com/MicaHub/MicaRun/releases/tag/v0.18.0), an invited client started generating text with Gemma 3 270M IT. After the first chunk, the host asked a short question. The [test script](../tools/kit_soak.py#L26-L56) checked that the draft resumed and its streamed text matched the finished answer. All 200 rounds passed on one M3 Pro with 36 GiB. The [two-client memory test](benchmarks.md#sharing-a-worker) used an earlier build.

- The [Swift kit](integration.md#embed-in-swift) can [share a loaded model](integration.md#share-one-model) with another app by invitation. The app and all three kits include Gemma. [Text imports](../runtime/micarun/imported.py) use MLX weights.
- [Saved jobs](integration.md#saved-jobs) can resume from committed tokens. Reopen the same data directory and keep the job key. Ordinary HTTP streams end with the session.
- The [memory policy](../runtime/micarun/elastic.py#L18-L54) adjusts eligible layers on calibrated models in Auto mode. A fixed precision disables this. [Calibration measurements](v0.14.0.md#逐层校准和精度保护) illustrate the quality trade-off.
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
