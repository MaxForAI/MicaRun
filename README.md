<p align="center">
  <img src="app/web/mark.svg" alt="MicaRun" width="72" height="72">
</p>

<h1 align="center">MicaRun</h1>

<p align="center">
  <strong>为 Mac 应用提供本地推理、模型调度和内存管理。</strong><br>
  Local inference for Apple Silicon apps, with an optional desktop console.
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.17.0/MicaRun-0.17.0-full-arm64.dmg"><strong>下载 v0.17.0</strong></a> ·
  <a href="https://github.com/MicaHub/MicaRun/releases/tag/v0.17.0">发行说明</a> ·
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.17.0/MicaRun-0.17.0-full-arm64.dmg.sha256">SHA-256</a> ·
  <a href="docs/api.md">本地 API</a>
</p>
<p align="center">v0.17.0 · Apple Silicon · macOS 14+ · Developer ID 签名 · Apple 公证</p>

**[v0.19 本地调度实验](docs/v0.19-experiments.md)** · [v0.18 构建 1802](docs/v0.18.0-1802.md) · [初版记录](docs/v0.18.0.md) · [接入指南](docs/runtime-kit.md) · [Swift SDK](SDK/Sources/MicaRunKit) · [命令行](SDK/Sources/MicaCLI/CLI.swift)

这个分支基于 1802 验证多个应用同时提交后台任务和保存结果的行为。实验保留 0.18.0 版本号，尚未创建 v0.19 发布包。

MicaRunKit 让应用不打开控制台就能调用本机推理。多个获授权的应用共享模型进程、调度队列和内存预算。v0.18 开发版提供按任务预估、独立作业凭据、跨重启恢复、按应用授权音色、无界面视频分析与生成。

