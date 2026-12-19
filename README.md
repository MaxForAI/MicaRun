# MicaRun

MicaRun 是一款面向 Apple Silicon Mac 的本地 AI 应用。安装一个软件即可对话、转写、合成语音、分析视频，也可按需下载本地视频生成模型。五类任务共用内存预算，内存紧张时后台任务可主动退出并恢复。部分文本模型可在同一进程里降低和恢复指定层的权重精度。视频生成可在最后一步降低部分前馈层的精度。

![首次使用的实测推荐](docs/images/first-use-07.png)

## 安装与试用

1. 打开 `dist/MicaRun-0.7.0-full-arm64.dmg`，将 MicaRun 拖进「应用程序」。也可直接打开 `dist/full/MicaRun.app`。需要 macOS 14+ 和 Apple Silicon。当前为本机临时签名构建，尚未通过 Apple 公证。更新前请自行保存旧窗口里的内容。
2. 完整版内置 Qwen3 0.6B 4 位和 Whisper Base。首次启动默认实测 40 个 token，自动模式首轮直接用内置模型对话。可以跳过测速，稍后到模型库重测。推荐会结合实际吞吐、内存余量、当前压力和磁盘空间。模型库的下载都需要确认。
3. 在「语音合成」中输入中英文，生成、试听或保存 WAV。语音使用系统已安装的嗓音。在「语音转写」中导入音频或主动录音，复制文本或导出 SRT。音频导入上限为 250 MiB、30 分钟，录音上限 10 分钟。
4. 「视频分析」支持 MOV、MP4、M4V，限制为 4 GiB、30 分钟、120 个采样点。可搜索画面文字、标签和语音字幕，导出报告、SRT 或发送至对话草稿。
5. 「视频生成」提供 [FastMetal 1.3B QAD](docs/video-generation.md)，下载约 8.07 GB 后可离线生成 17–81 帧的无声 MP4。请选择场景或输入描述，设置画面规格和种子。退出应用前请保存成片。本机另有已预装视频权重、三个对话版本和 Whisper 的 `dist/offline/MicaRun.app`，可直接离线使用。
6. 在「运行状态」查看模型、压力、内存、降档和恢复事件。空闲默认 120 秒卸载，设置中可调整。系统压力导致的自动让出可以恢复。手动「暂停并释放」会取消所有在途和排队任务，并核验进程退出。恢复接单后，已取消的任务需重新提交。
7. 需要客户端接入时可手动开启[本地 API](docs/api.md)，仅提供对话、语音转写和语音合成。视频工作流在桌面端操作。

![本地生成和导出短片](docs/images/generated-07.png)

### 怎么调节精度

- 「设置 → 对话动态精度」默认选择「保守调节」。自动选择的 Qwen3 4B 可把 6 层前馈投影从 4 位调到 3 位，优先释放内存时可调整 18 层。0.6B 4 位默认保持原样。手动指定普通文本模型后默认锁定，桌面端可以另行允许调节。
- 已有指定版本 35B P14 分片和分词器的用户，可从「模型库 → 本地导入」校验并导入，随后手动选择模型。导入后使用全局对话精度设置。无需重复下载 35B。只兼容[清单](runtime/micarun/p14_manifest.json)对应的本地文件。
- 视频生成有独立选项。仅在内存余量偏低时，允许最后一步的 16 层前馈从 8 位调到 6 位。精度变化可能改变文本和画面。参见[逐层测量和选择依据](docs/precision-results.md)。
- 运行状态可以查看工作进程的物理占用、预算、卸载倒计时和最近的让出记录。自动恢复限于本次会话，语音从头重试，视频生成回到最近已完成的阶段或去噪步。

![运行状态与进程内存](docs/images/resources.png)

内置功能无需另装 Python、包管理器、oMLX、LocalAI 或服务器。默认不监听网络，无遥测或自动下载。对话只在本次会话中保留。正常退出时清理临时音视频和任务进度。设置、测量结果和可选模型位于 `~/Library/Application Support/MicaRun/`。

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

# 完整版
make full             # 一个小型对话模型和 Whisper，输出 dist/full/MicaRun.app
make ui-test FULL=1   # 独立目录验证首次使用和桌面操作
make launch-test FULL=1 # 正式构建启动后正常退出
make offline-test     # 子进程树禁止对外建立 IP 连接，检查四类请求和 30 秒释放
make full-dmg check-full-image

# 独立可选测试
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

## 设计与版本

- [首版技术设计](docs/architecture.md)
- [参与开发](CONTRIBUTING.md)
- [版本计划与发布门槛](docs/plan.md)
- [运行中换层、35B 和统一调度设计](docs/elastic-design.md)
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
