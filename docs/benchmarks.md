# MicaRun benchmarks

[Home](../README.md) · [Run the tests](#reproduce-the-results) · [v0.17 measurements](measurements/runtime-17.json) · [中文测试说明](v0.17.0.md)

These are measurements from an **Apple M3 Pro with 36 GiB of unified memory**. The v0.17 runs used macOS 27.3. Each section identifies the build, model and workload. Older tests show how particular design choices behaved on that hardware. EN and ZH refer to English and Chinese. The [runtime comparison](../README.md#compare-runtimes) covers features only.

| Question | Measurement |
| --- | --- |
| Can one app disrupt another? | [Context errors](#context-errors) and [sharing a worker](#sharing-a-worker) |
| Will a long repeated prompt start faster? | [Memory and SSD prefix reuse](#prefix-reuse) |
| How does the runtime handle interruptions? | [Mixed traffic](#mixed-traffic) and [foreground handoff](#foreground-handoff) |
| When will a voice client get audio? | [Interactive and neural speech](#speech-and-foreground-work) |
| Which model fits this Mac? | [Five models, four languages](#choosing-a-model) |

**Reading the numbers.** First text measures the time from submitting a request to receiving the first text chunk. Lower is better. Generation speed is measured in tokens per second. Worker memory excludes the host, the UI and unrelated apps. MiB and GiB use powers of 1,024. GB uses powers of 1,000.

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

Start in a [v0.17.0 source checkout](../README.md#build-a-headless-app) on Apple silicon. After building dependencies and exporting the kits, the following commands use the bundled model. The soak test runs for 20 minutes plus idle eviction.

```sh
make test sdk-test
make kit-verify
make kit-boundary-test
make kit-prefix-test
make kit-soak-test
```

The optional tests below require additional local assets. Set `MODEL_PARENT` to the directory containing the installed `qwen3-4b-instruct` model directory. Set `V016_TEXT_KIT` to the text kit built from [v0.16.0](https://github.com/MaxForAI/MicaRun/tree/v0.16.0) in a **separate checkout**.

```sh
mkdir -p .build/logs
python3 -B tools/kit_prefix.py --model-dir "$MODEL_PARENT/qwen3-4b-instruct" \
  --output .build/logs/qwen-prefix.json
make kit-interactive-test MODEL_PACK="$MODEL_PARENT/qwen3-4b-instruct"
python3 -B tools/kit_context_check.py --reference "$V016_TEXT_KIT/engine" \
  --output .build/logs/context-comparison.json
```

Inspect the JSON files under `.build/logs`. Record the model revision, OS, available memory, background work, cache settings and sample count alongside results. Keep languages, cold loads, warm requests and retries separate. Use the linked historical reports and their corresponding tags for the older tests.
