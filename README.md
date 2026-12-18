# MicaRun

一个 Apple Silicon Mac 应用，离线对话、录音转文字、合成语音，共用一个知道何时加载和退出模型的调度器。

![MicaRun 本地对话界面](docs/images/home.png)

## 安装与试用

1. 打开本地构建的 `dist/MicaRun-0.2.0-arm64.dmg`，将 MicaRun 拖进「应用程序」，然后打开。也可以直接运行 `dist/MicaRun.app`。目标系统为 macOS 14+，仅支持 Apple Silicon。本机构建使用临时签名，尚未通过 Apple 公证。
2. 在「本地对话」中提问。内置 Qwen3 0.6B 4-bit 适合短问答。首次提问时才加载，后续按空闲设置复用。它可能答错，也可能偏离格式要求。
3. 在「语音合成」中输入中英文，生成 WAV，试听或保存。在「语音转写」中导入文件或主动录音。内置 Whisper Base 多语种模型在 CPU 运行，导入上限为 250 MiB、30 分钟，录音上限 10 分钟。合成使用 macOS 本地声音，缺少对应声音时需在系统设置中选择或安装。
4. 「运行状态」可以查看任务、进程和内存，取消单个任务。「暂停并释放」会取消排队和在途任务，等待本应用的推理进程退出。恢复后在收到下个请求时重新加载，已取消的任务需要重新提交。

5. 「模型库」提供可选的 Qwen3 0.6B 8-bit 和 Qwen3 4B Instruct 4-bit，下载前会显示来源和大小。自动模式按内存余量、偏好和热模型状态选择。也可以在输入框内锁定模型。需要其他客户端接入时可手动开启[本地 API](docs/api.md)。

内置功能不要求安装 Python、包管理器、oMLX、LocalAI 或服务器，不要求账号或外部密钥。默认不监听网络，无遥测或自动模型下载。对话仅在当前窗口保留，正常退出时移除临时音频，用户自行导出的文件保留。设置和可选模型位于 `~/Library/Application Support/MicaRun/`。

## 本地构建

仅开发者需要 Apple 命令行工具（Swift、clang、系统 SDK）、Git、Python 3.11+ 和 uv。没有 CMake 时构建脚本会在项目内通过 uv 获取。初次构建需要联网。请在 Apple Silicon Mac 的项目根目录执行。

```sh
make build       # 获取精确版本的权重、库与工具，编译，测试并组装 .app
make smoke       # 真实 MLX、Whisper、系统语音、并发、暂停与回收
make api-test    # 在随机回环端口检查鉴权、流式响应、音频和断连
make recovery    # 在临时副本模拟损坏模型、异常退出和加载时取消
make ui-test     # 测试专用窗口，不录音、不外放
make dmg         # 创建只读镜像和对应的 SHA-256 文件
make check-image # 只读挂载，复验签名、依赖、模型、推理和退出
```

修改桌面或调度代码后可用 `make test app` 复用已下载的构建依赖。开发机如缺少麦克风授权仍可运行上述测试。权重下载自固定的 Hugging Face 提交，打包前逐项比对长度和摘要。Python 与 MLX 版本分别锁定在 `tools/python_runtime.py`、`requirements.lock` 和 `tools/mlx_wheels.json`。

## 设计与版本

- [首版技术设计](docs/architecture.md)
- [版本计划与发布门槛](docs/plan.md)
- [v0.2.0 模型选择、内存策略与验收](docs/v0.2.0.md)
- [本机接口指南](docs/api.md)
- [v0.1.0 验收和限制](docs/v0.1.0.md)
- [项目许可证 Apache-2.0](LICENSE) 与 [引擎、模型和第三方声明](licenses/README.md)

本仓库不存储模型权重、可执行文件、私有对话或上游源码副本。