上方链接仍指向已公开的 v0.17.0。当前分支可[从源码构建](#构建与验证)三种独立开发包，分别面向纯文本、系统语音与转写、完整多媒体。每种包只内置一个 270M 文本模型。

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#新旧版实测">版本实测</a> ·
  <a href="#五款模型怎么选">模型对比</a> ·
  <a href="#项目对比">项目对比</a> ·
  <a href="#构建与验证">构建</a>
</p>

MicaRun 把对话、语音、视频和本地 API 放进一个 Mac 应用，共用模型库和内存预算。长回答可以转到后台，前台先答新问题。空闲时自动释放模型占用的内存。

**“项目预算是多少？”** 转写完一场周会，在「会议与文档」里直接问。点击回答下方的 **00:27**，就能听到预算和提交财务报告的期限。切到[待办](docs/images/meeting-tasks-14.png)，勾选完成的事项，再导出 Markdown。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/meeting-answer-14-dark.png">
  <img src="docs/images/meeting-answer-14.png" width="900" alt="MicaRun 会议与文档。提问项目预算，回答 5 万元，并列出 00:27 可回听的转写原句。">
</picture>

截图使用合成的周会录音、Whisper Base 和 Qwen3 0.6B。后两款模型需另装。要点和待办从原文提取，模型回答附相关片段，日期、金额和负责人可以回到原文核对。

## 快速开始

1. [下载 DMG](https://github.com/MicaHub/MicaRun/releases/download/v0.17.0/MicaRun-0.17.0-full-arm64.dmg)，把 MicaRun 拖进「应用程序」并打开。无需账号、Python 或额外的推理服务。界面支持中文、English、日本語、한국어。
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

## 新旧版实测

### v0.17 一次超长输入不再让其他客户端重载模型

在 M3 Pro 36 GiB 上，两个客户端共用 Gemma 3 270M IT 4 位。一个客户端请求的输入和输出上限之和超出窗口后，测量另一个客户端下一条短问的首字时间。中英文各三轮，取中位数。

| 版本 | 超限后重载 | 中文首字 | 英文首字 |
| --- | ---: | ---: | ---: |
| v0.16.0 | 6 次 / 6 次 | 1,331.2 ms | 1,372.8 ms |
| v0.17.0 | 0 次 / 6 次 | 12.3 ms | 11.5 ms |

正常请求后两版都在约 12 ms 收到首段文字。表中只衡量超限后的恢复，不含可选的精确分词预估。[长对话的内存与 SSD 缓存对照、并发测试及复现方法](docs/v0.17.0.md)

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

| 模型 | 通过项（中 / 英 / 日 / 韩） | 合计 | 中文热首字 | 中文速度 | 内存峰值 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Gemma 3 270M IT | 2 / 1 / 1 / 0 | 4/20 | 13.5 ms | 418.0 tok/s | 1.08 GB |
| Qwen3 4B Instruct | 5 / 4 / 3 / 4 | 16/20 | 103.5 ms | 42.6 tok/s | 2.98 GB |
| Qwen3 8B | 5 / 4 / 3 / 4 | 16/20 | 236.5 ms | 24.5 tok/s | 5.32 GB |
| Qwen3 14B | 5 / 4 / 4 / 4 | 17/20 | 446.5 ms | 14.8 tok/s | 8.90 GB |
| Qwen3.6 35B A3B · P14 | 5 / 4 / 5 / 5 | 19/20 | 171 ms | 54.5 tok/s | 14.62 GB |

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

在「本地 API」开启服务，复制本次密钥，设为当前终端的 `MICARUN_API_KEY`。下面使用默认端口。服务仅监听本机，默认关闭，关闭后原密钥失效。

```sh
curl -fsS http://127.0.0.1:11439/v1/chat/completions \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"你好！"}]}'
```

- 支持部分 OpenAI 风格接口，包括 Chat Completions、无状态 Responses、文本向量、JSON Schema 子集和流式函数参数。工具由调用方执行。模型缺失时不会擅自下载。
- 普通请求随连接结束。持久作业使用 `/v1/jobs`，可暂停、重启后显式继续并取回完整结果。v0.18 开发包的 HTTP 作业还需要每个客户端自己的 `X-MicaRun-Job-Key`。请按[作业凭据说明](docs/api.md#需要跨重启保留时)妥善保管密钥。

[接口与完整示例](docs/api.md) · [调用「我的音色」](docs/api.md#调用我的音色) · [可恢复作业](docs/api.md#需要跨重启保留时) · [SDK 与中断测试](docs/v0.14.0.md#本地-api)

## 项目对比

同一台 Mac 上交替做长任务、语音和即时问答时，MicaRun 让你在一个窗口管理模型、精度与内存。下表按各项目的公开功能介绍比较使用场景。上面的性能测试只比较了 MicaRun 的版本和调度方式。

| 你常做的事 | 适合先看的项目 | MicaRun 的取舍 |
|---|---|---|
| 在终端运行模型，为自己的程序接入推理 | [Ollama 命令行](https://docs.ollama.com/cli)与[对话 API](https://docs.ollama.com/api/chat)，可指定 `keep_alive` | 从桌面和脚本调用同一队列。普通请求随会话结束，`/v1/jobs` 支持恢复 |
| 反复试用不同来源的 GGUF、MLX 模型，离线问文档 | [LM Studio](https://lmstudio.ai/docs/app)，提供文档对话和[闲置卸载](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict) | 支持目录内版本和经过本机检查的 MLX 文本模型，重点在逐模型精度、本地量化与跨任务内存调度 |
| 为多人或多个编程工具持续提供推理服务 | [oMLX](https://github.com/jundot/omlx)，侧重连续批处理与内存、SSD 分层的 KV 缓存 | 面向同一台 Mac 上的个人使用，优先保证前台操作，允许后台任务让出内存并恢复 |
| 部署覆盖文字、图像、音乐、语音和视频的服务 | [LocalAI](https://localai.io/)，提供多类生成能力和兼容接口 | 在 Mac 上识别画面、导出字幕、整理笔记与朗读，接口只监听本机 |
| 为不同平台上的应用集成本地 AI | [Lemonade](https://lemonade-server.ai/)，提供跨平台运行时、命令行、界面与 SDK | Swift 应用可自带引擎与基础模型。授权后，多个客户端能共享同一份权重和调度预算 |

## 数据与隐私

- 模型推理在本机完成。下载模型和检查更新需要联网。正式版资料库在 `~/Library/Application Support/MicaRun/`，v0.18 预览版使用同级的独立目录 `MicaRun Preview 0.18/`。
- 「设置 → SSD 对话缓存」默认关闭。开启后可在模型卸载后复用相同的对话前缀。缓存可能包含敏感信息，未单独加密，总量上限 512 MiB，24 小时后失效。关闭新写入后，已有条目可在「本机缓存」里点「清空缓存」删除。
- 会议、文档和归档的对话默认只在本次使用，也可保留 7 天、30 天或直到手动删除。录音副本单独选择。请在退出前另存临时音视频。
- 桌面未完成任务默认在本机暂存输入、所需录音和进度。完成、取消或删除后移除进度。可在「设置 → 保留未完成的任务」关闭新任务保存。实时语音不进入跨会话恢复列表。API 作业的输入和结果另行保留，请只把密钥交给可信的本机程序。

安装包中的 Gemma 3 270M IT 由 Google 提供，使用 mlx-community 的 DWQ 转换。使用与分发模型和衍生品须遵守 [Gemma 条款](https://gemma.ai/resources/terms/)及其第 3.2 节和[使用限制](https://gemma.ai/resources/prohibited-use/)。安装包内含条款副本。应用源码采用 Apache-2.0。

## 构建与验证

需要 Apple Silicon Mac、Apple 命令行工具、Git、Python 3.11+ 和 uv。首次构建联网获取锁定的运行库与模型。普通用户只需打开已经构建的应用。

开发者可在不启动控制台的情况下验证推理。以下命令在源码仓库中使用，导出文字、系统语音与完整多媒体三种运行包。首次构建先执行 `make deps`。

```sh
make developer-kits
cd dist/MicaRunKit-Text
./micactl status
./micactl ask "你好"
swift run --package-path Examples/QuickStart -c release QuickStart "$PWD/engine" "Hello"
```

[模型推荐、授权共享与作业恢复](docs/runtime-kit.md) · [本机测试口径](docs/v0.18.0.md)

在源码根目录执行 `make kit-archive`，可以核验开发包并将三个 ZIP 和校验文件导出到 `dist/archives/`。这些本地构建使用临时签名，未经过 Apple 公证。

如需单独构建桌面预览，请回到仓库根目录。

```sh
make preview
open "dist/preview/MicaRun Preview.app"
```

重新组装前请先退出预览版。以下命令复用已准备的依赖和本地模型。

```sh
make test
make preview-image
make check-preview-image
make preview-smoke
make catalog-ui-test
make preview-ui-test
make recovery-ui-test
make preview-input-test
```

若当前预览版仍在运行，用 `make preview-snapshot` 生成按构建号分开的应用和镜像。v0.18 预览使用独立资料库，同一版本的不同构建请勿同时运行。`preview-image` 生成默认目录下仅供本机使用的临时签名镜像和校验文件。预览测试使用临时资料库。复现断网、恢复和接口测试的方法见 [v0.13.0 记录](docs/v0.13.0.md#验证与复现)和 [v0.14.0 记录](docs/v0.14.0.md#复现)。

## 设计与版本

[v0.17.0 使用说明、实测与复现](docs/v0.17.0.md) · [源码许可](LICENSE) · [更新流程](docs/updates.md) · [参与开发](CONTRIBUTING.md) · [第三方许可](licenses/README.md)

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
