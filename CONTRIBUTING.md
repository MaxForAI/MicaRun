# 参与 MicaRun 开发

从[构建与测试](docs/integration.md#build-and-test)开始。若只改调度策略，可以在装有 Python 3.11+ 的开发环境运行 `make test`，无需下载模型。原生和集成测试需要 Apple Silicon Mac。请使用合成样本或明确有权使用的本地文件。

## 代码入口

| 改动 | 从这里开始 | 如何校验 |
|---|---|---|
| 菜单、窗口、权限和系统文件面板 | `app/main.swift`、`app/Media.swift`、`app/Bridge.swift` | `make ui-test`，手工检查权限和文件面板 |
| 对话、工作台和页面交互 | `app/web/` | 桌面和最小窗口、明暗外观、切换页面、停止与重试 |
| 内存、调度、回收 | `runtime/micarun/machine.py`、`planner.py`、`controller.py` | `make test smoke recovery offline-test` |
| 模型目录与安装 | `resources/catalog.json`、`catalog.py`、`store.py` | 校验失败、取消、原子发布、重启、手动锁定 |
| 推理引擎 | `runtime/worker.py`、`runtime/micarun/engines.py`、`runtime/micarun/native_chat.py`、`native/FoundationWorker.swift`、`native/VideoWorker.swift` | 中英文离线冒烟、格式错误、超时、断开和进程回收 |
| 多模型路由与本机接口 | `runtime/micarun/routing.py`、`api_inputs.py`、`api_server.py`、`openapi.py` | `make api-test routing-test`，验证独立默认值、单次覆盖、未安装、接口发现和鉴权。`uv run tools/sdk_smoke.py` 可额外检查 Python 客户端与 OpenAPI 3.1 |
| 语音合成与内存控制 | `runtime/speech.py`、`runtime/micarun/speech.py`、`voice_load.py`、`voice_decode.py`、`fish_decode.py` | `make speech-test` 与 `make speech-stream-test`。用 `PACK` 指定已校验的本地模型目录，检查中断恢复、采样连续性、断连和空闲释放 |
| 流式播放与计时 | `app/LiveSpeech.swift`、`app/Media.swift`、`tools/speech_latency.py` | `make playback-test` 静音检查播完与取消。参照[语音实测](docs/v0.10.0.md)分开记录首包、播放器首个有效信号与合成结束 |
| 封包和核验 | `tools/stage.py`、`verify.py`、`dmg.sh`、`check_image.sh` | 完整包和标准包分别测试，检查第三方声明 |

## 新模型和新任务

1. 同一任务的新量化版本需提供上游来源、许可、精确提交、允许文件列表、长度和摘要，并记录估算内存的测量依据。仅包含本地加载必需的数据。新架构的加载代码在项目内单独审查。
2. 新任务先定义参数校验、队列优先级、并发通道、预算和可取消行为。只允许调度器启动工作进程。应用和 API 共用同一套准入规则。
3. 对于长任务，定义可安全保存进度的时刻、源文件变更检查、释放和恢复协议。无进度保证的引擎在取消后明确要求重跑。
4. 提交最小可重放样例，覆盖成功、错误、用户取消与宿主退出。至少证明一次旧进程退出。新增编译依赖要记录适用系统和第三方声明，并在安装镜像内验证。

## 提交问题

建议提供版本号、芯片、统一内存、macOS 版本、安装包类型、模型 ID、空闲设置和可重复步骤。资源问题请注明冷启动或热复用、同时运行的任务、首字时延、工作进程物理占用与系统压力。性能结论请注明样本数量与失败次数。请移除密钥、原始对话、个人文件名和不必要的媒体内容。

本地开发验证与向其他用户公开发布是两个环节。公开发布前仍需用发行身份签名、公证、复核二进制和模型再分发条件，并在目标 macOS 版本的独立设备上做安装验证。
