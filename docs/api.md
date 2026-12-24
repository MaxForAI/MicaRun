# 本机接口使用指南

**MicaRun v0.19.0 本地预览**　首次使用只有一个随包提供的模型 `gemma3-270m-dwq`。所有开发包均可离线对话，语音包和完整包还支持系统朗读。完整包和桌面版可直接使用 Apple Vision 分析画面。语音转写、音轨字幕、第三方语音和视频生成需先在模型库安装对应权重。可通过 `/v1/models` 和 OpenAPI 文档中的 `x-micarun-ready` 检查可用性。请求不会触发模型下载。结构化输出、Responses、向量和可恢复作业从 v0.14.0 开始支持。使用 v0.13.0 时请参考[对应版本的接口文档](https://github.com/MicaHub/MicaRun/blob/v0.13.0/docs/api.md)。

在「本地 API」选择端口并开启，复制地址和密钥。默认地址为 `http://127.0.0.1:11439/v1`。若端口已占用，请更换或留空自动分配。每次开启生成新密钥，关闭或退出后失效，重开应用默认关闭。更换密钥后，普通 HTTP 请求下次需使用新密钥。由接口签发的邀请和已建立的原生客户端连接会立即失效。原生宿主持有密钥，页面只接收末四位提示，复制密钥会将它写入系统剪贴板。

接口只面向同一台 Mac 上的非浏览器客户端。它提供部分 OpenAI 风格接口，使用模型和语音的本机能力。MicaRun 不执行客户端声明的函数，也不接受任意文件路径、远程 URL 或插件。请勿通过代理把端口转发到公网。普通请求与桌面任务共用调度和内存预算。关闭接口或退出应用会结束普通请求。显式提交的作业有独立的[恢复与清理机制](#需要跨重启保留时)。

## v0.19 对话引擎和窗口

`GET /v1/models` 中的文本项包含引擎标识。已导入的 GGUF 使用 `gguf-` 开头的 ID，苹果系统模型就绪时可选 `apple-foundation`。运行时自动按格式使用 MLX、llama.cpp 或系统模型。请通过桌面应用、SDK 启动方或本地命令行导入文件。HTTP 不接收模型路径。

```sh
# BASE 指向 /v1，KEY 为本次本机服务的访问密钥
curl -sS "$BASE/runtime/estimate" -H "Authorization: Bearer $KEY" \
  -H 'Content-Type: application/json' \
  -d '{"kind":"chat","model":"qwen3-14b-4bit","contextWindow":8192,"kvBits":8}'

curl -sS "$BASE/chat/completions" -H "Authorization: Bearer $KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"auto","messages":[{"role":"user","content":"用一句话解释潮汐。"}],"max_tokens":64,"kv_bits":0,"context_window":0,"overflow":"reject"}'
```

资源预估沿用任务字段 `contextWindow`、`kvBits`。未安装的目录模型仍会返回 `missingModel`，可按 `downloadBytes`、`roomBytes`、`bytes`、`maxContext` 和 `fit` 决定是否安装。`fits` 表示当前预算允许，`tight` 表示余量较少，`wait` 表示应等待或调整预算，`unsupported` 表示所选配置不受支持。快照不下载、不锁定资源。

对话和可恢复对话作业的 `request` 用 `context_window`、`kv_bits`。0 表示自动。窗口含输入和回答，手动范围为 256 至 32768。KV 可手动指定 8 或 16 位，独立于权重。8 位要求支持的布局。系统模型只接受自动 KV 且仅用于实时对话。MLX 和 GGUF 可从持久作业断点继续。指定不支持的配置会报错。

从本地预览 1906 起，自动 KV 在受支持的普通文本对话中，可按内存预算或持续压力在同一窗口内从 16 位转为 8 位续写。已输出的 token 保持原样，后续文本可能变化。手动选定的 KV 位宽不会改变。工具、结构化输出、批处理和系统模型不走这条切换路径。切换成功后，本轮保持 8 位，下一轮重新评估。

1907 的自动窗口会在长输入或可能超限时预先计数，使用模型自身的分词器与对话模板。实际计数会出现在 `micarun.diagnostics.countedInput`，`countMs` 记录计数耗时，`countWarm` 表示是否复用了空闲的 MLX 或 GGUF 工作进程。独立计数失败时保留保守预估，后端仍会核对上下文上限。手动窗口不另启预分词。用户在模型库中完成同题对比后，出现该语言的 KV8 退步时，Auto 会保留 KV16，并可在诊断中看到 `qualityGuard`。指定的 KV 位宽不受这项策略影响。

非流式的 `X-MicaRun-KV-Bits` 为最终位宽。SSE 响应开始时只能发送初始位宽，请启用 `stream_options.include_usage`，在末尾用量块读取 `micarun.kvBits`。切换后，`micarun.diagnostics` 会记录初始位宽 `kvBeforeBits`、切换点 `kvChangeToken`、原因 `kvChangeReason`（预算不足 `budget`、持续压力 `pressure` 或恢复时内存不足 `resume`），以及同窗口下调度预留减少的字节数 `kvReservationDelta`。该值与进程实测占用不同。收到下一段可见文字时，`kvResumeMs` 记录从决定切换到此时的毫秒数。MLX 逐层调整另有 `mlpBaseBits`、`mlpLowBits`、`mlpAdjustedLayers`、`mlpTotalLayers` 和 `mlpRestored`。

普通对话可选 `overflow: "compact"`。只有超限时才摘录较早的完整轮次，尽量保留最近的对话，开头的系统指令和最后一个问题原样保留。此操作可能丢失信息。无法缩短时仍会拒绝。结构化或带工具的请求请由调用方整理。压缩情况见 `micarun.compactedTurns`、`originalPromptTokens` 和 `usage.prompt_tokens`。

非流式响应和对话作业结果的 `micarun` 字段提供 `engine`、`context`、`kvBits` 和 `diagnostics`。SSE 需要 `"stream_options":{"include_usage":true}`，请读取结束前的用量块。响应头提供 `X-MicaRun-Engine`、`X-MicaRun-Context` 和 `X-MicaRun-KV-Bits`。系统模型的 0 表示精度由系统管理。首字和首段音频延迟包括排队。进程采样峰值不含系统服务内存。释放耗时可查 `GET /v1/runtime` 的 `lastReleaseMs`。

## 共享本机运行时

在「本地 API」开启本机接口，或通过 [MicaRunKit 启动服务](runtime-kit.md#让命令行swift-和-http-使用同一个调度器)。通过相同的 Bearer 密钥请求 `GET /v1/runtime` 可以查询组件、预算、已载入模型、精度和工作进程总数。`components` 列出可用组件，`availableModels` 列出已就绪的模型，`jobKeyRequired` 说明作业是否要求额外凭据。具体路径以当前服务的 `GET /v1/openapi.json` 为准。

`POST /v1/runtime/estimate` 可在提交前查看资源快照。提交 `{"kind":"video","audio":true,"persistent":true,"inputBytes":12582912}` 检查带字幕的短视频。支持 `chat`、`tts`、`asr`、`video`、`generate`。可选 `model`，聊天可指定 `precision` 为 `source` 或 `desktop`，视频可用 `audioModel` 指定字幕模型，生成可提供 `profile`。预估不读取文件，不分词，也不加载权重。

1907 增加两种资源状态。收到 `clientQueue` 时请稍后再提交。收到 `clientMemory` 时先看 `action`，`wait` 表示同一应用尚有占用，`reject` 表示单个任务超过额度。可以缩短窗口、换用较小模型或请宿主调整预算。即时请求排队名额已满时会返回 HTTP 429。预估只反映当时可用的资源。

`GET /v1/runtime` 的 `usage` 返回本次分组的 `active`、`queued`、`maxQueued`、`reserved`、`memoryLimitBytes`、`measuredBytes` 和 `longestWaitMs`。内存用字节，等待时间用毫秒。传入同一个 `X-MicaRun-Job-Key` 可将该应用的即时请求、持久作业和预估归为一组。不带此头的实时请求共用一个组。密钥由客户端提供，分组只适用于可信本机应用。长期汇总仅保留在原生连接会话中。详情见 [Swift 接入](runtime-kit.md#多应用共享与配额)。

HTTP 视频分析默认启用字幕，与上传接口一致。仅检查画面时请传 `"audio":false`。命令行默认关闭字幕，加 `--audio` 开启。语音预估可传 `voice`，只会解析当前 HTTP 接口获准的音色。`voiceUnavailable` 表示未授权或尚未就绪。

**v0.19 分支实验。** `GET /v1/runtime` 新增 `jobLimit` 和 `jobsPerKey`。后者默认为空，表示只限制总数。启用单密钥上限后，以 `X-MicaRun-Job-Key` 携带本应用的原作业密钥预估持久任务。`keyJobLimitChecked` 为真才说明已检查本密钥，`code` 为 `keyJobLimit` 表示本密钥已满。没有携带密钥的预估只检查总数。新增时达到任一上限都返回 429，继续已保存的任务不会消耗新名额。不同密钥可以来自同一应用，密钥数量不等于受信应用数量。

`inputBytes` 按完整请求体计算。`inputLimitBytes` 为媒体上传 25 MiB 或 JSON 512 KiB。超过上限时 `code` 为 `inputTooLarge`。`queueFull` 表示队列已满，可稍后重试。持久请求的 `jobLimitChecked` 为真表示已检查作业数量，`jobLimit` 表示这个 HTTP 服务的 32 个作业名额已用完。即使本应用的列表为空，其他应用仍可能占用名额。可以继续实时推理，也可以等持有原作业密钥的应用清理不再需要的记录后再提交。

后台作业排队达到 19 个时，将给实时请求留出一个位置。正在执行的任务不计入等待队列。已经接收的任务可以在让行或切换字幕阶段后重新排队。提交新作业收到 HTTP 429 时，请根据预估区分作业数量上限与队列繁忙。恢复作业无需新增保存名额，队列繁忙时稍后重试即可，原有进度会保留。

先看 `supported` 和 `modelReady`。调度器返回 `action`、`code` 与可读的 `reason`。`memoryPressure` 表示等待内存压力下降，`budget` 表示预算限制，`insufficientSpace` 表示保存进度的磁盘空间不足。`diskRequiredBytes` 是持久输入大小和 256 MiB 保留空间之和，未含未来生成结果。`bytes` 为调度内存估计，`peakStageBytes` 为分阶段生成的最大预留。未确定或无需报告精度时 `bits` 为 0。

受信的原生客户端可向 `POST /v1/runtime/invitations` 提交 `{"name":"editor","scopes":["chat"],"ttl":60}`，返回单次使用的本机连接凭据。权限仅限支持的 `chat`、`asr`、`tts`，有效期最长 300 秒。请勿记录密钥和邀请。更换 API 密钥、关闭接口或退出启动方时，由接口签发的邀请及相关连接同时失效。普通请求不能通过此入口管理模型、读取 SSD 缓存、抢占其他客户端的身份或取消他人的任务。

完成时已有计时数据的非流式推理响应会附带 `X-MicaRun-Timing`，值为 JSON 对象。计时字段单位为毫秒，不含请求原文。流式响应在生成开始时发送响应头，无法携带整轮耗时。

## 为每项功能选模型

在「本地 API → API 默认模型」里为每个接口选择默认模型。视频分析可以单独选择画面识别和字幕转写。桌面页和本地 API 各自记住设置。应用重启会保留这些选择，接口和密钥需要重新开启。更换模型后，「调用示例」会显示对应的模型 ID 和命令。

在下拉菜单中选择尚未安装的模型，确认窗口里可以下载，或点「本地导入」选择已有的完整模型目录。导入只读取版本清单内的文件。校验通过才会变更本项默认值。取消、校验失败和下载期间主动改选其他模型，都会保留你最后选好的默认值。这个操作只在桌面上提供，接口仍默认关闭。

构建 1302 在[模型库](v0.13-models.md)增加 0.5B–72B 的可选文本模型。点击名称查看 API 模型 ID。例如安装 Qwen2.5 0.5B 4 位后，可在 `POST /v1/chat/completions` 中传 `"model": "qwen25-0-5b-4bit"`，或在「本地 API」页面将其设为默认值。未安装的目录条目不会出现在 `/v1/models` 和 `/v1/openapi.json` 的可用列表中。显式指定未安装的 ID 返回 404。请求不会自动下载权重。

在「模型库 → 导入 MLX 或 GGUF…」添加的文件若完整匹配本版新增的已固定版本，沿用目录 ID。其他兼容的 MLX 本机模型使用以 `mlx-` 开头的稳定 ID，目录名仅供显示。请从本机模型列表读取实际 ID。新增模型默认手动选择。可在「模型库」检查语言表现并加入自动候选，已检查的语言需达到 2/5。明确指定模型时优先使用该模型。模型本身的精度 Auto 仍可独立使用，具体取决于权重结构和校准结果。

- 客户端明确传入 `model` 时，仅本次请求使用该模型。省略此字段时使用收到请求时的 API 默认值。视频字幕同理，用 `audio_model` 覆盖。只有对话支持 `model="auto"`。语音的 `voice="auto"` 用于音色选择。
- 访问 `GET /v1/models` 可读到当前已安装 ID、`kind` 和各项 `defaults`。默认值可指向已移除或尚未下载的版本。用 `data` 检查它是否可用。指定了缺失模型时会报告 404，不会偷偷换成别的模型。
- 访问 `GET /v1/openapi.json` 可读取此实例的 OpenAPI 3.1 文档。各接口的 `model` 枚举按当前已安装模型生成。尚无该类模型时，该操作的 `x-micarun-ready` 为 `false`。下载、移除或更改默认值后可重新读取。
- 成功的推理响应在 `X-MicaRun-Model` 中标明模型 ID。流式对话在发送首个事件时确定响应头。视频分析在成功转写音轨后还会返回 `audio_model` 和 `segments`。
- `Server-Timing: queue;dur=12` 表示本次请求首次排队 12 毫秒。视频分析会合计画面和字幕两个任务的首次排队时间。中途让出、恢复和模型加载不计入该数字。首次排队超过 60 秒会返回 503。语音合成同一时刻只运行一个请求，即使切换了默认模型也要等前面的请求结束。批量合成长文时可按顺序提交，或等通道空闲后重试明确收到排队超时的请求。

对话接口默认读取源模型。在「本地 API」打开「跟随桌面精度」后，新请求使用桌面已安装、可用的精度版本。单次请求可传 `"precision":"desktop"` 跟随桌面，也可传 `"precision":"source"` 用源模型，两者都优先于开关。成功后通过 `X-MicaRun-Initial-Bits` 读取初始位宽，混合精度可能没有这个值。它不反映生成中途的精度变化。接口使用现有权重，无法通过请求触发新副本的量化。

接口不会下载模型或启动持久化量化，低位副本沿用源模型 ID。Fish 的 `lightweight` 选项仅对当前语音进程中的权重生效。

## 快速验证

在程序中开启接口，将密钥保存在客户端的密钥设置中。以下命令假设已设置 `MICARUN_API_KEY` 环境变量，并使用默认端口。请勿把密钥放进仓库、截图或共享终端日志。

```sh
base="http://127.0.0.1:11439/v1"
curl -fsS "$base/models" -H "Authorization: Bearer $MICARUN_API_KEY"
curl -fsS "$base/openapi.json" -H "Authorization: Bearer $MICARUN_API_KEY" -o micarun-openapi.json
curl -N "$base/chat/completions" \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"你好！请用中文打个招呼。"}],"max_tokens":128,"stream":true}'
```

第一个请求将一句中文合成为 WAV。使用系统语音时，`voice="auto"` 会根据文本中的假名、韩文、汉字等选择可用的日语、韩语、中文或英语声音。全汉字日文和多语言混排文本建议手动指定。第二个请求使用 Whisper Base 转写这份文件，请先在模型库下载或导入该模型。

```sh
voice_dir=$(mktemp -d)
curl -fsS "$base/audio/speech" \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"macos-speech","voice":"auto","input":"今天天气很好，我们一起去公园散步。","response_format":"wav"}' \
  --output "$voice_dir/example.wav"
curl -fsS "$base/audio/transcriptions" \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -F model=whisper-base -F language=zh -F "file=@$voice_dir/example.wav"
```

### 切换语音合成模型

先在 MicaRun 中下载或导入所选模型。下面的命令会在同一台 Mac 上生成两份音频。合成较长文稿时，客户端应留足等待时间。接口会在每完成一个新片段时重新计算超时，重试未完成片段不会重置计时。`instructions` 可描述音色、情感和说话方式，最多 200 字。两款神经语音都使用 `voice="auto"`，也可以省略 `voice`。

```sh
curl -fsS "$base/audio/speech" \
  -H "Authorization: Bearer $MICARUN_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"voxcpm2-4bit","input":"春天到了，湖边的花开了。","instructions":"语速稍慢，轻声说普通话"}' \
  -o "$voice_dir/vox.wav"
curl -fsS "$base/audio/speech" \
  -H "Authorization: Bearer $MICARUN_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"fish-s2-pro-8bit","input":"今天我们一起去公园吧。","instructions":"自然、轻松的语气"}' \
  -o "$voice_dir/fish.wav"
```

| 合成模型 ID | 可用参数 |
|---|---|
| `macos-speech` | `voice` 可用 `auto` 或已安装的兼容声音 Tingting、Samantha、Meijia、Daniel、Karen。支持 `speed`，不接受声音描述。其他系统声音需先保存为「我的音色」并授权，以 `preset_` ID 调用 |
| `kokoro-82m` | `auto`、`zf_xiaobei`、`zf_xiaoni`、`zf_xiaoxiao`、`zf_xiaoyi`、`zm_yunjian`、`zm_yunxi`、`zm_yunxia`、`zm_yunyang`、`af_heart` 或 `am_michael`。可设 `speed` |
| `qwen3-tts-06-4bit` | `auto`、`vivian`、`serena`、`uncle_fu`、`dylan`、`eric`、`ryan`、`aiden`、`ono_anna` 或 `sohee`。此 0.6B 版语速固定为 1，不能传入风格描述 |
| `voxcpm2-4bit` | 通过 `instructions` 指定语速，`speed` 只能为 1 |
| `fish-s2-pro-8bit` | `instructions` 会作为[行内语气标记](https://huggingface.co/fishaudio/s2-pro#fine-grained-inline-control)放在每个片段开头。正文还可直接写 `[laughing]` 等标记。可使用 `speed`，改变播放速度会改变音高。请先阅读 [Fish Research License](https://huggingface.co/fishaudio/s2-pro/blob/main/LICENSE.md) |

VoxCPM2 和 Fish 还支持布尔参数 `lightweight`，默认 `false`，对完整 WAV 和流式 PCM 都有效。开启后，VoxCPM2 使用 6 个扩散步，Fish 在内存中临时将两组自回归网络的线性层转换到 4 位。已下载的文件保持不变。该选项可减少计算量，也可能改变音色、断句和时长。Fish 在两种模式间切换要重新加载，macOS 系统声音不支持开启此参数。桌面端和 API 示例中的勾选项各自独立，客户端应在每个请求里明确指定所需模式。

### 调用「我的音色」

在「语音合成」选择模型和音色，点击「保存」。预设默认只在桌面使用。在「管理」里逐条勾选「允许本地 API 调用」，便可复制 ID。应用退出后授权仍保留，接口需要重新开启，密钥会更换。已安装的其他系统声音也可以这样授权。

```sh
curl -fsS "$base/audio/voices" -H "Authorization: Bearer $MICARUN_API_KEY"
curl -fsS "$base/audio/voices?model=macos-speech" -H "Authorization: Bearer $MICARUN_API_KEY"
```

返回 `{"object":"list","data":[{"id":"preset_0123456789abcdef","name":"我的旁白","model":"macos-speech","available":true}]}`。这里只列出授权的预设。将示例 ID 换成上一步的可用 ID 即可合成。

```sh
curl -fsS "$base/audio/speech" \
  -H "Authorization: Bearer $MICARUN_API_KEY" -H 'Content-Type: application/json' \
  -d '{"voice":"preset_0123456789abcdef","input":"欢迎收听今天的节目。"}' \
  -o "$voice_dir/preset.wav"
```

选用预设后沿用绑定的模型、声音、语速和风格。改名后 ID 不变。若同时传入 `model`，两者必须一致。不能再传 `speed`、`instructions` 或 `lightweight`，冲突返回 400。资源缺失时 `available` 为 `false`，调用返回 409。私有、未知、删除或已撤销的 ID 都返回 404。撤销仅影响新请求。API 没有新增、编辑、授权或导出音色资料的接口。

### 流式语音

`POST /v1/audio/speech` 默认返回完整的 `audio/wav` 文件。设 `response_format` 为 `pcm` 或传入布尔值 `stream: true`，收到首批采样即可开始播放。若两个字段都传入，只允许 `pcm` 配 `true`、`wav` 配 `false`。在应用的「本地 API → 调用示例 → 语音合成」选择「流式 PCM」可复制命令。

```sh
curl -fsS --no-buffer "$base/audio/speech" \
  -H "Authorization: Bearer $MICARUN_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"voxcpm2-4bit","input":"窗外的雨停了，我们沿着小路慢慢走吧。","response_format":"pcm","lightweight":true}' \
  -D - -o "$voice_dir/speech.pcm"
```

客户端先检查 HTTP 状态和 `Content-Type: audio/pcm`，再按 `X-MicaRun-Sample-Rate` 指定的采样率读取单声道、有符号 16 位小端 PCM。响应没有 WAV 文件头。网络块边界可能落在两个字节之间，读到奇数字节时保留末字节并与下一块拼接。按到达顺序播放，遇到生成速度低于实时速度的模型，可多缓冲几块。无需在数据间插入静音。

| 模型 | 采样率 | 数据何时开始返回 |
|---|---:|---|
| VoxCPM2 | 48,000 Hz | 第一批语音特征解码后 |
| Fish Audio S2 Pro | 44,100 Hz | 第一批声码器帧解码后 |
| Qwen3-TTS | 24,000 Hz | 生成第一批音频后 |
| Kokoro | 24,000 Hz | 第一个语音片段推理完成后 |
| macOS 系统声音 | 24,000 Hz | 系统完成整段合成及格式转换后 |

`X-MicaRun-Model` 给出实际模型，`Server-Timing` 记录排队时间。首块之前失败会返回 JSON 错误。一旦开始发音频，中途失败会关闭连接，HTTP/1.1 分块响应缺少正常结束块。客户端应把这种情况标记为未完成。不要把二进制内容解析成对话的 SSE。断开连接会取消在途合成，持续不读取也会触发超时或缓冲上限。

流式神经语音可与下一次请求复用同一模型进程，空闲最长 30 秒。开启「每次用完」或发生内存压力时会释放。若要收到完整文件，继续使用 `wav`。需要边听边存时，桌面端会保留同一批采样组成的 WAV。HTTP 的 PCM 调用可由客户端将收到的采样写入文件。

使用 OpenAI Python SDK 时，调用 `audio.speech.with_streaming_response.create(..., response_format="pcm")`，在响应上下文内用 `iter_bytes()` 依次取出数据。用 `extra_body={"lightweight": True}` 可以开启轻量推理。请将 `base_url` 指向应用提供的本机地址，并使用当前会话的本地密钥。[客户端验收脚本](../tools/sdk_smoke.py)包含从建立连接、读取采样率到比对同一段 WAV 的完整示例。

### 视频分析和生成

两个视频接口是 MicaRun 扩展，均同步返回结果。示例会用两种视频模型中的 FastMetal 生成一段无声短片，再切到第二版文字识别。先安装 FastMetal 即可运行这两个示例。使用已有视频时可直接调用画面分析。另行安装 Whisper Base 后，可将 `audio=false` 换成 `audio=true` 和 `audio_model=whisper-base` 两个表单字段。

```sh
curl -fsS "$base/videos/generations" \
  -H "Authorization: Bearer $MICARUN_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"fastmetal-1-3b-qad","prompt":"A paper boat on a quiet lake at sunset.","profile":"quick","seed":42}' \
  -o "$voice_dir/clip.mp4"
curl -fsS "$base/videos/analysis" \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -F model=apple-vision-v2 -F step=1 -F audio=false -F "file=@$voice_dir/clip.mp4"
```

## 结构化输出与函数调用

以下示例使用 Python 客户端和本机地址。先把 `MICARUN_MODEL` 设成已下载的模型 ID。下面的例子在 Qwen3 0.6B 和 4B 上实测过。内置小模型只适合试用，严格格式、参数内容和多轮理解都可能失败。

```python
import json
import os
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:11439/v1", api_key=os.environ["MICARUN_API_KEY"])
model = os.environ["MICARUN_MODEL"]
messages = [{"role": "user", "content": [
    {"type": "text", "text": "Get the current weather in "},
    {"type": "text", "text": "Paris. Use Paris as the city."},
]}]
schema = {"type": "object", "properties": {"city": {"type": "string"}},
          "required": ["city"], "additionalProperties": False}
result = client.chat.completions.create(
    model=model, messages=messages, temperature=0,
    response_format={"type": "json_schema",
                     "json_schema": {"name": "Place", "strict": True, "schema": schema}})
print(json.loads(result.choices[0].message.content))
```

`response_format` 接受 `text`、`json_object` 或以对象为根的 `json_schema`。支持常用标量、数组、枚举、常量、必填项、额外字段开关、长度和数值范围、`anyOf` 与无环本地 `$defs`。不支持网络引用、自定义正则和任意 JSON Schema 扩展。结构复杂时可退回生成后校验，未通过时会返回 422 或流中失败事件。验证只确认格式，应用还需检查事实与参数权限。

函数由客户端执行，每轮最多返回一次调用。下面用固定测试数据演示回传，不访问气象服务。`tool_choice` 可以是 `auto`、`none`、`required` 或指定函数名。一次请求请在工具调用和结构化输出中选择一种。

```python
tools = [{"type": "function", "function": {
    "name": "weather", "description": "Look up current weather for a city.",
    "strict": True, "parameters": schema}}]
stream = client.chat.completions.create(
    model=model, messages=messages, temperature=0, tools=tools,
    tool_choice="required", parallel_tool_calls=False, stream=True)
call_id = name = reason = None
pieces = []
for chunk in stream:
    if not chunk.choices:
        continue
    choice = chunk.choices[0]
    reason = choice.finish_reason or reason
    for part in choice.delta.tool_calls or []:
        call_id = part.id or call_id
        name = part.function.name or name
        pieces.append(part.function.arguments or "")
raw = "".join(pieces)
if reason != "tool_calls" or name != "weather" or not call_id or json.loads(raw) != {"city":"Paris"}:
    raise ValueError("Unexpected function or arguments")
messages.extend([
    {"role": "assistant", "content": None, "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": name, "arguments": raw}}]},
    {"role": "tool", "tool_call_id": call_id,
     "content": "Temperature: 23 degrees Celsius. Report 23."}])
answer = client.chat.completions.create(
    model=model, messages=messages, temperature=0, tools=tools, tool_choice="none")
print(answer.choices[0].message.content)
```

## Responses 与向量

`POST /v1/responses` 支持文本、`input_text` 数组、`instructions`、`text.format`、函数调用与 `function_call_output`。使用 `store=false`。需要后续轮次时将前面的输入、`response.output` 及匹配 `call_id` 的工具结果一起传回。接口不接受 `previous_response_id`、后台模式、内置工具或图像输入。流式返回具名事件，按 `sequence_number` 拼接文字或参数，只在 `response.completed` 后采用结果。处理 `response.incomplete`、`response.failed` 和断线。

`POST /v1/embeddings` 提取兼容 MLX 文本模型最后一层的平均隐藏状态，按 L2 范数归一化。这是一种通用特征，没有用专门的检索数据调优。建索引和查询应固定相同的模型、版本与分词器。使用原始精度，`auto` 固定选仍在候选中的内置模型。内置模型退出候选后需指定 ID。支持 1 至 16 段非空文本，每段最多 8192 个字符和 512 个 token，合计最多 48000 个字符和 4096 个 token。超限时拒绝请求。不支持 token ID 列表或自定义维度。返回 `float` 或小端 float32 的 `base64`。

```python
response = client.responses.create(model=model, input="Say hello.", store=False)
print(response.output_text)
vectors = client.embeddings.create(model=model, input=["会议纪要", "Meeting notes"])
print(vectors.model, len(vectors.data[0].embedding))
```

## 需要跨重启保留时

仅显式提交给 `/v1/jobs` 的作业会在本机保存请求、输入文件、进度和结果。普通聊天、Responses、向量和媒体调用不会进入这个列表。

**开发包的全部作业请求**都需要两个凭据。照常在 `Authorization` 发送当前服务的 Bearer 密钥，另用 `X-MicaRun-Job-Key` 发送该应用自己的 32 字节随机密钥，编码为 64 位小写十六进制字符串。密钥可用 `micactl job-key 私有文件` 创建。服务只保存它的摘要。应用重启后复用同一作业密钥和新的服务密钥。缺少作业密钥返回 403，其他应用的作业 ID 返回 404。不同密钥分开列出任务，存储与总数上限仍由宿主共享。不要把密钥发到其他主机或写进公开日志。

桌面 API 兼容旧版免作业密钥的用法，此时持有当前 Bearer 密钥的程序能操作默认作业区，桌面也能管理它们。带作业密钥的请求使用独立列表。下面以已将作业密钥保存到当前进程的 `MICARUN_JOB_KEY` 为例。

```sh
curl -fsS "$base/jobs" -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "X-MicaRun-Job-Key: $MICARUN_JOB_KEY" \
  -H "Content-Type: application/json" \
  -d '{"kind":"chat","request":{"model":"auto","messages":[{"role":"user","content":"写一份简短的周报模板。"}]}}'
```

成功返回 HTTP 202 和 `job_` 开头的 ID。`kind` 还可选 `tts` 和 `generate`，`request` 沿用相应普通接口的请求体，作业请关闭流式并使用完整 WAV。上传录音或视频时沿用原 multipart 表单，改用 `POST /v1/jobs/audio/transcriptions` 或 `POST /v1/jobs/videos/analysis`。

| 请求 | 作用 |
|---|---|
| `GET /v1/jobs` 或 `GET /v1/jobs/{id}` | 列表或状态，可见模型、阶段、进度和过期时间 |
| `POST /v1/jobs/{id}/pause` | 空请求体，申请暂停。等 `status` 为 `paused` 再恢复 |
| `POST /v1/jobs/{id}/resume` | 空请求体，继续已暂停的作业 |
| `POST /v1/jobs/{id}/cancel` | 空请求体，取消运行中或已暂停的作业 |
| `GET /v1/jobs/{id}/result` | 完成后取回 JSON、WAV 或 MP4，尚未完成返回 409 |
| `DELETE /v1/jobs/{id}` | 清除已暂停或已结束的作业，运行中需先取消 |

在「本地 API → 可恢复作业」可以直接继续、保存结果和清除作业，操作时可以关闭 API 服务。列表不显示提示词、输入路径和中间输出。

进度里的 `phase` 表示当前阶段，`cursor` 是该阶段已经完成的数量，`cursor_unit` 给出单位。已知总量时还会返回 `total`。对话以 token 计，不把生成上限当作总量。转写以毫秒计，语音合成按段，画面分析按帧，视频生成按可恢复步骤。画面和字幕都有的作业会从 `video` 切换到 `asr`，此时进度从帧数改为音频时间。实际可恢复位置以重启后读取的进度为准。

可选的 `wait_code` 提供等待原因。`pending` 等待首次调度，`memoryPressure` 等待系统压力下降，`stabilizing` 等待内存稳定，`foreground` 让行前台，`busy` 等待同类任务，`capacity` 等待预算空间，`releaseIdle` 正在回收闲置进程，`handoff` 正在交接，`nextStage` 等待下一阶段，`saving` 正在保存，`cancelling` 正在取消，`paused` 等待宿主接单，`resumeRequired` 需要客户端主动恢复。

如果调度器暂时无法继续已有进度的任务，可以返回 `paused` 和 `retry_available`。检查原模型、音色授权与可用内存后重试。没有可恢复进度的失败作业和未通过结构校验的输出不会当作成功结果。

断开客户端或关闭 API 不会取消已接收的持久作业。退出后重开，使用当前服务密钥和原作业凭据查状态并手动继续。按最近一次状态写入保留七天，启动和访问列表时清除过期的非运行作业。最多 32 项。完成后只留结果与元数据，取消或失败后清理输入与临时进度。系统语音和神经语音按已完成的文本段保留音频，未完成的段在恢复时重做。文本按已提交的 token 重建上下文，录音按片段，视频分析按画面，生成按可恢复的步骤继续。使用已授权音色的作业在恢复时重新检查授权。

`phase_model` 和 `bits` 分别显示当前阶段使用的模型和权重位宽。位宽为 0 或字段缺失表示尚未确定或不适用。视频作业切换到 `asr` 阶段后，`phase_model` 指向转写模型，原 `model` 仍指画面分析模型。取消请求确认后即使关闭客户端，任务也不会回到暂停列表。看到 `wait_code` 为 `cancelling` 时，请等待 `status` 变为 `cancelled` 后再删除。结果会在交付前校验，校验期间服务密钥变更时需用新密钥重新请求。

![本地 API 关闭后，仍可在作业列表查看、继续或清除已保存的作业](images/api-jobs-14.png)

## 请求范围

| 请求 | 契约 |
|---|---|
| GET /v1/models | 列出本机可用的 chat、tts、asr、video、generate 模型和默认值。视频字幕使用 asr 模型，默认值见 `defaults.videoAsr` |
| GET /v1/audio/voices | 读取授权音色列表，可用 `?model=模型ID` 筛选 |
| GET /v1/openapi.json | 读取当前可用模型、字段和接口说明 |
| POST /v1/responses | 无状态文本或函数结果，可选具名 SSE |
| POST /v1/embeddings | 单段文本或文本列表，输出归一化特征 |
| POST /v1/jobs | 显式提交可恢复作业，完整路径见上表 |
| POST /v1/chat/completions | JSON。messages 支持 system、developer、user、assistant、tool，支持文本数组、函数结果和结构化输出。模型可选 `auto`、`gemma3-270m-dwq` 或其他已安装的对话模型 ID。temperature 取 0 到 2，max_tokens 或 max_completion_tokens 取 1 到 2048，二者选一。stream 为布尔值。可用 stream_options.include_usage |
| POST /v1/audio/speech | JSON。input 最多 5000 字符，speed 取 0.55 到 1.63，默认 1。默认返回 WAV，流式 PCM 用 `response_format="pcm"` 或 `stream=true`。VoxCPM2 和 Fish 可加 `lightweight=true`。不同模型的限制见上表 |
| POST /v1/audio/transcriptions | multipart/form-data。model 可选 `whisper-tiny`、`whisper-base`、`whisper-small`、`whisper-large-v3-turbo-q5`。file 为 WAV、AIFF、MP3 或 M4A 文件。language 可选 auto、zh、en、ja、ko、fr、de、es。返回文本与实际模型 ID |
| POST /v1/videos/analysis | multipart/form-data。file 为 MOV、MP4 或 M4V，model 可选 `apple-vision` 或 `apple-vision-v2`。step 采样间隔可选 1、2、5、10、30 秒。audio 默认 true，audio_model 可选已安装的转写 ID。只做画面分析时请传 `audio=false`，否则未安装转写模型会返回 404。返回画面文字、标签和可用的字幕 |
| POST /v1/videos/generations | JSON。model 可选 `fastmetal-1-3b-qad` 或 `fastwan-2-1-1-3b`。prompt 为 1 至 1200 个字符。profile 可选 quick、standard、wide、native，默认 standard。seed 为 0 至 4294967295 的整数，默认 42。只有 FastMetal 可启用 adaptive。返回 MP4 文件 |

每次仅生成一份回答。普通聊天最多 80 条消息、48000 个输入字符，显式开启自动摘录时最多 256 条、96000 个输入字符，渲染后的提示与输出上限之和还须符合模型的上下文限制。内置的 Gemma 3 270M 为 4096 tokens，其他对话模型的实际窗口请查预估和响应。Chat Completions 的 SSE 输出使用 `data:` 事件并以 `[DONE]` 结束，若中途失败会先发送 error 对象。普通流式请求断开时会请求取消当前任务。内存压力正常、允许常驻且工作进程确认停止后，下一次对话可以复用已加载的权重。冷加载、内存紧张、停止超时或主动释放时会退出进程。

请求需要 Content-Length，不接受压缩或分块上传。JSON 不超过 512 KiB，音频或视频上传含表单开销不超过 25 MiB。并发连接最多 4 个。Host 仅接受带实际端口的 127.0.0.1 或 localhost，拒绝带 Origin 的浏览器请求。鉴权错误返回 401，模型不匹配返回 404，无法推理返回 422，队列已满返回 429，暂停或暂时不可用返回 503。请检查客户端是否会附加本版未实现的参数。
