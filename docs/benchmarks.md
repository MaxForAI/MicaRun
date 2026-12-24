# MicaRun benchmarks

[Home](../README.md) · [Run the tests](#reproduce-the-results) · [Signed kit data](measurements/kit-1907.json) · [Build 1802 data](measurements/runtime-18-1802.json) · [v0.17 data](measurements/runtime-17.json) · [中文测试说明](v0.19.0.md)

These are measurements from an **Apple M3 Pro with 36 GiB of unified memory**. The v0.19, v0.18 and v0.17 runs used macOS 27.3. Each section identifies the build, model and workload. Older tests show how particular design choices behaved on that hardware. EN and ZH refer to English and Chinese. The [runtime comparison](../README.md#compare-runtimes) covers features only.

| Question | Measurement |
| --- | --- |
| Can two apps share one loaded model? | [Signed v0.19 kit](#signed-text-kit) and [worker footprints](#sharing-one-copy) |
| How long does a foreground question wait? | [GGUF handoff](#gguf-handoff) |
| What does lower KV precision change? | [Memory and prefill](#memory-and-prefill), [live switching](#live-kv-switch) and [quality](#precision-and-quality) |
| What happens when a user stops generation? | [Interruption and recovery](#interruption-and-recovery) |
| Can a saved job crowd out a chat? | [Queue capacity and file export](#saved-jobs-and-live-requests) |
| Can one app disrupt another? | [Context errors](#context-errors) and [sharing a worker](#sharing-a-worker) |
| Will a long repeated prompt start faster? | [Memory and SSD prefix reuse](#prefix-reuse) |
| How does the runtime handle interruptions? | [Mixed traffic](#mixed-traffic) and [foreground handoff](#foreground-handoff) |
| When will a voice client get audio? | [Interactive and neural speech](#speech-and-foreground-work) |
| Which model fits this Mac? | [Five models, four languages](#choosing-a-model) |

**Reading the numbers.** First text measures the time from submitting a request to receiving the first text chunk. Lower is better. Generation speed is measured in tokens per second. Worker memory excludes the host, the UI and unrelated apps. MiB and GiB use powers of 1,024. GB uses powers of 1,000.

## Signed Text kit

**v0.19.0 · build 1907 · Gemma 3 270M IT · MLX 4-bit**. We extracted the signed Text ZIP, checked the SHA-256 file and verified its file manifest. We used disposable libraries on one M3 Pro. The Mac also handled local build and documentation work during the run. Treat latency as an observation on this machine. [Signed kit data](measurements/kit-1907.json) · [Test script](../tools/kit_soak.py)

| 20-minute mixed workload | Observed result |
| --- | ---: |
| Rounds completed with a resumed draft | **200 / 200** |
| Client requests, four per round | 800 |
| Individual resume events | 201 |
| Extra guest cancellations, one every five rounds | 40 |
| API key rotations, old key rejected each time | 20 |
| Median foreground first text, English / Chinese | 23.95 ms / 23.53 ms |
| Sampled worker footprint, first ten vs last ten medians | 668.0 MiB → 673.9 MiB |
| Workers after the idle check | **0** |

Each round began with a background draft from an invited client. After the first text chunk, the owner, HTTP client and Swift CLI sent short requests. The test required at least one resume per draft, checked that streamed text matched each completed reply and confirmed that guest sessions drained. One draft can yield more than once. The extra cancellations are counted separately from the four requests per round. English and Chinese rounds alternated at a target interval of six seconds. The test observed zero workers 28.91 seconds after it began the idle check and confirmed the library was released. It did not enable SSD caching.

### Sharing one copy

The two clients used the same model, prompt and 24 GiB scheduling budget per host. They alternated requests after warm-up. Each figure is the median of three observations. Private hosts use two processes for inference. A guest with chat permission reuses the owner's worker. [Reproduction code](../tools/kit_bench.py#L43-L85)

| v0.19.0 signed Text kit | Combined worker footprint | Combined host footprint | Workers after release |
| --- | ---: | ---: | ---: |
| Two private hosts | 1,296.4 MiB | 53.4 MiB | 0 |
| One shared host | **649.9 MiB** | 27.0 MiB | 0 |

Across this sample, sharing reduced the sum of worker footprints by **49.9%**. Shared pages, file caches and GPU allocations affect system memory differently. The [v0.16 measurement](#sharing-a-worker) used an earlier build.

### Warm generation and admission

The same Text kit generated 128 tokens per request after a warm-up for each language. The six replies matched the corresponding language's first reply within this test. The rate covers decoding after prefill. The bundled 270M model is intended for first use and diagnostics. Larger writing models have different speeds and memory needs.

| Language | Decode rate in three runs, tok/s | Median tok/s | Median first text |
| --- | --- | ---: | ---: |
| Chinese | 453.37 / 452.01 / 450.40 | 452.01 | 15 ms |
| English | 449.35 / 451.80 / 454.16 | 451.80 | 15 ms |

A separate scheduler test rejected this model under a 512 MiB cap before starting a worker. Under a 1,100 MiB cap the model answered and released the worker. These are scheduling limits on the same 36 GiB Mac. They do not specify the RAM needed to run macOS.

## GGUF handoff

**v0.19 development · build 1901** · Qwen3 0.6B Q4_K_M · 4K window · 8-bit KV · greedy decoding. Two clients used the same model. The first implementation exited the worker when another client interrupted the draft. The revised implementation kept read-only weights, discarded the request context and rebuilt the draft from committed tokens. We measured how long the foreground client waited for its first text chunk.

| Language | Reload worker, three trials in ms | Keep worker, three trials in ms | Medians |
| --- | --- | --- | --- |
| English | 556 / 500 / 494 | 58 / 62 / 80 | **500 → 62 ms** |
| Chinese | 521 / 547 / 462 | 57 / 68 / 63 | **521 → 63 ms** |

In all six revised trials the foreground client reused the worker and the resumed draft matched its uninterrupted 224-token reference. This measures handoff for the same model. Cold starts and model changes can still require loading weights. [Handoff trials](measurements/runtime-19-local.json) · [Full protocol](v0.19.0.md#同一模型让行)

## Memory and prefill

**v0.19 development · build 1901** · Qwen3 0.6B, MLX 4-bit and GGUF Q4_K_M. We compared KV formats within each conversion. Each cell is the median of three trials. The 8K window used 8,006 input tokens and the 32K window used 32,582. Sampled physical worker footprint is a lower bound on a process peak.

| Engine and window | KV16 peak | KV8 peak | Drop | Prefill, KV16 → KV8 |
| --- | ---: | ---: | ---: | ---: |
| MLX 8K | 2.07 GiB | 2.02 GiB | 2.5% | 4.83 → 6.20 s |
| MLX 32K | 4.62 GiB | 3.51 GiB | 24.0% | 47.67 → 74.39 s |
| GGUF 8K | 1.07 GiB | 0.66 GiB | 38.1% | 5.11 → 4.45 s |
| GGUF 32K | 3.72 GiB | 2.08 GiB | 44.0% | 63.93 → 67.58 s |

At 32K both engines used less memory and took longer to process the prompt. Weights and templates differ across the conversions. [Per-run records](measurements/runtime-19-local.json)

## Live KV switch

In a controlled test we lowered the scheduler budget after at least 12 tokens. The limit let an 8-bit KV cache fit the same 8,192-token window while the 16-bit cache exceeded it. For Qwen3 0.6B on MLX and GGUF we ran three English and three Chinese prompts per engine. Build 1905 stopped with `budget_exhausted` in all 12 cases. With Auto on, build 1906 switched KV once and completed **12/12**. The Mac still had 36 GiB. These outcomes apply to this specific budget change.

| Engine | Median pause until next text, EN | ZH |
| --- | ---: | ---: |
| MLX 4-bit | 27 ms | 28 ms |
| GGUF Q4_K_M | 44 ms | 43 ms |

[Controlled runs](measurements/precision-1906.json) · [Longer prompts, fixed-precision controls and limits](precision-1906.md)

## Precision and quality

Build 1907 uses the model's tokenizer and chat template to count long inputs before assigning a window when possible. At a 3 GiB scheduling budget, median first text on an MLX Qwen3 0.6B lookup task improved from 4,950 to 3,944 ms in English and 6,123 to 4,782 ms in Chinese versus build 1906. Sampled peaks rose by 126.6 and 161.5 MiB respectively, and decode rates fell. **Neither build retrieved the requested value exactly** in these MLX trials. This measures planning and timing only.

In a separate user-initiated quality check the same 4-bit model passed 6 of 24 short checks with either KV format. A Japanese improvement hid a Korean rewrite regression in the total score. Auto kept 16-bit KV for Korean when tested with that report. A specific 3-bit copy converted from the 4-bit weights passed 0/24 with either format. Each language had just six checks. [Per-language results and caveats](precision-1907.md) · [Records](measurements/precision-1907.json)

## Interruption and recovery

**v0.17.0 vs v0.18.0** · Apple M3 Pro · 36 GiB · three trials per language and condition

Client A stopped generating as soon as text arrived. Client B immediately asked a short question using the same model and precision. The control let A finish. Each cell shows the median milliseconds from B's submission to its first text, **English / Chinese**.

| Model and action | v0.17 | Build 1800 | Build 1802 |
| --- | ---: | ---: | ---: |
| Gemma 270M · HTTP disconnect | 2,235.09 / 2,233.00 | 23.93 / 23.79 | 46.88 / 48.17 |
| Gemma 270M · desktop stop | 2,241.66 / 2,218.83 | 18.71 / 18.74 | 27.73 / 31.96 |
| Gemma 270M · SDK cancel | 19.05 / 18.61 | 18.58 / 18.66 | 32.81 / 31.71 |
| Gemma 270M · normal finish | 13.45 / 13.76 | 12.69 / 12.86 | 27.45 / 17.70 |
| Qwen3 4B · HTTP disconnect | 1,674.98 / 1,672.29 | 164.75 / 166.49 | 174.63 / 194.85 |
| Qwen3 4B · desktop stop | 1,632.20 / 1,646.73 | 121.90 / 124.62 | 140.60 / 152.28 |
| Qwen3 4B · SDK cancel | 123.17 / 120.97 | 125.38 / 124.78 | 161.35 / 147.20 |
| Qwen3 4B · normal finish | 62.66 / 63.00 | 63.34 / 62.70 | 82.98 / 75.97 |

**The first two columns came from one comparison.** The v0.17.0 desktop and HTTP paths reloaded the model after all 24 interruptions. Build 1800 kept the same worker after all 24. The SDK already reused its worker in v0.17.0. Both models ran with adaptive precision disabled and a 120-second idle interval.

**Build 1802 was measured separately before distribution.** It kept the same worker in all 48 follow-up requests including controls. Output matched the reference in each trial. Absolute latencies changed, including the controls. Normal memory pressure, a healthy worker and matching model settings are required for reuse. These experiments measure recovery time. They give no estimate of sustained decoding speed.

[Earlier comparison](measurements/runtime-18.json) · [1802 trials under `interruptions`](measurements/runtime-18-1802.json) · [Harness](../tools/kit_cancel.py)

## Saved jobs and live requests

**v0.18 build 1800 vs build 1802** · isolated libraries on the same Mac

| Test | Build 1800 | Build 1802 |
| --- | --- | --- |
| Cancel a running job and reopen the host | All 6 came back paused with input retained | All 6 stayed cancelled with input removed |
| Fill the background queue, then start a live chat | Both English and Chinese chats failed | Both succeeded. The next background submission returned 429 |
| Export a 64 MiB synthetic WAV over loopback | 139.70 MiB peak CLI memory | 29.36 MiB peak CLI memory |

The cancellation test used Gemma 3 270M after at least three tokens, with three trials per language. All four pause and disconnect controls retained checkpoints in build 1802. The queue test used one active background job and 20 waiting in build 1800, then 19 waiting plus one reserved live slot in build 1802. A free slot allows admission. Available memory still determines when inference can start.

The export figures are medians of three maximum resident set measurements for the command-line client. The 79% reduction applies to file transfer only. Each result matched the source digest. A separate 256 MiB export peaked at 33.86 MiB.

In a four-minute run with the build 1802 text kit, 48 cycles produced 192 client requests, 48 background resumes, 9 additional cancellations and 4 key rotations. All inference workers exited after idle eviction. A separate FastMetal test resumed at step 2 of 5 and produced the same 17 decoded frames as an uninterrupted run.

The recorded figures use pre-release artifacts. For downloads, use the checksums attached to [the official release](https://github.com/MicaHub/MicaRun/releases/tag/v0.18.0).

[Raw measurements](measurements/runtime-18-1802.json) · [Termination](../tools/kit_termination.py) · [Queue](../tools/kit_queue.py) · [File export](../tools/kit_export.py)

## Context errors

**v0.16.0 vs v0.17.0** · Gemma 3 270M IT · 4-bit · 4,096-token window

The host warmed a worker. An invited client sent roughly 2,575 input tokens and requested either 16 or 2,048 output tokens. Only the second request exceeded the window. The host then asked a short question. Each row reports median first-text time over three alternating trials per host language. Reloads are shown in version order.

| Guest cap | v0.16.0 | v0.17.0 | Reloads |
| --- | ---: | ---: | ---: |
| 16 tokens · EN | 11.9 ms | 11.8 ms | 0/3 → 0/3 |
| 16 tokens · ZH | 11.7 ms | 11.8 ms | 0/3 → 0/3 |
| 2,048 tokens · EN | 1,372.8 ms | 11.5 ms | 3/3 → 0/3 |
| 2,048 tokens · ZH | 1,331.2 ms | 12.3 ms | 3/3 → 0/3 |

The gain comes from keeping the worker alive after rejecting an oversized request. The timing excludes the rejected request and the optional token count estimate. A first exact estimate for these inputs cost 1,342 ms in English and 1,361 ms in Chinese. The next five estimates had medians of 18.7 and 17.6 ms.

[Trials under `contextComparison`](measurements/runtime-17.json) · [Test harness](../tools/kit_context_check.py)

## Prefix reuse

In v0.19 SSD prefix caching is opt-in for compatible MLX KV16 requests. Cache files can include sensitive data and have no separate encryption. The [storage limits](../runtime/micarun/prefix_store.py#L18-L24) are 24 entries, 96 MiB per entry, 512 MiB total and a 24-hour lifetime. Disabling new writes leaves existing entries until cleared or expired. In the desktop settings, clear the local cache to remove them. This cache stores prompt state. It does not offload model weights to SSD.

**v0.17.0** · 4-bit weights · greedy decoding · at most 16 output tokens

The same follow-up prompt ran in four conditions. The warm pair kept the model resident and compared no reuse with an in-memory hit. The reload pair unloaded the model before each request and compared no reuse with an SSD hit. File system caches stayed intact. Warm hits ran first in each pair. The reload order alternated.

![First-text latency for Qwen3 4B, with the underlying values in the table below.](images/prefix-latency.svg)

**Isolated run.** Values are median milliseconds to first text over three trials per language. The left value in each pair has reuse disabled.

| Model and language | Reused tokens | Warm, off → RAM | Reload, off → SSD |
| --- | ---: | ---: | ---: |
| Gemma 3 270M IT · EN | 1,024 | 91.6 → 16.6 | 1,468.6 → 1,501.7 |
| Gemma 3 270M IT · ZH | 1,024 | 93.7 → 16.8 | 1,508.0 → 1,387.3 |
| Qwen3 4B Instruct · EN | 512 | 1,697.7 → 938.3 | 3,153.4 → 2,420.7 |
| Qwen3 4B Instruct · ZH | 512 | 1,305.4 → 550.1 | 2,710.8 → 2,108.9 |

For Qwen3 4B, reusing 512 tokens saved about 759 ms on warm English prompts and 755 ms on warm Chinese prompts. A disk hit still requires loading the weights. On the smaller Gemma English test, the SSD run took about 33 ms longer.

**With competing work.** The same test ran again while the [mixed traffic test](#mixed-traffic) used a separate worker and data directory.

| Model and language | Reused tokens | Warm, off → RAM | Reload, off → SSD |
| --- | ---: | ---: | ---: |
| Gemma 3 270M IT · EN | 1,024 | 93.6 → 17.0 | 1,738.5 → 1,458.7 |
| Gemma 3 270M IT · ZH | 1,024 | 94.7 → 17.0 | 1,647.3 → 1,503.2 |
| Qwen3 4B Instruct · EN | 512 | 1,789.4 → 941.4 | 3,308.8 → 2,799.6 |
| Qwen3 4B Instruct · ZH | 512 | 1,368.6 → 567.0 | 2,905.3 → 2,074.1 |

All four conditions produced matching text within each of the 24 trials across the two tests. The sample is small and sensitive to competing workloads. To benefit, put stable material first and the changing question last. Cache entries require matching model, precision, template, tokenizer, client scope and complete 256-token blocks. [SSD caching is opt-in](../README.md#privacy-and-distribution).

[Trials under `prefix.solo` and `prefix.mixed`](measurements/runtime-17.json) · [Test harness](../tools/kit_prefix.py)

## Sharing a worker

**v0.16.0** · Gemma 3 270M IT · 4-bit · two clients alternating requests

Each host had a 24 GiB scheduling budget.

| Setup | Worker memory | Host memory |
| --- | ---: | ---: |
| Two private hosts, two workers | 1,295 MiB | 50.5 MiB |
| One shared host, one worker | 644.6 MiB | 25.9 MiB |

Medians of three samples after warm-up. Sharing reduced combined worker memory by about 650 MiB. Both configurations released all inference workers after use. Shared pages and file caches affect system-wide memory. The [v0.16 report](v0.16.0.md) publishes aggregates only.

## Mixed traffic

**v0.17.0** · Gemma 3 270M IT · 1,200 seconds · temporary library

Each cycle began with an invited client's background generation. The host then submitted an interactive request alongside streaming HTTP and Swift CLI requests. English and Chinese alternated.

| Check | Result |
| --- | --- |
| Completed requests | 800 over 200 cycles |
| Background resumes | 200, with streamed text matching the final result |
| Extra cancellation checks | 40, all without a completion result |
| Key rotations | 20, with old keys rejected |
| Median foreground first text | 23.88 ms in English, 23.39 ms in Chinese |
| Median worker memory | 667.6 MiB for the first ten cycles, 665.6 MiB for the last ten |
| After idle eviction | Zero workers, endpoint closed and library lock released |

Memory was sampled at the end of each cycle, so the figures exclude in-flight peaks. The idle threshold was 30 seconds. Some of that interval elapsed during final checks. The last worker disappeared about 28 seconds after the API closed.

[Results under `sharedSoak`](measurements/runtime-17.json) · [Test harness](../tools/kit_soak.py)

## Foreground handoff

**v0.13.0 vs v0.14.0** · notarized desktop builds · Gemma 3 270M IT · 4-bit

A 512-token background answer was in progress when a short foreground request arrived. Both used the same model and precision. Each row gives the median first-text time over ten paired trials per language.

| Language | Alone, v0.13 → v0.14 | With background work, v0.13 → v0.14 |
| --- | ---: | ---: |
| English | 17.76 → 17.35 ms | 2,426.96 → 19.49 ms |
| Chinese | 18.60 → 18.74 ms | 2,428.24 → 19.84 ms |

The older build switched workers in all 20 handoffs. The newer build reused the existing worker in all 20. With a different model, precision or memory pressure, a reload can still be necessary. Foreground priority can also lengthen the background task.

[40 paired-run records](measurements/handoff-notarized-14.json) · [Recalculation script](measurements/handoff_chart.py) · [Method](v0.14.0.md)

## Speech and foreground work

**v0.17.0** · Qwen3 4B Instruct · 384-token background answer · macOS system speech

| Foreground request | First text | First PCM audio |
| --- | ---: | ---: |
| English | 129 ms | 237 ms |
| Chinese | 128 ms | 447 ms |

Medians of three requests per language. The resumed background text matched uninterrupted generation in all six runs. Audio time ends at receipt of the first PCM data packet. Playback buffering and speaker latency come afterward.

**Earlier neural speech test.** v0.9 returned a completed WAV file. v0.10 could deliver audio during generation. Each value is the median over three short paired trials. Cold runs used a new controller. Warm runs reused the worker.

| Model and language | v0.9 full WAV | v0.10 first PCM, cold | v0.10 first PCM, warm |
| --- | ---: | ---: | ---: |
| VoxCPM2 · 4-bit · EN | 6,748 ms | 1,933 ms | 600 ms |
| VoxCPM2 · 4-bit · ZH | 8,089 ms | 1,920 ms | 566 ms |
| Fish S2 Pro · 8-bit · EN | 19,529 ms | 4,602 ms | 964 ms |
| Fish S2 Pro · 8-bit · ZH | 21,182 ms | 3,491 ms | 571 ms |

These columns measure when a client first received audio it could use. They describe different delivery modes. Full synthesis time and audible playback have separate measurements.

[Interactive traces](measurements/runtime-17.json) · [Interactive harness](../tools/KitInteractive.swift) · [Neural speech trials and method](measurements/speech-10.json)

## Choosing a model

**v0.14.0** · five short tasks per language · English, Chinese, Japanese and Korean

| Model | Passed (EN / ZH / JA / KO) | EN / ZH tok/s | Peak memory |
| --- | --- | ---: | ---: |
| Gemma 3 270M IT | 1 / 2 / 1 / 0 (4/20) | 408.12 / 417.96 | 1.08 GB |
| Qwen3 4B Instruct | 4 / 5 / 3 / 4 (16/20) | 42.28 / 42.63 | 2.98 GB |
| Qwen3 8B | 4 / 5 / 3 / 4 (16/20) | 24.53 / 24.54 | 5.32 GB |
| Qwen3 14B | 4 / 5 / 4 / 4 (17/20) | 14.16 / 14.79 | 8.90 GB |
| Qwen3.6 35B A3B · P14 | 4 / 5 / 5 / 5 (19/20) | 51.38 / 54.50 | 14.62 GB |

The first four models used 4-bit weights. The 35B model used a separate mixed-precision P14 pack. Only Gemma ships with the app. Memory is the highest observed physical worker footprint across the four languages. Different tokenizers can change tokens per second for the same text.

The tasks checked extraction, arithmetic, recall across turns, code output and constrained rewriting. The 4B model passed as many of these checks as 8B while using about 2.34 GB less peak memory. This small sample can help select a first download. It cannot predict long-form writing or complex coding quality.

[Per-language scores and memory under `models`](measurements/local-14.json) · [Model catalog and validation in Chinese](v0.13-models.md)

## Reproduce the results

For **v0.19.0**, use the matching [source](https://github.com/MicaHub/MicaRun/tree/v0.19.0) and [verified Text kit](integration.md#verify-a-download). Start from the repository root, with the extracted kit beside the repository directory. Run these tests separately. The second command also runs budget and decoding tests. The two-host comparison is in the `memory` section of its JSON output.

```sh
kit="../MicaRunKit-Text"
mkdir -p .build/logs
python3 -B tools/kit_soak.py --engine "$kit/engine" --cli "$kit/micactl" \
  --seconds 1200 --period 6 --output .build/logs/soak-1907.json
python3 -B tools/kit_bench.py --engine "$kit/engine" --output .build/logs/bench-1907.json
```

For **v0.18.0**, [check out the original source](https://github.com/MicaHub/MicaRun/tree/v0.18.0) and build that version's developer kits first. Then run these commands from that checkout.

```sh
make kit-termination-test kit-queue-test kit-quota-test
make kit-export-test kit-lines-test
make kit-soak-test SOAK_SECONDS=240
```

For the historical cache and context measurements, start in a separate [v0.17.0 source checkout](https://github.com/MicaHub/MicaRun/tree/v0.17.0) on Apple silicon. After building dependencies and exporting the kits, the following commands use the bundled model. The soak test runs for 20 minutes plus idle eviction.

```sh
make test sdk-test
make kit-verify
make kit-boundary-test
make kit-prefix-test
make kit-soak-test
```

The optional tests below require additional local assets. Set `MODEL_PARENT` to the directory containing the installed `qwen3-4b-instruct` model directory. Set `V016_TEXT_KIT` to the text kit built from [v0.16.0](https://github.com/MicaHub/MicaRun/tree/v0.16.0) in a **separate checkout**.

```sh
mkdir -p .build/logs
python3 -B tools/kit_prefix.py --model-dir "$MODEL_PARENT/qwen3-4b-instruct" \
  --output .build/logs/qwen-prefix.json
make kit-interactive-test MODEL_PACK="$MODEL_PARENT/qwen3-4b-instruct"
python3 -B tools/kit_context_check.py --reference "$V016_TEXT_KIT/engine" \
  --output .build/logs/context-comparison.json
```

Inspect the JSON files under `.build/logs`. Record the model revision, OS, available memory, background work, cache settings and sample count alongside results. Keep languages, cold loads, warm requests and retries separate. Use the linked historical reports and their corresponding tags for the older tests.
