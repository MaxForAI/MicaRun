# MicaRun · v0.13.0 本地预览

**一个 Apple Silicon Mac 应用，按需运行对话、语音和视频。** 安装时只带一个用于首轮对话和测速的文本模型。其余权重可以等到第一次使用时再选。支持 macOS 14 及以上。

[预览版变化与实测](docs/v0.13.0.md) · [本地 API](docs/api.md) · [公开版 v0.11.0 说明与项目对比](https://github.com/MaxForAI/MicaRun/blob/af7c31f3ff997185a5ba44ad8b077f598df8c3fb/README.md#项目对比)

> 此分支供本地测试。MicaRun Preview 使用独立的模型目录和偏好设置，关闭应用内更新。请保留已安装的 MicaRun。公开下载页仍对应 v0.11.0。

## 先试一轮

1. 打开 `dist/preview/MicaRun Preview.app`。点击「打个招呼」可以先看示例，按回车发送。无须登录或下载模型。
2. 点击「查看本机性能」了解芯片、内存和实测速度。需要写作或推理时，到模型库看建议，确认后下载。切换模型前可以保留当前草稿。
3. 在「设置 → 界面语言」切换简体中文、English、日本語、한국어，或跟随系统。导航、菜单和正文一起切换，草稿与对话保留原文。

## 哪些功能需要下载

| 任务 | 首次启动 | 可选模型与操作 |
| --- | --- | --- |
| 对话 | Gemma 3 270M IT，4 位 DWQ，约 190 MB。适合问候和短句 | Qwen3、Qwen3.5、DeepSeek R1 Distill、Phi 等。按厂商筛选，查看模型来源和精度 |
| 语音转写 | 先选择转写模型 | Whisper Tiny、Base、Small 或 Large v3 Turbo Q5。导入音频、录音、语音输入、导出 SRT |
| 朗读 | 使用 Mac 已安装的系统声音，可生成 WAV | Kokoro、Qwen3-TTS、VoxCPM2 和 Fish。保存常用音色，可逐条授权给本地 API |
| 视频分析 | Apple Vision 识别画面文字与标签 | 安装 Whisper 后可分析音轨、搜索字幕并导出报告 |
| 视频生成 | 先选择生成模型 | FastMetal 1.3B QAD、FastWan 2.1，生成本地无声 MP4 |
| 本地接口 | 默认关闭。开启后仅监听本机回环地址，退出后密钥失效 | 可独立指定各项默认模型，发现已安装模型和授权音色，支持 SSE 和流式 PCM |

模型库中的「来源」链接仅供查阅。可直接使用的版本列在对应功能的选择器内。程序不会因为打开页面或调用 API 自动下载缺失的权重。

## 内存与精度

- **自动选择**　按任务选择均衡、智能优先或性能优先，也可优先节省内存。手动选择模型时尊重指定的版本。内置 Gemma 使用固定 4 位。
- **逐模型精度**　适用的模型支持 Auto 或固定精度。例如下载 Qwen3.5 9B 8 位后，可在本机生成 6 位、4 位或实验性 3 位文本副本。源文件保留。低位版本会改变部分回答，详见[量化实测](docs/v0.8.0.md)和[逐层精度对照](docs/precision-results.md)。
- **共用调度**　桌面与 API 共用内存预算。运行状态显示进程占用、排队、让出及恢复。文本模型默认空闲 120 秒卸载。可手动释放闲置模型、暂停并保留任务进度，或停止任务并释放。退出前请保存对话和临时音视频。
- **流式朗读**　在已安装的 VoxCPM2 或 Fish 中选择边生成边播放、先缓冲再播放或仅生成 WAV。合成详情会分开显示加载和推理时间。[语音测试记录](docs/v0.10.0.md)

## 数据与隐私

预览版的模型、音色、偏好与测速记录单独保存在 `~/Library/Application Support/MicaRun Preview/` 和应用自己的偏好域。已安装版使用 `~/Library/Application Support/MicaRun/`。对话只在本次会话中保留。模型下载需要联网，装好的功能可以离线使用。请在使用第三方模型前核对[相应许可](licenses/README.md)。

## 构建与验证

需要 Apple Silicon Mac、Apple 命令行工具、Git、Python 3.11+ 和 uv。首次构建联网获取锁定的运行库与模型。普通用户只需打开已经构建的应用。

```sh
make preview
open "dist/preview/MicaRun Preview.app"
```

重新组装前请先退出预览版。以下命令复用已准备的依赖和本地模型。

```sh
make test
make preview-smoke
make preview-ui-test
make input-ui-test layout-ui-test
make preview-image
```

`preview-image` 生成仅供本机使用的临时签名镜像和校验文件。预览测试使用临时资料库。复现断网、故障恢复和 API 测试的方法见[实测记录](docs/v0.13.0.md#验证与复现)。

## 设计与版本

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
