<p align="center">
  <img src="app/web/mark.svg" alt="MicaRun" width="76" height="76">
</p>

<h1 align="center">MicaRun</h1>

<p align="center"><strong>在一台 Mac 上完成对话、转写、朗读与视频处理。</strong><br>
Local chat, speech and video in one Mac app, with a shared memory budget.</p>

<p align="center">
  <a href="https://github.com/MaxForAI/MicaRun/releases/download/v0.13.0/MicaRun-0.13.0-full-arm64.dmg"><strong>下载公开版 v0.13.0</strong></a>　·　
  <a href="https://github.com/MaxForAI/MicaRun/releases/tag/v0.13.0">版本说明</a>　·　
  <a href="docs/api.md">本地 API</a>　·　
  <a href="LICENSE">Apache 2.0</a>
</p>
<p align="center">Apple Silicon · macOS 14+ · Developer ID 签名 · Apple 公证</p>

[升级前保留旧版内置模型](docs/v0.13-release.md) · [0.5B–72B 模型清单与实测](docs/v0.13-models.md) · [自动精度与任务恢复](docs/v0.13-runtime.md) · [项目对比](#项目对比) · [应用内更新](docs/updates.md)

**v0.13.0 随包只带一款 270M 文本模型。** 不用单独安装推理服务，离线即可开始对话、检测本机性能。界面支持中文、英文、日文和韩文。需要转写、进阶语音或视频生成时再按需安装权重。

> **从 v0.11 或 v0.12 更新前**，如果你要在断网时继续使用旧包附带的 Qwen3 0.6B 和 Whisper Base，请先[复制这两个模型目录](docs/v0.13-release.md)。它们在新版中改为选装。已下载到资料库的模型和原有设置会保留。

## v0.14.0 本地测试版

上面的下载链接仍指向 v0.13.0。以下功能已在本地版加入，详见[使用说明和实测记录](docs/v0.14.0.md)。

- **自动选模型**　在模型库点「仅手动」或「自动候选」。可以先检查手头的权重，按中文、英文、日文、韩文分别查看任务得分、首字和内存采样，决定哪些模型加入自动选择。选择具体模型或精度时，手动设置优先。
- **长任务让行**　后台正在生成时，前台请求可以复用同一模型、相同精度的权重。压力过高时仍允许工作进程退出。查看[交接实测](docs/v0.14.0.md#同模型交接)了解短请求等待和长任务总耗时。
- **会议与文档**　把转写变成带时间的要点和待办，按原句回听。可以导入文字版 PDF、Markdown 和文本，离线搜索、向本地模型提问、回查引用、导出 Markdown。是否留存录音副本单独决定。
- **本地 API**　支持文本数组、部分 JSON Schema、函数参数增量、无状态 Responses 和文本向量。需要退出后取回结果时，显式提交[可恢复作业](docs/api.md)。本地 API 页面可以在关闭服务时管理作业。
- **找回旧版随包模型**　在模型库点「从旧版应用导入…」，选择旧应用或只读安装镜像内的应用。旧版 Qwen3 0.6B 与 Whisper Base 校验通过后写入资料库，已有的同版本文件直接复用。

## 先试一轮

1. 下载并打开 DMG，把 MicaRun 拖入「应用程序」并打开。已有 v0.11 以上完整版也可在应用内检查更新。点击「打个招呼」可以先看示例，按回车发送。无须登录或下载模型。
2. 点击「查看本机性能」了解芯片、内存和实测速度。需要写作或推理时，到模型库看建议，确认后下载。切换模型前可以保留当前草稿。
3. 在「设置 → 界面语言」切换简体中文、English、日本語、한국어，或跟随系统。导航、菜单和正文一起切换，草稿与对话保留原文。

在输入框的「自动选择」旁看本轮模型和精度。多个模型等待调度时显示「发送时选择」，运行时显示实际模型，卸载后标明上次使用的模型。若已手动指定模型，选择器直接显示名称。

![首页的自动选择和当前模型](docs/images/chat-13-auto.png)

## 在模型库里选一款合适的模型

构建 1302 新增 **20 家提供方的 65 款文本模型、67 个可下载版本**，从 0.5B 的问答、代码模型到 72B 的 3、4、8 位权重。按厂商、参数量和用途筛选，点模型名称查看版本、许可、API ID 和验证情况。公开版中新增的版本默认手动选择，本地 v0.14.0 支持检查后加入自动候选。安装包仍只含 270M 入门模型。

- 想立即试用，选「对话 → ≤1B」，勾选「仅预算内」。中文短问答可先试 Qwen2.5 0.5B 或 Gemma 3 1B。
- 想看更大的模型，取消「仅预算内」。下载大小按 GB，预留内存按 GiB，两项分开显示。超预算的模型依然可以查阅和下载，实际运行时由调度器再次检查。
- [模型清单和验证记录](docs/v0.13-models.md)区分了 67 个版本的结构检查和其中 6 个版本的本机生成测试。支持范围限文本，原模型的其他输入方式和各家许可见来源页。

![按厂商、规模和预算筛选模型](docs/images/catalog-13.png)

## 哪些功能需要下载

| 任务 | 首次启动 | 可选模型与操作 |
| --- | --- | --- |
| 对话 | Gemma 3 270M IT，4 位 DWQ，约 190 MB。适合问候和短句 | Qwen、DeepSeek、Gemma、Llama、Mistral、Kimi、Phi、GLM、gpt-oss 等，可选择已安装的模型或导入本机权重 |
| 语音转写 | 先选择转写模型 | Whisper Tiny、Base、Small 或 Large v3 Turbo Q5。导入音频、录音、语音输入、导出 SRT |
| 朗读 | 使用 Mac 已安装的系统声音，可生成 WAV | Kokoro、Qwen3-TTS、VoxCPM2 和 Fish。保存常用音色，可逐条授权给本地 API |
| 视频分析 | Apple Vision 识别画面文字与标签 | 安装 Whisper 后可分析音轨、搜索字幕并导出报告 |
| 视频生成 | 先选择生成模型 | FastMetal 1.3B QAD、FastWan 2.1，生成本地无声 MP4 |
| 本地接口 | 默认关闭。开启后仅监听本机回环地址，退出后密钥失效 | 可独立指定各项默认模型，发现已安装模型和授权音色，支持 SSE 和流式 PCM |

模型库中的「来源」链接仅供查阅。可直接使用的版本列在对应功能的选择器内。程序不会因为打开页面或调用 API 自动下载缺失的权重。

## 自动精度和任务恢复

- **自己选模型，自动调精度**　在模型库选择已安装的版本，或者用「导入 MLX 文件夹…」加入兼容的本机对话模型。选择 Auto 后，首次推理会用内置的四语和代码样例校准。点击模型右侧的 ⓘ 可以查看架构、校准结果和可生成的副本。
- **内存紧张时**　长回答可先降低部分前馈层的精度，压力缓解后再恢复原始权重。持续紧张时可改用同一模型通过检查的低位副本。过渡时需要重建上下文，可能短暂停顿。校准结果不理想时保留原精度。手动锁定的精度不会随压力切换。
- **本机生成副本**　例如 8 位仿射权重可以生成 6、4 或 3 位副本，原文件保留。Auto 默认使用已有文件。「Auto · 按需量化」需单独启用，允许在需要时生成 4 位副本。4 位副本偏差较大时会试用更小的权重分组，仍未通过检查时不会自动使用。低位版本可能改变回答，详见[生成规则与测试结果](docs/v0.13-runtime.md)。
- **前台优先**　桌面和 API 共用内存预算。可以将较长的任务转到后台，让出资源后自动续跑。对话模型默认空闲 120 秒卸载。
- **重开后继续**　在「运行状态 → 未完成的任务」逐项继续或删除。对话保留已生成内容，转写按音频片段、朗读按段落、视频分析按帧、视频生成按阶段、量化按数据块继续。重新启动时不会自动播放声音。
- **流式朗读**　在已安装的 VoxCPM2 或 Fish 中选择边生成边播放、先缓冲再播放或仅生成 WAV。合成详情会分开显示加载和推理时间。[语音测试记录](docs/v0.10.0.md)

| 自动精度 | 继续未完成的任务 |
| --- | --- |
| [![校准和副本](docs/images/precision-1301.png)](docs/images/precision-1301.png) | [![重开后恢复](docs/images/recovery-1301.png)](docs/images/recovery-1301.png) |

## 项目对比

**如果你希望在一台 Mac 上一边转写、一边对话，偶尔还要生成短片，MicaRun 的优势是这些操作共用一个模型库和一份内存预算。** 你可以直接看到哪个任务占着内存，也可以决定某个模型能否降低精度。

下面按使用场景比较。链接指向各项目的官方说明，其他项目也有模型管理和多媒体功能。这里没有做跨项目的同条件跑分。

| 你常做的事 | 适合先看的项目 | MicaRun v0.13.0 的取舍 |
|---|---|---|
| 在终端运行模型，为自己的程序接入推理 | [Ollama 命令行](https://docs.ollama.com/cli)与[对话 API](https://docs.ollama.com/api/chat)，可指定 `keep_alive` | 桌面上完成选模、转写、合成与视频工作，也能从脚本调用同一队列。API 只开放常用子集 |
| 反复试用不同来源的 GGUF、MLX 模型，离线问文档 | [LM Studio](https://lmstudio.ai/docs/app)，提供文档对话和[闲置卸载](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict) | 支持目录内版本和经过本机检查的 MLX 文本模型，重点在逐模型精度、本地量化与跨任务内存调度 |
| 为多人或多个编程工具持续提供推理服务 | [oMLX](https://github.com/jundot/omlx)，侧重连续批处理与内存、SSD 分层的 KV 缓存 | 面向同一台 Mac 上的个人使用，优先保证前台操作，允许后台任务让出内存并恢复 |
| 部署覆盖文字、图像、音乐、语音和视频的服务 | [LocalAI](https://localai.io/)，提供多类生成能力和兼容接口 | 直接在 Mac 上从视频识别到导出字幕、整理笔记与朗读，接口只监听本机 |
| 为不同平台上的应用集成本地 AI | [Lemonade](https://lemonade-server.ai/)，提供跨平台运行时、命令行、界面与 SDK | 聚焦 Apple Silicon，直接使用 Apple Vision 和 macOS 系统声音，安装包内有可离线使用的基础模型 |

## 数据与隐私

预览版的模型、音色、偏好与测速记录单独保存在 `~/Library/Application Support/MicaRun Preview/` 和应用自己的偏好域。正式版使用 `~/Library/Application Support/MicaRun/`。默认在本机暂存未完成的桌面任务，包含继续所需的输入、部分录音和进度。完成、取消或删除任务后移除对应进度。可在「设置 → 保留未完成的任务」关闭新任务的保存。实时语音和普通 HTTP 请求不进入跨会话恢复列表。v0.14.0 中，只有明确提交给 `/v1/jobs` 的作业会在本机保存输入、进度和结果，当前访问密钥可管理这些作业。会议、文档与对话资料默认为仅本次使用，可选保存 7 天、30 天或直到手动删除。临时音视频请在退出前另行保存。模型下载需要联网，装好的功能可以离线使用。请在使用第三方模型前核对[相应许可](licenses/README.md)。

安装包中的 Gemma 3 270M IT 由 Google 提供，使用 mlx-community 的 DWQ 转换。使用与分发模型和衍生品须遵守 [Gemma 条款](https://gemma.ai/resources/terms/)及其第 3.2 节和[使用限制](https://gemma.ai/resources/prohibited-use/)。安装包内含条款副本。应用源码采用 Apache-2.0。

## 构建与验证

需要 Apple Silicon Mac、Apple 命令行工具、Git、Python 3.11+ 和 uv。首次构建联网获取锁定的运行库与模型。普通用户只需打开已经构建的应用。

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

若当前预览版仍在运行，用 `make preview-snapshot` 生成按构建号分开的应用和镜像。各预览构建共用同一个预览资料库，请勿同时运行。`preview-image` 生成默认目录下仅供本机使用的临时签名镜像和校验文件。预览测试使用临时资料库。复现断网、恢复和接口测试的方法见 [v0.13.0 记录](docs/v0.13.0.md#验证与复现)和 [v0.14.0 记录](docs/v0.14.0.md#复现)。

## 设计与版本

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

本仓库不存储模型权重、可执行文件、私有对话或上游源码副本。
