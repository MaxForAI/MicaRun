<p align="center">
  <img src="app/web/mark.svg" alt="MicaRun" width="76" height="76">
</p>

<h1 align="center">MicaRun</h1>

<p align="center"><strong>在一台 Mac 上完成对话、转写、朗读与视频处理。</strong><br>
Local chat, speech and video in one Mac app, with a shared memory budget.</p>

<p align="center">
  <a href="https://github.com/MaxForAI/MicaRun/releases/download/v0.11.0/MicaRun-0.11.0-full-arm64.dmg"><strong>下载 v0.11.0 完整版 · 518 MiB</strong></a>　·　
  <a href="https://github.com/MaxForAI/MicaRun/releases/tag/v0.11.0">版本说明</a>　·　
  <a href="docs/api.md">本地 API</a>　·　
  <a href="LICENSE">Apache 2.0</a>
</p>
<p align="center">Apple Silicon · macOS 14+ · Developer ID 签名 · Apple 公证</p>

![MicaRun v0.11.0 首页。首次启动用内置模型实测这台 Mac，再推荐适合的模型。](docs/images/home-11.png)

拿到一段会议录像，先在「视频分析」里搜索幻灯片上的关键词，找到对应的发言。把字幕送到「本地对话」，让模型整理出待办事项，再到「语音合成」里试听摘要。视频、字幕和提示词都在这台 Mac 上处理。

完整版内置 **Qwen3 0.6B 4 位**和 **Whisper Base**，朗读可以直接用 macOS 的声音。拖进「应用程序」就能离线开始，无需另装 Python、oMLX 或模型服务。需要更大的模型时，再从模型库下载或导入。

