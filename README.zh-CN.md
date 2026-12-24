<p align="center">
  <img src="app/web/mark.svg" width="60" height="60" alt="">
</p>

<h1 align="center">MicaRun</h1>

<p align="center">
  <strong>多个 Mac 应用，共用一份已加载的 AI 模型。</strong><br>
  MicaRun 是面向 Apple 芯片的开源本地 AI 运行时。用 Swift、命令行或本机 API 调用文本、语音和视频模型。
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip"><strong>下载文本开发包</strong></a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="docs/integration.md#embed-in-swift">Swift SDK</a> ·
  <a href="#本地-api">本地 API</a> ·
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg">下载 Mac 应用</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/tag/v0.19.0">v0.19.0</a> · macOS 14+ · Apple silicon ·
  <a href="LICENSE">Apache 2.0</a> ·
  <a href="licenses/README.md">模型许可</a>
</p>

写作应用在后台起草文章，你在另一个应用临时提了个问题。**MicaRun 可以先暂停草稿，让同一个模型回答，再从刚才的位置继续写。** 应用默认各自独立，经邀请后共享。模型空闲后自动释放。

![两个应用轮流使用同一个推理进程。草稿暂停，前台问答完成，草稿继续，最后空闲卸载。](docs/images/handoff-19.zh-CN.svg)

用 v0.19 签名文本包在 M3 Pro 上实测，[两个客户端共享 Gemma](docs/benchmarks.md#sharing-one-copy) 后，推理进程的合计内存从 1,296.4 MiB 降到 649.9 MiB，**减少 49.9%**。另一次[连续 20 分钟的混合测试](docs/benchmarks.md#signed-text-kit)中，**200 轮后台草稿全部恢复**。

[MLX · GGUF · Apple Foundation Models](#模型与精度) · [开发包](#开发包) · [性能实测](#性能实测) · [项目对比](#项目对比)

## 快速开始

把[文本开发包 ZIP](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip) 和 [SHA-256 校验文件](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip.sha256) 下载到同一个新文件夹，在这里打开终端。按顺序执行，任一校验失败就先停下。随包附带 **Gemma 3 270M IT 4 位**，可直接离线对话。macOS 首次安全检查可能需要联网。

```sh
shasum -a 256 -c MicaRunKit-Text-0.19.0-arm64.zip.sha256
ditto -x -k MicaRunKit-Text-0.19.0-arm64.zip .
cd MicaRunKit-Text
shasum -a 256 --quiet -c MANIFEST.sha256
./micactl plan chat
./micactl ask "请用一句中文打招呼。"
```

`plan` 估算当前内存能否容纳任务，不加载权重。`ask` 启动一个独立的运行时，回答后退出。无需打开 MicaRun 桌面应用或另装 Python。

### 让两个客户端共用一个模型

在解压出的 `MicaRunKit-Text` 目录里开两个终端。**终端一**启动服务，等它显示 `Ready`。连接文件含有凭据，请使用个人目录下未被占用的新路径，勿外传。

```sh
./micactl serve --connection "$HOME/.micarun-demo.json"
```

在**终端二**用两个独立的命令行进程提问，再查看状态。

```sh
host="$HOME/.micarun-demo.json"
./micactl --connect "$host" ask "说出一颗行星。"
./micactl --connect "$host" ask "说出一颗卫星。"
./micactl --connect "$host" status
```

全新资料库应显示 `warm gemma3-270m-dwq`，推理进程数为 1。在终端一输入 `release` 释放空闲模型，再输入 `stop` 关闭服务并移除连接文件。这里验证了模型复用。[后台让行测试](docs/benchmarks.md#signed-text-kit)会在草稿仍在生成时插入前台请求。

## 开发包

| 下载 | 随包能力 | 按需添加 |
| --- | --- | --- |
| [**Text 文本**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip) · 248 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip.sha256) | 流式对话、导入模型、共享调度、持久任务 | MLX 模型或兼容的 GGUF 文件 |
| [**Speech 语音**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Speech-0.19.0-arm64.zip) · 249 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Speech-0.19.0-arm64.zip.sha256) | 文本包全部功能、macOS 系统朗读、Whisper 转写 | 转写需要 Whisper 权重 |
| [**Full 完整**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-0.19.0-arm64.zip) · 270 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-0.19.0-arm64.zip.sha256) | 语音包全部功能、神经语音、Apple Vision 视频分析、字幕和视频生成 | 按需下载 Fish、VoxCPM2、Whisper 和视频模型 |

