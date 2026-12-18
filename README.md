# MicaRun

MicaRun 是一款面向 Apple Silicon Mac 的本地 AI 应用。装一个软件，就能对话、转写、合成语音、分析视频。四类任务共用内存预算，空闲后自动卸载模型。

![MicaRun 本地对话界面](docs/images/home.png)

## 安装与试用

选择一个版本即可。推荐在可用空间充足的 Mac 上安装完整离线版。标准版体积更小，可按需扩充模型。两者使用同一应用标识和设置，不必同时安装。

| 构建 | 本地镜像 | 打开即可用的文本模型 |
|---|---|---|
| 完整离线版 | `dist/MicaRun-0.3.0-full-arm64.dmg` | Qwen3 4B Instruct 2507 4-bit、Qwen3 0.6B 8-bit 和 4-bit |
| 标准版 | `dist/MicaRun-0.3.0-arm64.dmg` | Qwen3 0.6B 4-bit，其他两档在模型库里可选下载 |

1. 打开镜像，将 MicaRun 拖进「应用程序」，然后打开。本地也可以直接运行 `dist/full/MicaRun.app` 或 `dist/MicaRun.app`。目标系统为 macOS 14+，仅支持 Apple Silicon。当前为本机临时签名构建，尚未通过 Apple 公证。
2. 在「本地对话」中提问。首个请求触发模型加载，后续复用已加载模型。自动模式按内存余量和偏好选档，也可以在输入框中锁定具体模型。对话模型可能答错或偏离格式要求。
3. 在「语音合成」中输入中英文，生成 WAV，试听或保存。在「语音转写」中导入文件或主动录音，复制文本或导出 SRT。内置 Whisper Base 在 CPU 运行。音频导入上限为 250 MiB、30 分钟，录音上限 10 分钟。朗读使用系统本地声音，缺少对应声音时需在系统设置中选择或安装。
4. 在「视频分析」中选择 MOV、MP4 或 M4V，设置采样间隔并开始。可搜索画面文字、标签或语音字幕，导出报告、SRT 或发送到本地对话草稿。支持 4 GiB、30 分钟内的视频，最多 120 个采样点。使用 Vision 分析抽样画面，不能生成视频。
5. 在「运行状态」查看任务、进程和内存。「暂停并释放」会取消在途和排队任务，等待本应用的推理进程退出。恢复接单后下个请求才重新加载模型，已取消的任务需要重新提交。
6. 需要其他客户端接入时可手动开启[本地 API](docs/api.md)。该功能只监听本机，退出应用后不会保持运行。

![从带声音的样片中提取画面文字和时间点](docs/images/video.png)

内置功能不要求安装 Python、包管理器、oMLX、LocalAI 或服务器，不要求账号或外部密钥。默认不监听网络，无遥测或自动模型下载。对话仅在当前窗口保留，正常退出时移除临时音频，用户自行导出的文件保留。设置和可选模型位于 `~/Library/Application Support/MicaRun/`。

## 本地构建

仅开发者需要 Apple 命令行工具（Swift、clang、系统 SDK）、Git、Python 3.11+ 和 uv。没有 CMake 时构建脚本会在项目内通过 uv 获取。初次构建需要联网。请在 Apple Silicon Mac 的项目根目录执行。

```sh
make build       # 获取精确版本的权重、库与工具，编译，测试并组装 .app
make smoke       # 真实 MLX、Whisper、系统语音、并发、暂停与回收
make video-test  # 自制短片、画面识别、自动让出与恢复、语音字幕
make api-test    # 在随机回环端口检查鉴权、流式响应、音频和断连
make recovery    # 在临时副本模拟损坏模型、异常退出和加载时取消
make ui-test     # 测试专用窗口，不录音、不外放
make dmg         # 创建只读镜像和对应的 SHA-256 文件
make check-image # 只读挂载，复验签名、依赖、模型、推理和退出

# 完整离线版
make full             # 含所有目录权重，输出 dist/full/MicaRun.app
make ui-test FULL=1   # 在三种模型间实际切换
make launch-test FULL=1 # 正式构建启动后正常退出
make offline-test     # 子进程树禁止对外建立 IP 连接，检查四类请求和 30 秒释放
make full-dmg check-full-image
```

修改桌面或调度代码后可用 `make test app` 复用已下载的构建依赖。开发机如缺少麦克风授权仍可运行上述测试。权重下载自固定的 Hugging Face 提交，打包前逐项比对长度和摘要。Python 与 MLX 版本分别锁定在 `tools/python_runtime.py`、`requirements.lock` 和 `tools/mlx_wheels.json`。

## 设计与版本

- [首版技术设计](docs/architecture.md)
- [参与开发](CONTRIBUTING.md)
- [版本计划与发布门槛](docs/plan.md)
- [视频处理和后台让出机制](docs/video-design.md)
- [v0.3.0 验收和限制](docs/v0.3.0.md)
- [v0.2.0 模型选择、内存策略与验收](docs/v0.2.0.md)
- [本机接口指南](docs/api.md)
- [v0.1.0 验收和限制](docs/v0.1.0.md)
- [项目许可证 Apache-2.0](LICENSE) 与 [引擎、模型和第三方声明](licenses/README.md)

本仓库不存储模型权重、可执行文件、私有对话或上游源码副本。