[安装与升级](#安装与升级) · [任务与模型](#任务与模型) · [内存与精度](#内存与精度) · [项目对比](#项目对比) · [本地接口](#本地接口) · [本地构建](#本地构建)

## 为什么用 MicaRun

- **知道这台 Mac 能跑什么。** 首次启动可用内置模型生成 40 个 token，结合实测速率、可用内存和磁盘空间推荐模型。可跳过，也可以在模型库重新测量。
- **把内存留给正在做的事。** 桌面与 API 共用一个调度器。后台视频生成遇到内存压力时可以保存进度、退出进程，让前台任务先用内存，再从已完成的阶段或去噪步继续。
- **同一模型可以有多种用法。** 支持的模型可以选 Auto、固定精度，或从高精度源文件在本地生成较小的副本。运行状态里可以核对实际用了哪一档、占了多少内存、什么时候卸载。

| 模型库 · 选择模型和推理精度 | 运行状态 · 查看内存、队列与卸载倒计时 |
|:---:|:---:|
| [![模型库](docs/images/models-11.png)](docs/images/models-11.png) | [![运行状态](docs/images/activity-11.png)](docs/images/activity-11.png) |

## 任务与模型

| 任务 | 装好就能用 | 可以按需添加 |
|---|---|---|
| 本地对话 | Qwen3 0.6B 4 位，支持流式回答 | Qwen3 0.6B 8 位、4B、8B、14B，Qwen3.5 9B 文本版，导入 Qwen3.6 35B P14 |
| 语音转写 | Whisper Base，录音或导入文件，导出文字与 SRT | Whisper Tiny、Small、Large v3 Turbo Q5 |
| 语音合成 | macOS 系统语音，试听与保存 WAV | [VoxCPM2 4 位](https://huggingface.co/mlx-community/VoxCPM2-4bit) 约 2.30 GB、[Fish Audio S2 Pro 8 位](https://huggingface.co/mlx-community/fish-audio-s2-pro-8bit) 约 6.73 GB，均可边生成边播放 |
| 视频分析 | Apple Vision v3 / v2 识别画面文字，Whisper Base 生成字幕，可搜索、导出报告或发送至对话 | 字幕转写可以单独选择其他 Whisper 版本 |
| 视频生成 | 先安装右侧任一模型 | [FastMetal 1.3B QAD 或 FastWan 2.1](docs/video-generation.md)，约 8.07 / 12.52 GB，生成 17–81 帧的无声 MP4 |

| 找到一段发言，导出带时间码的字幕 | 把整理过的文字读出来，试听后再保存 |
|:---:|:---:|
| [![视频字幕与搜索](docs/images/subtitles-11.png)](docs/images/subtitles-11.png) | [![系统语音朗读](docs/images/speech-11.png)](docs/images/speech-11.png) |

小模型适合试用和简单问答，长摘要建议切换到能力更强的模型并核对原文。视频分析按时间采样，识别画面文字、标签与音轨。它可能漏掉两次采样之间的内容。[视频处理原理](docs/video-design.md) · [本地生成示例](docs/video-generation.md)

<details>
<summary>文件限制、模型导入与流式语音</summary>

- 录音最长 10 分钟。音频文件上限 250 MiB、30 分钟。视频支持 MOV、MP4、M4V，上限 4 GiB、30 分钟、120 个采样点。
- 每页只列出适用于该任务的模型。选择未安装模型后，可以确认下载，也可以在「本地导入」选择与[模型清单](resources/catalog.json)匹配的完整目录。校验后复制，保留原文件。切换模型不会删除旧模型或改动已提交的任务。
- VoxCPM2 和 Fish 默认边生成边播放。播放断续时可选择「先缓冲再播放」或「仅生成 WAV」。停止播放后仍会生成，取消生成会同时停止声音。系统语音在合成结束后试听。
- 要查清等待时间，打开合成页的「详情」，分开看校验、加载和推理。以 M3 Pro 36 GB 的[流式朗读测试](docs/v0.10.0.md)为例，中文三轮的首段中位数为 VoxCPM2 1.92 秒、Fish 3.49 秒。首段到达后，生成速度仍可能跟不上实时播放。
- 可选「轻量推理」让 VoxCPM2 从 10 步降至 6 步，或将 Fish 的主要计算层临时转成 4 位。它可能影响音色、断句和时长。VoxCPM2 支持用文字描述音色和语速，Fish 支持 `[laughing]` 等标记。此版本不接受参考音频。[Fish 权重许可](https://huggingface.co/fishaudio/s2-pro/blob/main/LICENSE.md)对商用另有要求。

![流式语音播放示例](docs/images/live-10.png)

</details>

## 内存与精度

以 [Qwen3.5 9B 8 位](https://huggingface.co/mlx-community/Qwen3.5-9B-8bit) 为例。从「模型库 → 推理精度」选择 4 位，确认额外磁盘空间后就能在本机转换。保留源文件，之后可在两者之间切换。

| 选择 | 单份磁盘 | 进程占用 | 中文 tok/s | 英文 tok/s |
|---|---:|---:|---:|---:|
| 8 位源文件 | 10.45 GB | 10.20 GB | 15.49 | 15.52 |
| 6 位文本副本 | 7.30 GB | 7.96 GB | 19.71 | 19.49 |
| 4 位文本副本 | 5.06 GB | 5.73 GB | 28.10 | 28.01 |
| 3 位文本副本（实验） | 3.95 GB | 4.61 GB | 35.00 | 34.97 |

在这台 M3 Pro 36 GB 上，4 位副本比 8 位源模型少占约 **4.47 GB** 进程内存。代价是部分回答会改变，例如 4 位在一次单位换算中把 1024 答成了 2048。表格来自[本项目的 9B 量化测试](docs/v0.8.0.md)，只比较同一台电脑、同一个模型。源文件含视觉权重，副本仅含文本部分，保留多份时磁盘占用相加。[逐轮记录](docs/measurements/qwen35-9b-8bit-08.json)

<details>
<summary>Auto 怎么选，会自动下载吗？哪些模型能降档？</summary>

- **Auto** 使用已安装的版本，不会自行下载或生成副本。支持的模型还可在回答中调整部分层，或换用准备好的低位副本。换副本需要重新加载并恢复上下文，可能短暂停顿。
- **Auto · 按需量化** 适用于支持此功能的 8 位文本模型。先由你授权，预算不足或压力持续时安排一次本地 4 位转换，等内存恢复后执行。取消或完成后回到普通 Auto。
- **固定精度** 从下次请求生效。内存不够时会排队、提示或让出资源。可以单独移除副本，删除正在使用的精度选项后恢复 Auto。低位权重无法还原丢失的细节。

![在下载前查看源模型、副本与内存预算](docs/images/auto-9b-11.png)

| 模型 | 支持范围 |
|---|---|
| Qwen3 0.6B 和 Qwen3.5 9B 的 8 位版 | 8、6、4、3 位。9B 当前支持文本对话 |
| Qwen3 0.6B、4B、8B 和 14B 的 4 位版 | 4、3 位。3 位为实验选项，尤其容易影响小模型的回答 |
| Qwen3.6 35B P14 | 导入匹配的[本地分片](runtime/micarun/p14_manifest.json)和分词器，可选完整、轻量或极简档。按档位加载专家补偿位 |
| Whisper Base | 16 位、Q8_0、Q5_0，在转写开始时选择 |
| FastMetal | 8 位或最后一步的 16 层前馈使用 6 位 |
| 系统语音与 Apple Vision | 由 macOS 管理 |
| VoxCPM2 和 Fish | 模型库保留发布的源精度。可在「语音合成」单独启用轻量推理，Fish 使用临时混合 4 位，VoxCPM2 保持 4 位并减少扩散步数 |
| 其他 Whisper 与 FastWan | 使用各自已发布的固定档位 |

文本模型默认闲置 120 秒后卸载，流式语音引擎最多保留 30 秒。内存紧张时可以提前释放。系统触发的让出只在本次会话中恢复，神经语音保留已完成的整段，系统语音与转写从头重试。手动「暂停并释放」会取消正在执行和排队的任务，恢复后需重新提交。[逐层切换与 35B 对照](docs/precision-results.md) · [视频恢复测试](docs/video-generation.md)

</details>

## 项目对比

**如果你希望在一台 Mac 上一边转写、一边对话，偶尔还要生成短片，MicaRun 的优势是这些操作共用一个模型库和一份内存预算。** 你可以直接看到哪个任务占着内存，也可以决定某个模型能否降低精度。

下面按使用场景比较。链接指向各项目的官方说明，其他项目也有模型管理和多媒体功能。这里没有做跨项目的同条件跑分。

| 你常做的事 | 适合先看的项目 | MicaRun v0.11.0 的取舍 |
|---|---|---|
| 在终端运行模型，为自己的程序接入推理 | [Ollama 命令行](https://docs.ollama.com/cli)与[对话 API](https://docs.ollama.com/api/chat)，可指定 `keep_alive` | 桌面上完成选模、转写、合成与视频工作，也能从脚本调用同一队列。API 只开放常用子集 |
| 反复试用不同来源的 GGUF、MLX 模型，离线问文档 | [LM Studio](https://lmstudio.ai/docs/app)，提供文档对话和[闲置卸载](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict) | 支持经过适配和校验的有限模型清单，重点在逐模型精度、本地量化与跨任务内存调度 |
| 为多人或多个编程工具持续提供推理服务 | [oMLX](https://github.com/jundot/omlx)，侧重连续批处理与内存、SSD 分层的 KV 缓存 | 面向同一台 Mac 上的个人使用，优先保证前台操作，允许后台任务让出内存并恢复 |
| 部署覆盖文字、图像、音乐、语音和视频的服务 | [LocalAI](https://localai.io/)，提供多类生成能力和兼容接口 | 直接在 Mac 上从视频识别到导出字幕、整理笔记与朗读，接口只监听本机 |
| 为不同平台上的应用集成本地 AI | [Lemonade](https://lemonade-server.ai/)，提供跨平台运行时、命令行、界面与 SDK | 聚焦 Apple Silicon，直接使用 Apple Vision 和 macOS 系统声音，安装包内有可离线使用的基础模型 |

## 本地接口

打开「本地 API」，选择端口，复制本次启动的密钥。默认地址为 `http://127.0.0.1:11439/v1`。配置好 `MICARUN_API_KEY` 环境变量后，可在终端试一次流式对话。

```sh
base="http://127.0.0.1:11439/v1"
curl -fsS "$base/models" -H "Authorization: Bearer $MICARUN_API_KEY"
curl -N "$base/chat/completions" \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"请把 hello 翻译成中文"}],"max_tokens":128,"stream":true}'
```

- 还可调用 `/audio/transcriptions`、`/audio/speech`、`/videos/analysis` 和 `/videos/generations`。查看[完整请求示例与流式 PCM](docs/api.md)或带上密钥读取 `GET /v1/openapi.json`。
- 界面和接口分别保存默认模型。传入 `model` 只覆盖当前请求。API 直接指定模型 ID 时读取源模型，桌面量化副本不作为单独的 API 模型提供。
- 属于 OpenAI 风格的接口子集。服务默认关闭，只接受本机调用。关闭后密钥失效，重新开启会生成新密钥。

## 安装与升级

1. 下载[公证版 DMG](https://github.com/MaxForAI/MicaRun/releases/download/v0.11.0/MicaRun-0.11.0-full-arm64.dmg)，将 MicaRun 拖到「应用程序」，从那里打开。
2. 第一次可直接发一条消息，或打开「语音转写」拖入音频。要试试推荐的模型，打开「模型库」，确认体积和可用空间后再下载。
3. 从 v0.10.0 或更早版本升级时，先保存对话和临时音视频，退出旧版，再手动替换一次。已下载或导入的模型、量化副本、测速记录和设置都会保留。

**应用内更新。** v0.11.0 完整版默认在运行时每天检查一次 GitHub 正式版。可以在「设置 → 软件更新」关闭，也可用「MicaRun → 检查更新…」。发现新版后能先看说明和大小，再点「更新并重启」。应用验证更新清单与安装包的签名。下载可取消，有任务时请等它结束并保存工作再重启。预装更多模型的离线构建请用同类安装包。[更新说明](docs/updates.md) · [设置截图](docs/images/updates-11.png)

**数据与隐私。** 无遥测。自动检查只查询公开更新信息，下载更新包和模型需确认。对话仅保留在当前会话，正常退出时清理临时音视频和任务进度。设置、测速和可选模型位于 `~/Library/Application Support/MicaRun/`。

<details>
<summary>校验下载的安装包</summary>

将 DMG 与 [SHA-256 校验文件](https://github.com/MaxForAI/MicaRun/releases/download/v0.11.0/MicaRun-0.11.0-full-arm64.dmg.sha256)放在同一个文件夹，进入该目录运行下面的命令。校验通过会显示 `OK`。

```sh
shasum -a 256 -c MicaRun-0.11.0-full-arm64.dmg.sha256
```

SHA-256 `1de9faeb5b9f1de69cf9690c2451464f39c7598b5041adb4f2ce36679fc331c4`

</details>

## 本地构建

日常使用推荐上方的公证版。开发构建使用本机临时签名。首次构建需要联网，准备 Apple 命令行工具、Git、Python 3.11+ 与 uv。缺少 CMake 时构建脚本会通过 uv 在项目内获取。

```sh
git clone https://github.com/MaxForAI/MicaRun.git
cd MicaRun
make full
open dist/full/MicaRun.app
```

<details>
<summary>开发、测试与打包命令</summary>

```sh
make build       # 获取精确版本的权重、库与工具，编译，测试并组装 .app
make playback-test  # 静音检查本机播放器，包括缓冲、停止和尾音
make smoke       # 真实 MLX、Whisper、系统语音、并发、暂停与回收
make video-test  # 自制短片、画面识别、自动让出与恢复、语音字幕
make api-test    # 在随机回环端口检查鉴权、流式响应、音频和断连
make recovery    # 在临时副本模拟损坏模型、异常退出和加载时取消
make ui-test     # 测试专用窗口，不录音、不外放
make update-test # 临时应用、临时密钥和本机测试服务器，验证签名、取消和重启
make update-ui-test # 用隔离资料库验证更新界面
make dmg         # 创建只读镜像和对应的 SHA-256 文件
make check-image # 只读挂载，复验签名、依赖、模型、推理和退出

# 完整版
make full             # 一个小型对话模型和 Whisper，输出 dist/full/MicaRun.app
make ui-test FULL=1   # 独立目录验证首次使用和桌面操作
make launch-test FULL=1 # 正式构建启动后正常退出
make precision-kernel # 检查 Metal 权重量化和矩阵乘法
make precision-test  # 真实本地量化、取消、切换和移除
make routing-test    # 本地 API 默认值、覆盖、模型发现和回收，可通过 PACKS 指定额外模型目录
make ui-nine         # 使用 .build/precision-sources/qwen35-9b-8bit 中已验证的源模型
make offline-test     # 子进程树禁止对外建立 IP 连接，检查四类请求和 30 秒释放
make full-dmg check-full-image

# 独立可选测试
make speech-stream-test PACK=/path/to/voxcpm2-4bit  # 在独立目录验证流式朗读、恢复、断连与回收
make speech-latency PACK=/path/to/fish-s2-pro-8bit OUTPUT=.build/fish.json  # 中英文各三轮，BASELINE 可指定旧版应用
make offline          # 将 0.6B 8 位和 4B 也预装至 dist/offline/MicaRun.app
make elastic-test     # 真实 4B 进程内换层、压力让出、恢复及取消
make video-model      # 仅开发复验需要，下载并校验 8.07 GB 视频权重
make ready-app        # 在已执行 full、extras、video-model 后打包预装视频的离线版
make generation-test  # 完整版运行直跑、让出、恢复和逐帧检查
make offline-five     # 对测试进程断网，重新测量五类任务与闲置释放
make ui-video         # 在独立窗口生成并保存 MP4
make budget-test      # 仅降低测试调度器的预算，验证前台请求和视频降档
make reclaim-test     # 使用 ready-app 断网验证五个进程同时退出、恢复和清理
```

修改桌面或调度代码后可用 `make test app` 复用已下载的构建依赖。开发机如缺少麦克风授权仍可运行上述测试。权重下载自固定的 Hugging Face 提交，打包前逐项比对长度和摘要。Python 与 MLX 版本分别锁定在 `tools/python_runtime.py`、`requirements.lock` 和 `tools/mlx_wheels.json`。

</details>

## 设计与版本

[首版技术设计](docs/architecture.md) · [参与开发](CONTRIBUTING.md) · [运行中换层与调度](docs/elastic-design.md) · [模型库设计](docs/model-library-design.md)

<details>
<summary>验证记录与版本文档</summary>


- [版本计划与发布门槛](docs/plan.md)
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

</details>

[项目代码采用 Apache-2.0](LICENSE)。模型与引擎各自遵循[上游许可和第三方声明](licenses/README.md)。仓库不含模型权重、安装包或私人对话。