每个包都有引擎、Swift SDK、`micactl`、Gemma 和[可运行的示例](Examples/QuickStart/Sources/QuickStart/Example.swift)。装有 Swift 5.9 或更新版本时，在任一解压后的开发包目录执行下面的命令。

```sh
swift run --package-path Examples/QuickStart --scratch-path ../MicaRunExampleBuild \
  -c release QuickStart "$PWD/engine" "请用一句中文打招呼。"
```

[嵌入 Swift 应用](docs/integration.md#embed-in-swift) · [邀请其他应用](docs/integration.md#share-one-model) · [保存和恢复任务](docs/integration.md#saved-jobs) · [从源码构建](docs/integration.md#build-and-test)

## 桌面应用

[下载已签名并通过 Apple 公证的 DMG](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg) · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg.sha256)。拖入「应用程序」并打开。在「模型库」导入模型、对比精度，或在下载前检查内存是否够用。桌面版还提供文档检索和会议工具。

**升级提示**　v0.18 支持应用内更新。v0.17 及更早版本请先保存工作，退出旧版，再手动安装新 DMG。保留原资料库。v0.11 和 v0.12 如需[离线导入旧版随包模型](docs/updates.md)，请先保留旧应用或旧 DMG。

## 本地 API

在桌面应用的「本地 API」中打开接口并复制密钥。在 zsh 或 Bash 中单独执行 `read -rs MICARUN_API_KEY`，粘贴密钥后按回车。端口以应用中显示的为准。

```sh
curl -fsS http://127.0.0.1:11439/v1/chat/completions \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma3-270m-dwq","messages":[{"role":"user","content":"请用一句中文打招呼。"}],"max_tokens":48}'
```

