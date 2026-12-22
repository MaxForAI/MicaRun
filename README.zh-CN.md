<p align="center">
  <img src="app/web/mark.svg" width="64" height="64" alt="">
</p>

<h1 align="center">MicaRun</h1>

<p align="center">
  <strong>面向 Apple 芯片 Mac 的开源本地 AI 运行时。</strong><br>
  把文字、语音和视频处理嵌入 Mac 应用，通过 Swift、命令行或本地 HTTP API 调用。
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg"><strong>下载 Mac 版</strong></a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#开发包">开发包</a> ·
  <a href="#本地-api">本地 API</a> ·
  <a href="#新旧版实测">基准测试</a> ·
  <a href="#项目对比">项目对比</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/tag/v0.18.0">v0.18.0</a> · macOS 14+ · Apple silicon ·
  <a href="LICENSE">Apache 2.0</a> ·
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg.sha256">SHA-256</a>
</p>

**两个应用可以共用一份模型。** 写作应用正在生成长文，语音助手又收到一个提问。MicaRun 能让长文先暂停，回答完问题再接着写。空闲时自动卸载模型。

**MicaRunKit** 可以独立运行，无需打开桌面控制台。运行时默认私有，受邀应用可共用已加载的模型、任务队列和内存预算。桌面版还提供模型库、文档检索和会议工具。

**[v0.18.0 新增](https://github.com/MicaHub/MicaRun/releases/tag/v0.18.0)** · 三种开发包可直接下载。提交前可先检查模型和内存，保存的文字、语音与视频作业可在应用重启后继续。[开发接入](docs/runtime-kit.md)

## 快速开始

[安装桌面版](#安装桌面版) · [无需界面直接运行](#开发包) · [通过 HTTP 调用](#本地-api) · [从源码运行命令行和 Swift 范例](#构建与验证)

### 安装桌面版

1. [下载已签名并通过 Apple 公证的 DMG](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg)，把 MicaRun 拖进「应用程序」并打开。无需账号、Python 或额外的推理服务。界面支持中文、English、日本語、한국어。
2. 用内置的 **Gemma 3 270M IT · 4 位** 打个招呼，或点「查看本机性能」。这是安装包里唯一的模型，适合离线试用和测速。写作和推理建议再选一款大些的模型。
3. 在「模型库」勾选「仅预算内」，按用途、厂商和规模筛选。下载后可手选，也能按语言检查后加入自动候选。「自动选择」旁显示实际模型和精度。

> **升级前**　v0.17 及更早版本无法通过应用内更新迁移到 MicaHub。请先保存草稿和临时结果，退出旧版，再用[新版 DMG](https://github.com/MicaHub/MicaRun/releases/latest)中的 MicaRun 替换「应用程序」里的旧版。已下载的模型、量化副本、音色与设置会保留。**从 v0.11 或 v0.12 升级时**，如果要离线保留原来随包的 Qwen3 0.6B 和 Whisper Base，请先留一份旧 DMG 或应用副本。升级后点「模型库 → 从旧版应用导入…」。[升级和恢复说明](docs/updates.md#升级与恢复)

| 想做什么 | 直接可用 | 按需安装 |
| --- | --- | --- |
| 对话与文档 | 离线对话、导入文字版 PDF、Markdown 和 UTF-8 文本、检索与引用 | 选择目录中的模型或导入兼容的 MLX 文本权重 |
| 会议与转写 | 可用现有逐字稿回查原文、管理待办和导出笔记 | 转写录音、语音输入和导出 SRT 需 Whisper Tiny、Base、Small 或 Large v3 Turbo Q5 |
| 合成语音 | 使用 macOS 系统声音朗读和生成 WAV | Kokoro、Qwen3-TTS、VoxCPM2、Fish。后两者支持边生成边播放 |
| 视频 | 用 Apple Vision 识别画面文字与标签 | Whisper 分析音轨，FastMetal 1.3B QAD 或 FastWan 2.1 生成无声 MP4 |
| 脚本调用 | 开启本地 API，桌面和脚本共用模型库与调度器 | 安装相应模型后可选模型、授权音色、读取流式文本和 PCM 音频 |

### 用桌面版整理会议

**“项目预算是多少？”** 转写完一场周会，在「会议与文档」里直接问。点击回答下方的 **00:27**，就能听到预算和提交财务报告的期限。切到[待办](docs/images/meeting-tasks-14.png)，勾选完成的事项，再导出 Markdown。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/meeting-answer-14-dark.png">
  <img src="docs/images/meeting-answer-14.png" width="900" alt="MicaRun 会议与文档。提问项目预算，回答 5 万元，并列出 00:27 可回听的转写原句。">
</picture>

截图使用合成的周会录音、Whisper Base 和 Qwen3 0.6B。后两款模型需另装。要点和待办从原文提取，模型回答附相关片段，日期、金额和负责人可以回到原文核对。

## 开发包

三个 ZIP 均含引擎、Swift SDK、`micactl`、Gemma 和[可运行的 Swift 示例](Examples/QuickStart/Sources/QuickStart/Example.swift)。选一个即可。

| 下载 | 包含能力 | 按需安装 |
| --- | --- | --- |
| [文字包](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip) · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip.sha256) | 流式对话、模型管理、本地量化、共享调度和可恢复作业 | 其他 MLX 文本模型 |
| [语音包](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-Speech-0.18.0-arm64.zip) · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-Speech-0.18.0-arm64.zip.sha256) | 文字包全部功能、macOS 系统语音和 Whisper 转写 | Whisper 权重 |
| [完整包](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-0.18.0-arm64.zip) · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.18.0/MicaRunKit-0.18.0-arm64.zip.sha256) | 语音包全部功能、神经语音、Apple Vision 视频分析、字幕和视频生成 | Fish、VoxCPM2、Whisper、FastMetal 或 FastWan 等权重 |

