# MicaRun

[**下载 MicaRun v0.11.0 完整版**](https://github.com/MaxForAI/MicaRun/releases/download/v0.11.0/MicaRun-0.11.0-full-arm64.dmg) · 约 518 MiB · [版本说明](https://github.com/MaxForAI/MicaRun/releases/tag/v0.11.0) · [SHA-256 校验文件](https://github.com/MaxForAI/MicaRun/releases/download/v0.11.0/MicaRun-0.11.0-full-arm64.dmg.sha256) · [本地 API](docs/api.md)

适用于 **Apple Silicon Mac**，需 macOS 14 或更高版本。安装包已使用 Developer ID 签名并通过 Apple 公证。

MicaRun 把对话、语音转写、语音合成、视频分析和视频生成放进一个 Mac 应用。装好就能离线对话、转写和朗读，无需另装 Python、oMLX 或其他推理服务。想使用更大的对话模型、用 Fish 或 VoxCPM2 朗读，或在本机生成视频，可以从模型库按需下载或导入。

## 安装与升级

- **首次安装**　打开 [MicaRun-0.11.0-full-arm64.dmg](https://github.com/MaxForAI/MicaRun/releases/download/v0.11.0/MicaRun-0.11.0-full-arm64.dmg)，将 MicaRun 拖进「应用程序」，从那里打开。完整版内置 Qwen3 0.6B 4 位和 Whisper Base。
- **从 v0.10.0 或更早版本升级**　手动安装这一次，今后即可在应用内升级。请先保存对话和临时音视频，退出旧版，再将新应用拖进「应用程序」并选择「替换」。已下载或导入的模型、本地量化副本、测速记录和设置都会保留。

<details>
<summary>校验下载的安装包</summary>

将 DMG 和上方的校验文件放在同一个文件夹，在该目录运行以下命令，结果应为 `OK`。

```sh
shasum -a 256 -c MicaRun-0.11.0-full-arm64.dmg.sha256
```

SHA-256 `1de9faeb5b9f1de69cf9690c2451464f39c7598b5041adb4f2ce36679fc331c4`

</details>

## v0.11.0 新增应用内更新

打开 **设置 → 软件更新**，可以查看当前版本和上次检查时间。完整版默认在运行时每天检查一次 GitHub 正式版。关闭自动检查后，仍可通过菜单「MicaRun → 检查更新…」手动查询。

发现新版时，设置旁会显示「有更新」。先查看版本说明和下载大小，再点「更新并重启」。应用会验证更新清单和安装包的签名，下载过程中可以取消。若有推理、录音、播放或模型下载正在进行，等任务结束并保存工作后再重启。

检查失败不影响离线使用。预装更多模型的离线构建请继续使用同类安装包。详见[软件更新说明](docs/updates.md)。

![MicaRun v0.11.0 的软件更新设置](docs/images/updates-11.png)

## 快速上手

五类任务共享内存。内存紧张时，后台任务可以让出资源，等有空闲再恢复。支持多档精度的模型可以单独指定精度，也可以交给 Auto 调度。桌面与本地 API 可以分别设置默认模型。

- **本地对话**　首轮对话直接使用内置模型。首次启动默认生成 40 个 token 测速，再结合可用内存和磁盘空间推荐模型。可以跳过测速，稍后到模型库重测。
- **语音转写**　导入音频或直接录音，复制转写文本或导出 SRT。音频文件上限为 250 MiB、30 分钟，录音上限为 10 分钟。
- **语音合成**　输入中英文，生成、试听或保存 WAV。默认使用 macOS 系统声音，也可以切换到 VoxCPM2 或 Fish Audio，切换时保留文稿。
- **视频分析**　分别选择 Apple Vision 文字识别版本和音轨转写模型。支持 MOV、MP4、M4V，上限为 4 GiB、30 分钟、120 个采样点。可以搜索画面文字、标签和语音字幕，导出报告、SRT 或发送至对话草稿。
- **视频生成**　下载或导入 [FastMetal 1.3B QAD 或 FastWan 2.1](docs/video-generation.md)，选择场景或输入描述，在本机生成 17–81 帧的无声 MP4。退出应用前请保存成片。
- **运行状态**　查看内存占用、压力、精度调整和任务恢复记录。文本模型默认空闲 120 秒卸载，流式语音最多保留 30 秒。因系统压力让出的任务可以恢复。手动「暂停并释放」会取消运行中和排队的任务，恢复后需重新提交。
- **[本地 API](docs/api.md)**　默认关闭。开启后可在「API 默认模型」中分别设置各项功能的默认值，也可以在请求中用 `model` 临时指定。

### 流式朗读

在「语音合成」选择已安装的 VoxCPM2 或 Fish Audio，输入文字，点击「合成语音」。默认边生成边播放，无需安装播放器。遇到断续时，可以选择「先缓冲再播放」，或选择「仅生成 WAV」等整段生成后再试听。停止播放会保留生成任务，取消生成会同时停止声音。合成页的「详情」显示启动、校验、加载和推理耗时。

「轻量推理」默认关闭。打开后，VoxCPM2 以 6 步代替 10 步，Fish 在内存中将主要计算层转为 4 位。只需已下载的原始文件，不另存权重。音色、断句和时长可能改变。详情见[实测与使用说明](docs/v0.10.0.md)。

下一句可以复用刚加载的模型。内存压力上升、其他模型需要资源或用户暂停时，空闲语音进程会提前退出。[本地 API](docs/api.md#流式语音) 也可逐块返回 PCM。系统声音继续在生成完成后试听。

![VoxCPM2 流式朗读](docs/images/live-10.png)

### 切换模型

每个页面只列出适用于当前任务的模型。已安装的可以直接切换。选中待下载模型后，需再确认下载或导入。已有同版对话、合成、转写或视频生成模型时，在安装确认框中点「本地导入」，选择包含清单所列文件的目录。应用会校验并复制，原文件会保留。模型库可以管理这些文件。切换不删除原模型，已提交的任务沿用提交时的选择。

| 功能 | 完整版初始可用 | 按需安装 |
|---|---|---|
| 本地对话 | 自动选择、Qwen3 0.6B 4 位 | 其他 Qwen 系列及 35B P14 本地导入 |
| 语音合成 | macOS 系统语音 | [VoxCPM2 4 位](https://huggingface.co/mlx-community/VoxCPM2-4bit) 约 2.30 GB、[Fish Audio S2 Pro 8 位](https://huggingface.co/mlx-community/fish-audio-s2-pro-8bit) 约 6.73 GB |
| 语音转写 | Whisper Base | Whisper Tiny、Small、Large v3 Turbo Q5 |
| 视频分析 | Apple Vision 文字识别 v3、v2，字幕默认 Whisper Base | 字幕可独立选择其他 Whisper 版本 |
| 视频生成 | 需先安装一种模型 | FastMetal 约 8.07 GB、FastWan 约 12.52 GB。安装第二个时可复用已校验的相同文件 |

新语音引擎内置于应用中。模型下载后即可在本地生成 WAV，无需云端账号或另装服务。VoxCPM2 可通过文字描述音色和语速，Fish 还支持 `[laughing]` 等标记。当前提供文字合成，不接受参考音频。Fish 权重受 [Fish Research License](https://huggingface.co/fishaudio/s2-pro/blob/main/LICENSE.md) 约束，商用需另获授权。

![为调用方选择模型](docs/images/api-09.png)

### 在模型库调节精度

1. 在「模型库」中找到模型。支持多档精度的模型可在「推理精度」中单独选择 Auto 或指定档位。还未安装的版本可以先选精度再点「下载」，也可在确认框中导入与目录匹配的 MLX 文件。
2. 以 [Qwen3.5 9B 8 位](https://huggingface.co/mlx-community/Qwen3.5-9B-8bit) 为例。只需下载一次。选择 6 位、4 位或实验性 3 位即可生成本地文本副本。应用会先显示新增磁盘空间和调度器的内存预算。已生成的精度可直接切换，原文件保持不变。不能从低位权重找回已经损失的细节。
3. 选 Auto 时可以给它预备一个低位副本。安装后也可以单独生成，勾选「生成后交给 Auto 按需使用」。Auto 优先使用可用的本机版本，内存紧张时可以调整部分层，或在同一轮回答中切换到已准备好的副本。换副本要重新加载模型并恢复上下文，会短暂停顿。普通 Auto 不会自行下载或创建副本。
4. 8 位文本版本还可选择「Auto · 按需量化」。确认后，当原版内存预算不够或压力持续时，应用会安排一次本地 4 位转换。系统内存恢复正常后才执行。两个请求可以共用一次转换。取消或完成后恢复普通 Auto。选择原始精度或普通 Auto 即可撤回尚未使用的许可。
5. 点击「用于对话」开始使用。每个请求开始时读取一次选择，已开始的请求继续沿用旧设置。已加载标记和「运行状态」显示实际精度。固定精度不会被 Auto 改写，遇到内存不足会排队、提示或让出进程。关闭应用后偏好与副本仍然保留。
6. 点模型行右侧的信息按钮查看源文件或移除单个副本。移除当前选中的副本后，该模型恢复 Auto。内置模型由应用管理。下载模型若有副本，需要先移除副本再移除源文件。

![下载时为 Auto 预备本地副本](docs/images/auto-9b-08.png)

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

运行状态可以查看进程内存、预算、卸载倒计时和最近的让出记录。自动恢复仅限本次会话，神经语音保留已合成的整段，系统语音和转写从头重试，视频生成回到最近完成的阶段或去噪步。详见[本地量化实测](docs/v0.8.0.md)和[逐层精度对照](docs/precision-results.md)。

![运行状态与进程内存](docs/images/resources-08.png)

### 数据与隐私

MicaRun 默认不监听网络，无遥测。自动检查只向 GitHub 查询公开版本信息，下载更新包和模型都需要用户确认。对话只在本次会话中保留。正常退出时清理临时音视频和任务进度。设置、测量结果和可选模型位于 `~/Library/Application Support/MicaRun/`。

## 本地构建

以下命令生成使用本机临时签名的开发版。日常使用可直接下载上方的公证版安装包。

仅开发者需要 Apple 命令行工具（Swift、clang、系统 SDK）、Git、Python 3.11+ 和 uv。没有 CMake 时构建脚本会在项目内通过 uv 获取。初次构建需要联网。请在 Apple Silicon Mac 的项目根目录执行。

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

## 设计与版本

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