从 `choices[0].message.content` 读取回答。接口仅监听本机，默认关闭，每次开启都会生成新密钥。查看 [OpenAI 兼容范围](docs/api.md)和[语音与视频调用](docs/integration.md#speech-and-video)。

## 模型与精度

| 文本引擎 | 可用模型 | 精度与恢复 |
| --- | --- | --- |
| **MLX** | 随包 Gemma、兼容的 MLX 目录 | 可恢复已保存的文本任务。兼容模型支持本地量化，通过校准后可逐层调整。 |
| **GGUF** · llama.cpp | 兼容的单文件和分片 GGUF | 沿用文件中的权重精度，可选 KV 精度并恢复已保存的文本任务。不提供 GGUF 重新量化。 |
| **Apple Foundation Models** | macOS 26 及以上，且 Apple Intelligence 已就绪 | 只支持实时对话，精度由系统管理。 |

**v0.19 新增**　生成途中如果内存紧张，且原窗口改用 8 位缓存后能装下，Auto 可将兼容 MLX 或 GGUF 对话的 KV 缓存从 16 位降至 8 位，每轮最多一次。切换时可能短暂停顿并影响后续内容。权重精度单独设置，手动固定的 KV 精度保持不变。[运行机制](docs/v0.19.0.md#能力与边界)

<details>
<summary>两组总分都是 6/24，为什么 Auto 仍为韩语保留了 16 位缓存？</summary>

本机用 Qwen3 0.6B 逐题对比。8 位 KV 多答对了一道日语题，同时答错了一道之前能通过的韩语改写题。检测后 Auto 会在韩语中避开这个组合，仍可手动选择。[逐题记录](docs/measurements/precision-1907.json)

<img src="docs/images/quality-19.zh-CN.png" width="570" alt="模型库中、英、日、韩四种语言逐项对比，标出了 8 位 KV 下退步的韩语改写任务。">

</details>

## 性能实测

Apple M3 Pro · 36 GiB · macOS 27.3。以下均为 MicaRun 实测。[方法与原始数据](docs/benchmarks.md)

| 测试 | 结果 | 测试条件 |
| --- | --- | --- |
| [签名文本包](docs/benchmarks.md#signed-text-kit) · 1907 | **800 次请求**，200 轮后台草稿全部恢复，空闲后推理进程归零 | Gemma 3 270M IT 连续运行 20 分钟，每轮四次客户端请求 |
| [GGUF 让行](docs/v0.19.0.md#同一模型让行) · v0.19 开发阶段 | 中文 **521 → 63 ms**，英文 **500 → 62 ms** | Qwen3 0.6B，从重新加载权重改为保留权重后，前台首字等待时间各三轮中位数 |
| [32K 窗口](docs/v0.19.0.md#长输入下的内存与速度) · v0.19 开发阶段 | MLX **4.62 → 3.51 GiB**，GGUF **3.72 → 2.08 GiB** | KV 从 16 位降至 8 位，推理进程峰值采样的三轮中位数。两组预填充都变慢了。 |
| [生成中下调预算](docs/precision-1906.md) · 1905 → 1906 | 完成 **0/12 → 12/12** | 只测 16 位 KV 放不下、8 位 KV 还能放下的边界条件。 |

[五款模型怎么选](docs/benchmarks.md#choosing-a-model) · [SSD 前缀复用](docs/benchmarks.md#prefix-reuse) · [语音延迟](docs/benchmarks.md#speech-and-foreground-work) · [复测步骤](docs/benchmarks.md#reproduce-the-results)

## 项目对比

✅ 已有依据　◐ 需单独后端　❌ 不满足本项条件　— 未核实　[判定标准和项目来源](docs/runtime-comparison.md)

| 功能 | **[MicaRun](docs/integration.md)** | Ollama | LM Studio | oMLX | llama.cpp | LocalAI | Lemonade |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **后台写作给前台让行** | ✅ | — | — | — | — | — | — |
| **重启后续写未完成回答** | ✅ | — | — | — | — | ✅ | ❌ |
| **生成中调整逐层权重** | ✅ | — | — | — | — | — | — |
| Swift 嵌入 | ✅ | — | — | — | ✅ | — | — |
| 随包自带对话权重 | ✅ | ❌ | ❌ | ❌ | ❌ | — | — |
| 视频生成 | ✅ | — | — | — | — | ✅ | ✅ |
| 语音识别和合成 | ✅ | ✅ | — | ✅ | ✅ | ✅ | ✅ |
| 卸载后复用 KV | ✅ | ✅ | ❌ | ✅ | ✅ | ✅ | ✅ |
| 空闲自动卸载 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Chat Completions API | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| GGUF 文本模型 | ✅ | ✅ | ✅ | ◐ | ✅ | ✅ | ✅ |

前三项分别指正在生成的草稿、已保存的任务和通过校准的 MLX 层。部分能力需额外模型或特定平台。这里只对比功能，速度与内存数据来自 MicaRun 单独测试。

## 数据与隐私

- 推理在本机完成。下载模型、检查更新需要联网。本机 API 不会按请求自动下载缺失的模型。
- SSD 前缀缓存默认关闭。缓存可能包含敏感信息，没有额外加密。关闭写入后，已有数据会保留到主动清空或到期。[限制和清理](docs/updates.md#升级与恢复)
- 源码采用 [Apache 2.0](LICENSE)。再分发前请查看 [Gemma 条款](https://gemma.ai/resources/terms/)、[使用限制](https://gemma.ai/resources/prohibited-use/)和[第三方声明](licenses/README.md)。

## 文档

[接入指南](docs/integration.md) · [Swift 与命令行](docs/runtime-kit.md) · [本机 HTTP](docs/api.md) · [v0.19.0 说明和实测](docs/v0.19.0.md) · [贡献指南](CONTRIBUTING.md)

## 设计与版本

[v0.19.0 三种文本引擎与精度管理](docs/v0.19.0.md) · [1907 精度与队列验证](docs/precision-1907.md) · [1906 动态 KV 验证](docs/precision-1906.md)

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