解压后在终端进入 `micactl` 所在目录。首次运行时 macOS 可能需要联网核实公证信息。

```sh
shasum -a 256 --quiet -c MANIFEST.sha256
./micactl status
./micactl plan chat --persistent
./micactl ask "请用中文打个招呼。"
```

新资料库的 `status` 会显示 `0 workers`。`plan` 在不加载权重的情况下检查模型与预算。`ask` 首次调用才加载模型。需要多次复用时，可用 [`serve` 和 `--connect`](docs/runtime-kit.md#让命令行swift-和-http-使用同一个调度器)，或把多条独立问题逐行交给 `./micactl ask --jsonl`。

运行 Swift 示例需要 Swift 5.9 或更高版本。以下命令把编译缓存放在开发包以外。

```sh
swift run --package-path Examples/QuickStart --scratch-path ../MicaRunExampleBuild \
  -c release QuickStart "$PWD/engine" "你好"
```

完整包可用 `./micactl plan video --persistent` 预估可保存的视频分析作业，加 `--audio` 检查字幕模型。预估只反映当前状态，提交时会重新检查。

![Swift、命令行与本地 HTTP 客户端共用同一宿主，按内存预算调度文字、语音和视频任务](docs/images/runtime-host.zh-CN.svg)

## 新旧版实测

### v0.18 中断生成后，下一条请求要等多久

第一个客户端主动停止生成或断开 HTTP 连接，另一个客户端立即用同一模型发起短问。两种中断路径合计 24 次，v0.17.0 全部重载，v0.18.0 初版和构建 1802 的复测都没有重载。

| 构建 1802 · 中文 | HTTP 断线后 | 桌面端停止后 |
| --- | ---: | ---: |
| Gemma 3 270M IT | 48.17 ms | 31.96 ms |
| Qwen3 4B Instruct | 194.85 ms | 152.28 ms |

在一台 Apple M3 Pro、36 GiB 统一内存的 Mac 上，每种条件测三次，取第二个客户端收到首段文字的等待时间中位数。[中英文对照](docs/benchmarks.md#interruption-and-recovery) · [1802 验收记录](docs/v0.18.0-1802.md) · [逐轮数据](docs/measurements/runtime-18-1802.json)


[分语言实测与复现命令（英文）](docs/benchmarks.md) · [五款模型怎么选](#五款模型怎么选) · [v0.17 原始测量记录](docs/measurements/runtime-17.json)

### v0.17 一次超长输入不再让其他客户端重载模型

在 M3 Pro 36 GiB 上，两个客户端共用 Gemma 3 270M IT 4 位。一个客户端请求的输入和输出上限之和超出窗口后，测量另一个客户端下一条短问的首字时间。中英文各三轮，取中位数。

| 版本 | 超限后重载 | 中文首字 | 英文首字 |
| --- | ---: | ---: | ---: |
| v0.16.0 | 6 次 / 6 次 | 1,331.2 ms | 1,372.8 ms |
| v0.17.0 | 0 次 / 6 次 | 12.3 ms | 11.5 ms |

正常请求后两版都在约 12 ms 收到首段文字。表中只衡量超限后的恢复，不含可选的精确分词预估。[长对话的内存与 SSD 缓存对照、并发测试及复现方法](docs/v0.17.0.md)

### v0.17 相同的长前缀能省多少时间

Qwen3 4B Instruct 4 位，复用 512 个 token。每种条件中英文各测三轮，表中是首段文字的等待时间中位数。

| 语言 | 模型常驻，关闭缓存 → 内存命中 | 模型重载，关闭缓存 → SSD 命中 |
| --- | ---: | ---: |
| 中文 | 1,305.4 → 550.1 ms | 2,710.8 → 2,108.9 ms |
| 英文 | 1,697.7 → 938.3 ms | 3,153.4 → 2,420.7 ms |

SSD 命中后仍需加载模型权重。内置 Gemma 270M 在英文重载这组测试里，首段等待从 1,468.6 ms 增至 1,501.7 ms。[详细条件和并发对照](docs/v0.17.0.md#长对话首字时间)

### v0.16 让两个应用共用本地模型

在 M3 Pro 36 GiB 上，两个客户端交替调用内置 Gemma 3 270M IT 4 位。各自启动时，两个推理进程合计占用 1,295 MiB。授权共享后，一个推理进程占用 644.6 MiB。两组都在预热后采样三次取中位数，释放后推理进程归零。这组数字只统计工作进程。

在同一台 Mac 上，Qwen3 4B Instruct 的冷启动首字中位数从 v0.15 的 9.97 秒降到 v0.16 的 1.74 秒。每版中英文各三轮。另一批磁盘繁忙时的 v0.16 测量达到 10.90 秒。[查看逐项结果、限制与复测方法](docs/v0.16.0.md)

### v0.14 同模型交接

v0.14.0 可以让长回答在生成下一个词元前暂停。同一模型、同一精度下，前台直接复用已加载的权重。短请求结束后，后台接着写。两个请求各自保留上下文。

![公证版复测。后台生成时，中文短请求首字从 2428.24 降至 19.84 毫秒，英文从 2426.96 降至 19.49 毫秒](docs/images/handoff-14.svg)

Apple M3 Pro，36 GiB，macOS 27.2.1。两版使用同一份 Gemma 3 270M IT 4 位权重，后台生成 512 个 token，转入后台约 80 毫秒后发送一条最多 16 个 token 的本地流式请求。首轮对照和两份公证安装包复测分别统计。每轮每种语言交替测 10 对，取中位数。

| 首字（ms） | v0.13.0 | v0.14.0 |
| --- | ---: | ---: |
| 首轮 · 中文 | 2,737.08 | 24.37 |
| 首轮 · 英文 | 2,771.96 | 25.98 |
| 复测 · 中文 | 2,428.24 | **19.84** |
| 复测 · 英文 | 2,426.96 | **19.49** |

- **为什么少等了两秒多？** 复测中，旧版在 20 次交接里都换了推理进程，新版 20 次都复用了原进程。中文长回答也从 3.674 秒缩短到 1.261 秒，英文从 3.677 秒缩短到 1.263 秒。
- **只有一条请求时呢？** 中文首字为 18.60 → 18.74 ms，英文为 17.76 → 17.35 ms。上图衡量的是有后台任务时的等待，不能用来推算模型解码加速倍数。
- **让前台先回答有什么代价？** 单独在 v0.14.0 比较普通排队与桌面后台让行，Qwen3 4B 中文短请求首字从 4.34 秒降到 0.11 秒，长任务从 4.45 秒增至 4.66 秒。英文长任务耗时增加约 10%。更换模型、精度不同或内存压力过高时，仍可能需要退出并重新加载。

[完整方法与分组结果](docs/v0.14.0.md#同模型交接) · [首轮数据](docs/measurements/local-14.json) · [公证版复测的 40 条记录](docs/measurements/handoff-notarized-14.json) · [复算脚本](docs/measurements/handoff_chart.py)

## 五款模型怎么选

在这台 Mac 上，**日常问答可以先试 Qwen3 4B Instruct**。它在这组短任务里和 8B 都通过了 16 项，内存峰值低约 2.34 GB。随包的 270M 响应快，但只通过了 4 项。35B 这一行使用本机已有的 P14 混合精度权重，未随安装包提供。

| 模型 | 通过项（中 / 英 / 日 / 韩） | 中文热首字与速度 | 内存峰值 |
| --- | ---: | ---: | ---: |
| Gemma 3 270M IT | 2 / 1 / 1 / 0（4/20） | 13.5 ms · 418.0 tok/s | 1.08 GB |
| Qwen3 4B Instruct | 5 / 4 / 3 / 4（16/20） | 103.5 ms · 42.6 tok/s | 2.98 GB |
| Qwen3 8B | 5 / 4 / 3 / 4（16/20） | 236.5 ms · 24.5 tok/s | 5.32 GB |
| Qwen3 14B | 5 / 4 / 4 / 4（17/20） | 446.5 ms · 14.8 tok/s | 8.90 GB |
| Qwen3.6 35B A3B · P14 | 5 / 4 / 5 / 5（19/20） | 171 ms · 54.5 tok/s | 14.62 GB |

前四款为 4 位。每种语言测五题，分别是编号提取、计算、多轮记忆、代码输出和按要求改写。首字为热启动中位数，内存为四语测试期间推理子进程的最高物理占用采样。样本很小，不能据此判断长文写作或复杂编程水平。[分语言数据与复测](docs/v0.14.0.md#模型质量档案)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/model-check-14-dark.png">
  <img src="docs/images/model-check-14.png" width="900" alt="模型库里的实测对比，切换语言可查看该语言的通过项、首字、生成速度和内存峰值">
</picture>

「模型库 → 实测对比」按所选语言显示峰值。下载前可参考这台测试机的数据。下载后点「仅手动」运行本机检查，每种语言完成五项、至少通过两项后，才可凭此次检查参与该语言的自动选择。可以移出候选、重测或手动指定。

[0.5B 到 72B 的目录和验证记录](docs/v0.13-models.md)列出了各版本的来源、许可与检查范围。目录可查到 72B 的多个精度版本。这台 36 GiB Mac 没有跑 72B 推理。

## 精度与恢复

- **选模型**　「均衡」兼顾短测表现与复用，「智能优先」看任务和语言，「性能优先」参考本机首字与生成速度。还可以单独开启「优先节省内存」。
- **选精度**　Auto 会检查权重结构并校准可调整的层。内存紧张时，兼容模型可以临时降低部分前馈层的位宽，条件允许后恢复。手动锁定精度会阻止这类切换。具体模型可在 ⓘ 查看[校准和降位结果](docs/v0.14.0.md#逐层校准和精度保护)。
- **本地量化**　兼容的 8 位仿射权重可生成 6、4 或 3 位副本，保留源文件。Auto 默认使用已有版本。「Auto · 按需量化」允许生成 4 位副本，质量检查未通过的副本留给手动选择。降低精度可能改变回答。[支持范围](docs/v0.13-runtime.md)
- **暂停与继续**　对话模型默认空闲 120 秒后卸载。重开应用后可在「运行状态 → 未完成的任务」继续。对话保留已生成文字，转写按片段、朗读按段落、视频分析按帧、视频生成按阶段、量化按数据块继续。请保留原文件和对应权重，恢复后新生成的内容可能变化。[跨版本恢复测试](docs/v0.14.0.md#升级和断点)

## 本地 API

在「本地 API」选择「开启接口」和「复制密钥」。在终端单独运行 `read -rs MICARUN_API_KEY`，粘贴密钥并回车。输入时不会显示字符。下面使用默认端口。服务仅监听本机，默认关闭，关闭后原密钥失效。

```sh
curl -fsS http://127.0.0.1:11439/v1/chat/completions \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma3-270m-dwq","messages":[{"role":"user","content":"你好！"}],"max_tokens":48}'
```

- 支持部分 OpenAI 风格接口，包括 Chat Completions、无状态 Responses、文本向量、JSON Schema 子集和流式函数参数。工具由调用方执行。模型缺失时不会擅自下载。
- 普通 HTTP 请求随会话结束。需要重开后取回结果，请显式提交到 `/v1/jobs` 并保存作业 ID。最多保留 32 个作业，完成结果保留 7 天。桌面版默认作业区重开后用新的服务密钥访问。开发包还需提供原来的 `X-MicaRun-Job-Key`。关闭 API 时仍可在[桌面作业列表](docs/images/api-jobs-14.png)继续或清除作业。

[接口与完整示例](docs/api.md) · [调用「我的音色」](docs/api.md#调用我的音色) · [可恢复作业](docs/api.md#需要跨重启保留时) · [SDK 与中断测试](docs/v0.14.0.md#本地-api)

## 项目对比

下表按各项目的官方文档比较接入方式、资源管理和适用场景。上面的实测只覆盖 MicaRun，不能据此给不同运行时排速度名次。

| 项目 | 典型用法 | 调度与内存管理 |
| --- | --- | --- |
| **[MicaRun](docs/runtime-kit.md)** | Swift 应用自带文字、语音和视频引擎，也可通过本机 API 调用 | 按邀请共享模型和预算，前台优先，空闲卸载 |
| [Ollama](https://docs.ollama.com/cli) | 在终端运行模型，或用脚本调用[对话 API](https://docs.ollama.com/api/chat) | [并行请求，按请求设置 `keep_alive`](https://docs.ollama.com/faq) |
| [LM Studio](https://lmstudio.ai/docs/app) | 用图形界面试用 GGUF、MLX，或通过无界面的 `llmster` 提供 [SDK 和 HTTP 服务](https://lmstudio.ai/docs/developer) | [按需加载、空闲超时与自动卸载](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict) |
| [oMLX](https://github.com/jundot/omlx) | 在 Mac 上用菜单栏应用为多个工具处理重复的长提示 | [连续批处理](https://github.com/jundot/omlx#continuous-batching)，内存与 SSD 分层 KV 缓存 |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | 链接 C/C++ 库运行 GGUF 模型，或启动 HTTP 服务 | [并行解码和连续批处理](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) |
| [LocalAI](https://localai.io/) | 统一提供文字、图像、语音和视频接口 | [监测闲置后端、卸载模型和管理内存](https://localai.io/docs/administration/runtime-settings/index.html) |
| [Lemonade](https://github.com/lemonade-sdk/lemonade) | 在不同硬件平台上提供文字、图像和语音服务 | [按类型限制常驻模型数，优先卸载最久未使用的模型](https://lemonade-server.ai/docs/guide/configuration/multi-model/) |

## 数据与隐私

- 模型推理在本机完成。下载模型和检查更新需要联网。正式版资料库在 `~/Library/Application Support/MicaRun/`，预览版使用独立资料库。
- 「设置 → SSD 对话缓存」默认关闭。开启后可在模型卸载后复用相同的对话前缀。缓存可能包含敏感信息，未单独加密，总量上限 512 MiB，24 小时后失效。关闭新写入后，已有条目可在「本机缓存」里点「清空缓存」删除。
- 会议、文档和归档的对话默认只在本次使用，也可保留 7 天、30 天或直到手动删除。录音副本单独选择。请在退出前另存临时音视频。
- 桌面未完成任务默认在本机暂存输入、所需录音和进度。完成、取消或删除后移除进度。可在「设置 → 保留未完成的任务」关闭新任务保存。实时语音不进入跨会话恢复列表。API 作业的输入和结果另行保留，请只把密钥交给可信的本机程序。

安装包中的 Gemma 3 270M IT 由 Google 提供，使用 mlx-community 的 DWQ 转换。使用与分发模型和衍生品须遵守 [Gemma 条款](https://gemma.ai/resources/terms/)及其第 3.2 节和[使用限制](https://gemma.ai/resources/prohibited-use/)。安装包内含条款副本。应用源码采用 Apache-2.0。

## 构建与验证

需要 Apple 芯片 Mac、Apple 命令行工具、Swift 5.9+、Git、Python 3.11+ 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。请先在当前终端运行 `uv --version` 确认可以找到它。首次构建联网获取锁定的运行库与模型。普通用户只需打开已经构建的应用。

开发者可在不启动控制台的情况下验证推理。构建会导出文字、语音和完整多媒体三种开发包。在新目录运行下面的命令。已有对应源码可直接从 `make deps` 开始。

```sh
git clone --branch v0.18.0 --depth 1 https://github.com/MicaHub/MicaRun.git
cd MicaRun
make deps
make developer-kits
cd dist/MicaRunKit-Text
./micactl status
./micactl ask "你好"
swift run --package-path Examples/QuickStart --scratch-path ../../.build/quickstart \
  -c release QuickStart "$PWD/engine" "Hello"
```

[模型推荐、授权共享与作业恢复](docs/runtime-kit.md) · [本机测试口径](docs/v0.18.0-1802.md)

如需单独构建桌面预览，请回到仓库根目录。

```sh
make preview
open "dist/preview/MicaRun Preview.app"
```

重新组装前请先退出预览版。以下命令复用已准备的依赖和本地模型。

```sh
make test
make preview-image
make preview-smoke
make catalog-ui-test
make preview-ui-test
make recovery-ui-test
make preview-input-test
```

若当前预览版仍在运行，用 `make preview-snapshot` 生成按构建号分开的应用和镜像。v0.18 预览使用独立资料库，同一版本的不同构建请勿同时运行。`preview-image` 生成默认目录下仅供本机使用的临时签名镜像和校验文件。预览测试使用临时资料库。复现断网、恢复和接口测试的方法见 [v0.13.0 记录](docs/v0.13.0.md#验证与复现)和 [v0.14.0 记录](docs/v0.14.0.md#复现)。

## 设计与版本

[v0.18.0 发布说明与复测](docs/v0.18.0-1802.md) · [v0.18 初版对照](docs/v0.18.0.md) · [v0.17.0 使用说明](docs/v0.17.0.md) · [源码许可](LICENSE) · [更新流程](docs/updates.md) · [参与开发](CONTRIBUTING.md) · [第三方许可](licenses/README.md)

<details>
<summary>设计文档、历史版本和测试记录</summary>

- [v0.16.0 共享运行时和开发包](docs/v0.16.0.md)
- [v0.15.0 首个可嵌入运行时](docs/v0.15.0.md)
- [v0.14.0 会议与文档、同模型交接](docs/v0.14.0.md)
- [v0.13.0 正式版与离线迁移](docs/v0.13-release.md)
- [v0.13.0 按厂商和规模选择模型](docs/v0.13-models.md)
- [v0.13.0 自动校准、后台让行与重开恢复实测](docs/v0.13-runtime.md)
- [v0.13.0 单模型预览、四语界面和构建说明](docs/v0.13.0.md)
- [首版技术设计](docs/architecture.md)
- [参与开发](CONTRIBUTING.md)
- [版本计划与发布门槛](docs/plan.md)
- [运行中换层、35B 和统一调度设计](docs/elastic-design.md)
- [模型库与桌面界面设计](docs/model-library-design.md)
- [v0.12.1 Mac 窗口、中文输入与菜单交互](docs/v0.12.1.md)
- [v0.12.0 本地构建、用法与验收记录](docs/v0.12.0.md)
- [新增模型的资料和测试模板](docs/model-contributions.md)
- [v0.11.0 软件更新、验证与发布流程](docs/updates.md)
- [v0.10.0 流式语音、冷启动和连续朗读实测](docs/v0.10.0.md)
- [v0.9.0 多模型切换、语音和视频实测](docs/v0.9.0.md)
- [v0.8.0 逐模型精度、9B 本地量化和实测](docs/v0.8.0.md)
- [v0.7.0 验收和复现](docs/v0.7.0.md)
- [逐层精度、35B 专家与视频消融](docs/precision-results.md)
- [v0.6.0 视频生成和恢复](docs/video-generation.md)
- [v0.5.0 硬件检测与逐层校准](docs/v0.5.0.md)
- [v0.4.0 精度切换与 35B 实测](docs/v0.4.0.md)
- [视频处理和后台让出机制](docs/video-design.md)
- [v0.3.0 验收和限制](docs/v0.3.0.md)
- [v0.2.0 模型选择、内存策略与验收](docs/v0.2.0.md)
- [本机接口指南](docs/api.md)
- [v0.1.0 验收和限制](docs/v0.1.0.md)
- [项目许可证 Apache-2.0](LICENSE) 与 [引擎、模型和第三方声明](licenses/README.md)

</details>

本仓库不存储模型权重、可执行文件或私有对话。
