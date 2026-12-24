# MicaRunKit 0.19.0 · Apple Silicon 本地开发包

让 Mac 应用自己启动推理服务，按需加载、调度和卸载本地模型。应用管理窗口、麦克风、播放和用户资料。MicaRunKit 负责模型、任务、内存和音频数据。用户打开应用即可离线输入第一句话，无需启动 MicaRun 桌面控制台，也无需另装 Python、oMLX 或 HTTP 服务。

接入指南　[English](https://github.com/MicaHub/MicaRun/blob/v0.19.0/docs/integration.md) · [简体中文](https://github.com/MicaHub/MicaRun/blob/v0.19.0/README.zh-CN.md) · [日本語](https://github.com/MicaHub/MicaRun/blob/v0.19.0/README.ja.md) · [한국어](https://github.com/MicaHub/MicaRun/blob/v0.19.0/README.ko.md)

开发包根目录的 `version.txt` 是发布版本，`build.txt` 是构建号。排查问题时请同时记录这两个值。

## 多应用共享与配额

调度器在同一类后台任务之间轮换应用。原生 SDK 按客户端名分组，持久 HTTP 作业按作业密钥分组。运行中的任务不会仅为轮换而中断，已有的实时请求优先级、内存预算和让行机制继续有效。

宿主可以分别指定访客和本机 HTTP 的排队、内存额度。已有代码省略新参数时，每个分组最多新增 16 个等待任务，内存受全局预算约束。支持 `clientLimits` 的运行包可用以下接口。

```swift
import MicaRunKit

@MainActor
func connectEditor(to host: MicaRuntime) async throws -> MicaRuntime {
    let token = try await host.invite(name: "Editor", scopes: [.chat], seconds: 300,
                                      maxQueued: 2, memoryMiB: 3072)
    let editor = try MicaRuntime(invitation: token)
    _ = try await editor.ready()
    return editor
}

@MainActor
func startLimitedAPI(on host: MicaRuntime) async throws -> LocalEndpoint {
    try await host.startLocalAPI(jobsPerKey: 8, maxQueued: 2, memoryMiB: 3072)
}
```

用 `try await editor.status().usage` 查看当前额度。使用完毕后调用 `editor.close()`，接口由宿主调用 `try await host.stopLocalAPI()` 关闭。

`maxQueued` 为 1 到 16，`memoryMiB` 为 64 到 1,048,576。排队名额约束新提交的任务。已经接收的作业可以重新入队。内存额度用于准入和规划，按同一应用正在使用的各个推理通道合计，每个通道取调度预留与最近一次进程采样的较大值。进程运行时仍可能出现额外开销。HTTP 分组依据调用方提供的作业密钥，未传密钥的即时请求共用一组。

访客的 `status().usage` 提供自己的任务、等待时间、内存与输出计数。宿主和获得观察权限的会话还可查看 `clients`。统计只在当前授权会话内有效。后台任务等待至少 30 秒后，下一次有空闲通道时可以获得一次优先调度，前 1 秒暂缓普通对话抢占。两次优先调度至少相隔 8 秒。实时语音、内存压力、通道占用和现有额度仍然有效。

启动方可以调用 `try await host.startLocalAPI(port: 0, jobsPerKey: 8)`，或执行 `./micactl serve --connection service.json --jobs-per-key 8`。每把密钥限制在 1 到 32 条之间，所有密钥仍共用 32 条保存名额。默认沿用共享总额。需要调整上限时，先停止接口并重新启动。原作业和断点仍可读取、继续、取消或删除。旧运行时不支持这项功能，显式指定限额时新版 SDK 会报告不支持。

已保存作业密钥的应用可用 `./micactl --connect service.json --job-key client.key plan chat --persistent` 检查配额。只有 `keyJobLimitChecked` 为真，才检查了此密钥的上限。`keyJobLimit` 表示本密钥已满，`jobLimit` 表示宿主已满，`queueFull` 表示暂时无法排队。请固定使用原来的作业密钥。

## 先跑通一轮

在 macOS 14 或更高版本的 Apple Silicon Mac 上，进入导出的开发包目录。`micactl` 自动定位旁边的 `engine`。默认使用专用资料库，显式提供连接凭据时可以接入正在运行的宿主。

从 GitHub Releases 下载官方 ZIP 与同名校验文件，先核对 SHA-256，再解压。首次打开命令行程序时，macOS 可能需要联网验证公证信息。运行开发包无需另装构建工具。从源码构建需要含 Foundation Models 接口的 Apple SDK 和 CMake 3.22 或更新版本。

```sh
./micactl version
./micactl status
./micactl plan chat
./micactl ask "早上好"
./micactl recommend chat --language zh --purpose writing
./micactl check
```

`status` 在空资料库应显示 `0 workers`。`ask` 首次加载内置的 Gemma 3 270M IT 4 位，流式返回文字。它适合验证设备、问候和短指令，复杂任务建议按设备条件选用其他模型。`check` 验证预热、共享、撤销、释放，以及运行包可用的音频能力。单独执行 `ask` 会启动新宿主。需要热复用时先用 `serve` 启动服务，在另一终端用 `--connect` 接入。可加 `--data "/绝对路径/专用目录"` 指定资料位置，默认在当前用户的 `Library/Application Support/MicaRunKit CLI`。

| 运行包 | 可用能力 | 需要另行选择的模型 |
| --- | --- | --- |
| MicaRunKit-Text | MLX、GGUF、可用的 Apple 系统模型、调度、共享、模型管理、持久文本作业 | 更多对话模型 |
| MicaRunKit-Speech | 文字包全套能力、macOS 系统语音、Whisper 转写 | 转写权重 |
| MicaRunKit | 语音包全部能力、神经语音、Apple Vision 视频分析、可选字幕、视频生成 | Whisper、Kokoro、Fish、VoxCPM2、FastMetal 等权重 |

三个包只预装一个小型对话模型。每个包都支持本地量化、显式开启本机 HTTP 服务和持久作业。不同模型有各自的许可和硬件需求。下载前先检查组件、模型状态和内存预算。桌面控制台可选。

## 接入自己的应用

用 Swift 5.9 或更新的 Apple 开发工具编译随包示例。构建和运行都可以离开 MicaRun 源码目录。

```sh
swift run --package-path Examples/QuickStart --scratch-path ../MicaRunExampleBuild -c release QuickStart "$PWD/engine" "给我一个问候"
```

在 SwiftPM 应用中添加 `.package(name: "MicaRunKit", path: "../MicaRunKit/SDK")`，应用 target 依赖 `.product(name: "MicaRunKit", package: "MicaRunKit")`。按实际相对位置调整路径。将 `engine`、`ThirdParty`、`version.txt` 和 `build.txt` 放进应用的 `Contents/Resources`，保留文件权限和目录层级。`micactl`、示例与 SDK 源码只在开发时需要。分发前由宿主签名嵌套可执行文件，完成应用公证和升级测试。开发包不自动更新，升级时请使用同一版本的 SDK 和引擎。

```swift
import Foundation
import MicaRunKit

@MainActor
func ask() async throws {
    let root = try FileManager.default.url(for: .applicationSupportDirectory,
                                           in: .userDomainMask, appropriateFor: nil, create: true)
    let runtime = try MicaRuntime(data: root.appendingPathComponent("Example/Runtime"),
                                  client: "Example", idle: .short)
    defer { runtime.close() }
    let info = try await runtime.ready()
    guard info.supports("chat") else { throw MicaError("Missing chat support") }
    let messages = [ChatMessage(.user, "写一句早安问候。")]
    let plan = try await runtime.estimate(messages)
    print(plan.action, plan.model, plan.bits, plan.bytes)
    let options = ChatOptions(maxTokens: 64, firstTextTimeout: 40)
    for try await p in try await runtime.chat(messages, options: options) {
        if p.event == .delta { print(p.text ?? "", terminator: "") }
        if p.event == .done { print(p.model ?? "", p.bits ?? 0) }
    }
}
```

长期运行的应用应在整个会话中持有同一实例。`ready()` 只启动调度器。`warm()` 在输入框获得焦点等场合提示系统加载权重，不产生模拟对话。资源不足时可拒绝预热。`estimate` 是即时预测，不加载、生成或清退模型。展示实际模型和位宽时，以 `started` 或 `done` 为准。`.auto` 使用调度器，`.source` 保持原权重，`.bits(4)` 要求明确选择模型且本地具备该精度。部分层动态降档取决于结构和本机校准。

前台短对话第一次使用某个精度时，如果还没有兼容的逐层校准记录，先用已验证的原权重生成。模型空闲两秒后，剩余时间和预算充足才自动尝试校准。新请求可打断校准。完成前保持原始精度，未完成的方案不写入缓存。校准不延长原有的空闲卸载期限。在有观察权限的连接上，`state.calibration` 提供 `pending`、`checking`、`calibrated`、`protected` 等状态。校准与下文的手动语言样例检查各自独立。

通过 `ready().supports(...)` 区分协议 v1 下的功能。`info.models` 是启动快照，`runtime.models` 和 `onModels` 反映后续变化。`onState` 和 `status()` 提供资源状态。捕获 `MicaError.code` 区分 `incompatible`、`unsupported`、`forbidden`、`busy`、`integrity`、`insufficientSpace`、`timeout`、`disconnected` 等情形。用户取消用 `CancellationError` 处理。旧运行时可能缺少新字段。应用可继续用基础对话，跳过缺失的可选功能。

## 同一入口调用三种文本引擎

宿主只需嵌入一个 `engine`。MLX 读取受支持的 Safetensors 目录，内置 llama.cpp 读取带有受支持对话模板的 GGUF 文本模型。Apple Foundation Models 由 macOS 提供。按 `ready().models` 或 `runtime.models` 枚举可用 ID。系统模型需要 macOS 26 或更新版本、支持的设备和已就绪的 Apple Intelligence。运行时不会代为开启它。

选择已信任的本机文件，先获取用户同意，再交给启动应用。GGUF 分片应在同一目录，文件名采用 `model-00001-of-00003.gguf` 的形式，可选择其中任意一片。运行时复核分片、内容摘要、模型结构和模板，复制到私有目录。移除时只清理受管理的副本。导入不会安装第三方服务或执行自带 Python 脚本。

```sh
./micactl status
./micactl catalog
./micactl plan chat --model qwen3-14b-4bit --context 8192 --kv-bits 8
id=$(./micactl import "/path/to/model.gguf" --approve)
./micactl ask "用一句话解释月相。" --model "$id" --context auto --kv-bits auto
printf '%s\n' '{"text":"Give me two moon facts.","maxTokens":64}' | ./micactl ask --jsonl --model "$id"
```

```swift
@MainActor
func askLocal(_ runtime: MicaRuntime, file: URL, approved: Bool) async throws {
    let model = try await runtime.importLocal(file, approved: approved)
    let options = ChatOptions(model: model, maxTokens: 64, kvBits: .auto,
                              contextWindow: 0, overflow: .compact)
    let input = [ChatMessage(.user, "用一句话解释潮汐。")]
    let estimate = try await runtime.estimate(input, options: options)
    guard ["run", "evict"].contains(estimate.action) else { return }
    for try await packet in try await runtime.chat(input, options: options) {
        if packet.event == .delta { print(packet.text ?? "", terminator: "") }
        if let d = packet.diagnostics {
            print(d.engine ?? "", d.firstTextMs as Any, d.sampledPeakBytes as Any)
        }
    }
}
```

- `model: "auto"` 只考虑已安装且符合条件的版本。外部导入和系统模型默认仅手动使用。启动应用可在用户确认后调用 `try await runtime.evaluate(id, enroll: true, approved: true)`。本地每种语言检查 5 项，至少通过 2 项的语言才参与该语言的自动选择。各引擎之间不换算权重，指定模型或精度的请求不能自动改投其他模型。
- `catalog()` 返回的 `memoryPlan` 区分下载字节、当前余量、预留字节、窗口与 KV。建议值会考虑其他工作进程、待分配内存和语音预留。`estimateTask(.chat, model: id)` 可查看未安装目录项，`modelReady == false` 仍可有容量预估。只有 `estimate(_:options:)` 会检查具体对话的分词。没有已验证布局的模型保留登记上限，估算值不保证加载成功。
- `kvBits` 取 `.auto`、`.fp16` 或 `.q8`，与权重精度分开。KV 8 位使用 MLX 分组量化或 llama.cpp Q8_0。只有支持的布局才可选。8 位可能降低长窗口峰值，也可能增加处理时间或影响回答。窗口为 0 时按预算规划，手动为 256 至 32768，且不能超过引擎和模型的上限。8 位和非 MLX 请求跳过 MLX 前缀缓存及 SSD 快照。
- KV 设置为 `.auto` 时，普通 MLX 和 GGUF 对话可在预算不足或持续内存压力下，从 16 位转到 8 位后继续输出。保持同一窗口和已生成的 token，切换过程可能短暂停顿，之后的生成可能改变。本轮最多降一次，下一轮重新评估。固定 KV、工具调用、结构化输出、批处理和系统模型均跳过此机制。使用完成事件的 `kvBits` 和 `diagnostics` 查看实际位宽、切换点、续写等待和逐层权重变化，详见[指标释义](api.md)。
- 1907 对长输入增加调度前计数。可用 `estimate(_:options:exact:)` 核对模板长度和上下文，实际执行会重新核对可用余量。任务诊断中的 `countedInput`、`countMs`、`countWarm` 分别记录调度前的输入 token、计数耗时和是否复用空闲 MLX 或 GGUF 进程。计数缓存仅保存分组摘要和长度，最多 32 条，有效期 90 秒。
- `overflow` 默认为 `.reject`。`.compact` 在超限时按原角色摘录早期完整问答，保留开头的系统指令和最后一个问题。摘录有损，局部细节可能丢失。三次尝试仍超限则返回错误。不会改写原对话，不压缩工具、结构化输出或单条过长输入。完成包携带 `compactedTurns` 和 `originalPromptTokens`。
- `apple-foundation` 只用于实时对话。其 KV 精度、权重和部分内存由系统管理，无法从中断点继续。批处理、向量、结构化输出和工具契约目前需要兼容的 MLX 模型。GGUF 是固定权重，只提供文本生成和可恢复的普通文本作业。应用使用 `supports("chatWindow")` 判断扩展是否可用。

## 预估、内存和 SSD 缓存

`estimateTask(.chat)`、`./micactl plan video --persistent` 和 `POST /v1/runtime/estimate` 都只读取当前状态。可选任务为 `chat`、`asr`、`tts`、`video`、`generate`。先看 `supported` 和 `modelReady`，再看 `action`。可能立即运行、回收闲置资源、排队或拒绝，对应 `run`、`evict`、`wait`、`reject`。估算不锁定资源。`bits` 为 0 时没有可报告的精度。视频生成的 `peakStageBytes` 是最重阶段的调度预留。`diskRequiredBytes` 仅含持久作业输入量和 256 MiB 保留空间，不保证足以保存最终结果。

传入 `inputBytes` 后，`inputLimitBytes` 给出对应接口的字节上限。开发包持久视频最大 25 MiB，持久转写使用单声道 16 kHz、16 位 PCM，最长 5 分钟。输入过大时返回 `inputTooLarge`。HTTP 按整个请求体计算，包括媒体表单。调用 `openJobs()` 后再预估持久作业，`jobLimitChecked` 为真表示已检查作业数量。`jobLimit` 提示先删除不再需要的旧作业，`queueFull` 或 `clientBusy` 提示稍后提交。

默认队列最多等待 20 个新请求。全部为后台任务时，第 20 个位置留给实时请求。正在运行的任务不计入等待队列，已接收的任务在让行或切换阶段后可以重新排队。提交或继续作业遇到 `busy` 时请稍后重试，未入队的作业不会新增记录，原有断点保持不变。

语音预估可以传 `voice`，例如 `try await host.estimateTask(.tts, model: option.model, voice: option.id)`。按实际合成时的授权检查预设。`voiceUnavailable` 表示音色尚未就绪或当前连接没有权限。

`estimate(messages, options: options)` 用本地分词器和实际聊天模板计算输入长度，不加载权重。查看 `contextChecked`、`promptTokens` 和 `maxOutputTokens`，超限会返回 `reject`。首次检查新内容需要启动分词进程，建议在长文本提交前按需调用。短问答可以直接发送，或传 `exact: false` 只做快速资源预估。`bytes` 是调度预算，`kvBytes` 是按 16 位稠密注意力估算的 KV 大小，遇到混合结构时可能为空。滑动窗口可能使实际占用更低。

`ChatOptions(cache: .memory)` 为默认值。同一连接可复用一个完整匹配的输入前缀，最多 96 MiB，最长 120 秒，卸载时清除。关闭用 `.off`。仅在用户同意后由启动应用传入 `.ssd`，可在原资料目录和同一应用名下跨进程复用。普通受邀应用不能读写 SSD 缓存。桌面端可在设置中独立启用，默认关闭。SSD 缓存文件可能包含敏感信息，没有单独加密。24 小时后失效，下次启动、访问或空闲巡检时清理。总量上限 512 MiB，最多 24 条。用 `cacheUsage()` 查询，等待对话完成后用 `clearCache()` 清空。关闭新写入不会删除旧条目。

仅在预算允许、内存压力正常、原始权重精度且 KV 类型受支持时，按完整的 256 token 分块复用前缀。模型、权重、模板、应用作用域、精度或实际 token 不一致时重新计算。中断恢复有独立的检查点。`cacheSource` 显示 `memory`、`ssd` 或 `none`，`prefixTokens` 表示此次跨轮复用量。`savedPrefixTokens`、`diskSaved`、`diskReadMs` 和 `diskWriteMs` 描述本次缓存行为。SSD 命中仍要加载模型，短文本或小模型可能没有收益。

显式选择 `.adaptiveSSD` 或 `--cache adaptive-ssd` 时，第一次只在内存保存。再次命中至少 512 个 token 的相同前缀，且按首次处理输入的时间估算可省下至少 120 毫秒时，才尝试写盘。该阈值用于减少无效写入，实际重载耗时还取决于设备和系统负载。`diskDecision` 记录原因。这种模式与 `.ssd` 分开匹配，二者都要取得用户同意。

单独执行一次 `ask` 就会结束当前宿主。需要复用内存中的前缀时，用 `ask --jsonl` 在同一进程连续提交独立问题。每行一个 JSON 对象，`text` 必填，可选 `temperature` 与 `maxTokens`。命令行每完成一条就返回一行 JSON，不会自动拼接前面的问答。输入结束后关闭宿主。下面的示例使用默认内存缓存。

```sh
printf '%s\n' '{"text":"你好","maxTokens":24}' '{"text":"Good morning","maxTokens":24}' | ./micactl ask --jsonl
```

需要测试自适应写盘时，在得到用户同意后加 `--cache adaptive-ssd`，使用有相同长前缀的多条输入。查看 `cacheSource`、`prefixTokens`、`diskDecision` 和 `diskSaved`。`firstUse` 表示首次处理，`cheapPrefill` 表示估算节省时间未达阈值，`stored` 表示已写盘。短问候通常不会写盘。`--connect` 连接无 SSD 缓存权限。

## 在 SDK 中管理本地精度

先调用 `precisionInfo(for:)`。它从已安装权重的检查结果返回源位数、可生成位数、空间估算、已有副本以及需手动选择的副本。缺少兼容格式时 `targets` 为空。它不会凭模型名称承诺支持。以下示例假定已安装相应模型，并已征得用户对本机空间消耗和质量变化的确认。

```swift
@MainActor
func makeCopy(_ runtime: MicaRuntime, model: String, approvedByUser: Bool) async throws {
    let info = try await runtime.precisionInfo(for: model)
    if info.targets.contains(4), !info.copies.contains(4), approvedByUser {
        for try await packet in try await runtime.quantize(model, bits: 4, approved: true) {
            if let percent = packet.percent { print(percent) }
        }
    }
}
```

只有启动应用可创建和移除副本。任务由同一调度器执行，可以取消或暂时让行。生成副本不改原始权重或所选偏好。通过 `ChatOptions(model: model, precision: .bits(4))` 指定单次精度。支持本地副本的转写模型也接受 `precision`。用 `selectPrecision(_:for:approved:)` 保存选择，传 `.saved` 显式跟随。用 `removePrecision(_:bits:approved:)` 移除由此资料库生成的副本。低位再量化有精度损失，标为 `manualOnly` 的副本不会自动替代源权重。

命令行用 `micactl --model ID precision` 查询。确认目标后用 `micactl --model ID --precision 4 quantize --approve` 生成，`select-precision` 设为偏好，`remove-copy` 清理。通过 `--connect` 接入的客户端没有管理权限。转写时先在客户端将文件转成 16 kHz 单声道 PCM，最长 5 分钟，宿主无需读取调用方的文件路径。

在支持 `comparePrecision` 的运行包里，宿主可用 `try await runtime.evaluate(model, bits: bits, compare: true, approved: true)` 启动用户确认过的本机检查。读取流中的 `assessmentProgress` 和最终的 `assessment.comparison`。每个配置使用相同的 24 题和 2048 个 token 的窗口。结果中的 `regular` 表示指定精度的 KV16，`compact` 表示其 KV8，`source` 表示副本对应的原始权重。只有可用的组合会返回。Auto 分语言比较逐题结果。测试不下载其他模型。

## 本机存储

有管理权限的宿主可通过 `storageStatus()` 查阅分类用量、模型预算和暂停下载候选。用 `setStorageBudget(limitMiB:approved:)` 设置预算，0 表示不限。预算覆盖模型、精度副本和下载暂存，包含进行中任务的剩余预留，应用内置的模型不计入。已有的模型和任务不会随预算变更被删除。

清理前向用户展示候选文件所属模型和字节数。收到明确确认后，将勾选的模型 ID 和这次清单的 `ticket` 传给 `discardDownloads(_:ticket:approved:)`。清单有效期为 180 秒，重新获取会替换上一次凭据。文件有变化、正在传输或凭据失效时应重新预览。接口不接受任意文件路径。

## 推荐、复用与下载

默认不读取其他应用目录。先询问用户是否已有模型，只扫描用户选择的模型父目录。`catalog(existingModels:)` 返回文件大小、预计内存、来源仓库、固定修订、许可、精度、下载进度与预算提示。`reusable` 只表示文件名与大小匹配。`reuse` 需要传入所选模型自身的目录，先验证清单与全部摘要，成功后才成为可用模型。APFS 优先使用写时复制，文件独立管理。删除开发包的副本不会删除原文件。跨卷复制可能需要完整磁盘空间。

```sh
./micactl catalog --scan "$MODEL_PARENT"
./micactl --model qwen3-06-4bit reuse "$MODEL_PARENT/qwen3-06-4bit"
./micactl benchmark
./micactl --model qwen3-06-4bit evaluate --approve
./micactl recommend chat --language ja --purpose code
```

- `recommend(.chat, language: .zh, purpose: .writing)` 读取当前预算、可用内存、语音预留和既有测量。`ready` 指此时可调度的本机模型，`readyBits` 和 `evidence` 对应该精度和语言。`suggested` 是可以考虑下载的模型。普通查询不自动测速、联网或安装。
- `benchmark()` 明确请求一次内置小模型测试。`measuredTps` 只代表小模型。`evaluate(_:bits:enroll:approved:)` 以可取消的后台任务运行中英日韩各 5 个本地固定样例，依次检查指令、简单计算、多轮、代码阅读和受约束写作。流中有 `assessmentProgress`，结束得到 `assessment`。每种语言至少通过 2 项且无运行错误才满足该语言的准入线。内置模型保留兜底资格。默认只手选的模型需要明确传 `enroll: true` 才能申请加入 Auto。保存分数、时间和版本标识，不保存测试问答。取消重测保留上一份有效记录。这组样例只提供局部选型线索。
- 在应用明确展示模型、许可、网络流量和存储成本并获得确认后，才调用 `download(_:approved:)`。读取每个 `progress.received` 与 `progress.total`。取消消费流的 Swift 任务可以暂停，使用同一数据目录重新确认下载会续传可用分片。校验失败不会发布半个模型。`discardPartial(_:approved:)` 删除未完成传输，`removeModel(_:approved:)` 仅移除运行库可管理的模型。

```swift
@MainActor
func install(_ runtime: MicaRuntime, id: String, confirmed: Bool) async throws {
    guard confirmed else { return }
    for try await step in try await runtime.download(id, approved: confirmed) {
        if let p = step.progress { print(p.received, p.total) }
    }
}
```

命令行对应操作为 `./micactl --model whisper-base download --approve`。先用 `catalog` 核对大小和来源。`discard` 和 `remove` 也需要 `--model` 及 `--approve`。本地导入失败时不会自动改用网络。

## 多个应用共用一个模型进程

每个宿主指定一个独立的空资料目录。首次启动写入 `.micarunkit` 标记，拒绝未知非空目录和同一目录的第二个宿主。不要传入桌面版的数据目录。应用可以继续使用自己的项目目录、聊天记录和设置。

```swift
@MainActor
func share(engine: URL, data: URL) async throws {
    let owner = try MicaRuntime(engine: engine, data: data, client: "Editor",
                                sharing: .whileConnected)
    defer { owner.close() }
    let grant = try await owner.invite(name: "Reader", scopes: [.chat, .tts], seconds: 300)
    // In separate apps pass this invitation over a trusted private IPC channel.
    let reader = try MicaRuntime(invitation: grant)
    defer { reader.close() }
    _ = try await reader.ready()
    print(try await reader.tasks())
    _ = try await owner.revoke(grant.name)
}
```

- 默认 `.privateProcess` 跟随启动应用退出。`.whileConnected` 下，已连接且有计算授权的应用可以在启动应用关闭或崩溃后继续当前任务、提交新任务。旧邀请全部失效，原授权有效期不延长。观察者、未使用邀请和未完成握手都不能让服务常驻。最后一个计算连接退出或到期且启动方已离开时，服务结束并释放资料目录。
- v0.17 支持重新接入。原服务仍有计算连接时，启动方用同一个私有目录（0700）、应用名、组件版本、配置和预算重开，检查 `ready().rejoined`。访问这个目录就有机会接回推理和观察权限，切勿使用共享目录。需要恢复管理权限时，首次启动前生成 `OwnerKey()` 并存入应用自己的钥匙串，每次都传给 `ownerKey`。开启密钥后，缺少密钥或密钥不匹配都无法重连。恢复凭据经匿名管道传入，资料库仅在等待重连期间保存一次性握手信息。它不提供针对同账号恶意进程的隔离。
- 默认只用私有管道。发出邀请时才创建本机 Unix 套接字。每张票只能连接一次，期限 1–3600 秒，同时最多 8 张有效授权。使用受信的应用间通道传递，避免复制到剪贴板、写入日志、命令行参数或公共目录。这里没有自动发现、登录启动、公开端口或客户端代码签名校验。多个独立启动的私有实例各有自己的预算，不会自动合并。
- `.chat` 可提交文本和预热，`.asr` 可传入音频，`.tts` 可使用标准系统声音和单独获授权的音色。`.observe` 可查看模型、内存、客户端名称与任务计数。`.jobs` 还需至少一种计算权限。管理操作仅向启动方开放。受邀方无法读取宿主的文件或其他连接的内容。`leaseExpiresAt` 是本次授权到期的 Unix 时间戳，单位为秒。
- 控制台观察可以单独调用 `StatusShare.open(runtime)` 并保留返回对象，在「运行状态」中打开已授权应用。票据默认 10 分钟，调用 `end()` 撤销。每次重新连接需新邀请。

## 让命令行、Swift 和 HTTP 使用同一个调度器

私有模式仍是默认值。只有主动打开本机 API 后才监听 127.0.0.1。运行下面的命令不需要打开图形界面。在两个终端使用同一个私有连接文件，示例假定运行目录为解压后的开发包目录。

```sh
# 第一个终端。目录应由当前用户控制，文件必须尚不存在。
./micactl serve --connection "$HOME/.micarun-local.json"
# 第二个终端
./micactl --connect "$HOME/.micarun-local.json" status
./micactl --connect "$HOME/.micarun-local.json" ask '请用一句话介绍本地推理。'
```

启动终端可输入 `status`、`release` 或 `stop`。正常停止会关闭接口并删除凭据文件。异常断电后可能留有失效文件，程序不会覆盖它。桌面端开启本机 API 后也可使用 `micactl --api-port 11439 ask '你好'`，把当前密钥放入该进程的 `MICARUN_API_KEY` 环境变量，端口按实际值填写。连接失败直接报错，不会另开一份权重。

```swift
@MainActor
func shareLocalAPI(_ runtime: MicaRuntime) async throws {
    let endpoint = try await runtime.startLocalAPI()
    do {
        let peer = try await endpoint.connect(client: "editor", scopes: [.chat])
        defer { peer.close() }
        let snapshot = try await peer.status()
        print(snapshot.workers)
    } catch {
        try? await runtime.stopLocalAPI()
        throw error
    }
    try await runtime.stopLocalAPI()
}
```

通过受信通道传递凭据。HTTP 继续使用 Bearer 验证和 `/v1/chat/completions`。通过 `GET /v1/runtime` 读取汇总状态和预算，通过 `GET /v1/openapi.json` 查看此组件实际提供的路径。`POST /v1/runtime/invitations` 仅签发短期、单次、本机推理邀请，权限仅限组件支持的 chat、asr 或 tts，最长 300 秒。通过此入口连接的应用无法取得管理权、其他应用名称、作业或私有文件。启动方可以调用 `rotateLocalKey()`，换钥、关闭接口和启动方退出会撤销由该接口发出的邀请及连接。普通 SDK 直连邀请保持原生命周期。仅启动方可以释放闲置模型。

## 在命令行管理可恢复作业

使用 `serve` 的连接文件。每个应用另建一把作业密钥，只需创建一次。它和连接文件都必须是当前用户独占的普通文件。不要把两把密钥写进日志或提交到仓库。

```sh
./micactl job-key "$HOME/.micarun-jobs"
host="$HOME/.micarun-local.json"
key="$HOME/.micarun-jobs"
./micactl --connect "$host" plan chat --persistent
./micactl --connect "$host" --job-key "$key" job submit chat '写一份简短周报' --approve
./micactl --connect "$host" --job-key "$key" job list
```

复制返回的 `id` 到变量 `job` 后执行单个操作。已完成的作业可以直接取回结果。删除后无法恢复。

```sh
./micactl --connect "$host" --job-key "$key" job get "$job"
./micactl --connect "$host" --job-key "$key" job pause "$job"
# 等状态为 paused，重开服务后仍用原作业密钥
./micactl --connect "$host" --job-key "$key" job resume "$job" --approve
# 等状态为 completed
./micactl --connect "$host" --job-key "$key" job result "$job" --output "$HOME/result.json"
./micactl --connect "$host" --job-key "$key" job delete "$job" --approve
```

`job cancel "$job"` 取消并清理中间进度。把提交部分换成 `job submit tts '早上好' --approve`、`job submit asr clip.wav --approve`、`job submit video clip.mov --step 1 --audio --approve` 或 `job submit generate 'Sunrise over a bay' --profile quick --seed 42 --approve`。二进制结果用 `--output` 指定新文件。媒体上传连同表单合计不超过 25 MiB。需先安装转写、字幕和生成所需模型，画面分析默认不带字幕。服务会先校验结果文件，命令行按块写入并核对接收长度，只在接收完整后创建目标文件。同名文件会保留。

直接调用 HTTP 时，作业路径都要同时携带当前服务的 Bearer 密钥和客户端自己的 `X-MicaRun-Job-Key`。后者为 32 个随机字节编码的 64 位小写十六进制字符串。密钥丢失后不能通过接口找回作业。原生 SDK 的作业区与 HTTP 作业区分别保存。每个 HTTP 服务的所有应用合计最多 32 条作业。它们共享同一个本机用户的存储，不防范能直接读取资料目录的进程。

## 让行、取消与跨重启作业

取消或断线会停止向调用方输出。常驻开启、内存压力正常、工作进程在安全位置确认停止时，下一位调用方可以复用权重。加载中、内存紧张、等待确认超时或用户明确释放时会退出进程。

`ChatOptions(background: true)` 让长文在前台请求到达时让行。相同模型、位宽和精度层级下，预算允许时保留一份短期 KV 缓存，上限 192 MiB、30 秒。只有原调用及完全匹配的 token 前缀能取回缓存，`reusedTokens` 包含已复用的输入部分。缓存不落盘。丢失缓存后，同模型、同精度的贪心解码按原顺序重建已提交部分，重建时间随长度增长。随机采样、换精度或换运行环境可能改变后续文字。

`tasks()` 和 `cancel(id:)` 只针对当前连接的实时任务。实时请求随连接结束而取消，不写持久作业。需要退出后继续时，应用应先告知用户作业输入、进度和结果会写入本机，得到同意后再提交。

```swift
@MainActor
func saveWork(_ host: MicaRuntime, approved: Bool) async throws -> String {
    try await host.openJobs()
    let item = try await host.enqueueChat([.init(.user, "写一份徒步准备清单。")],
                                           options: .init(temperature: 0), approved: approved)
    return item.id
}
```

1. 启动方用同一资料目录和固定 `client` 调用 `openJobs()`。受邀应用先取得 `.jobs` 和相应计算权限，自己生成 `JobKey()`，把编码后的值存入自己的钥匙串，每次连接用 `openJobs(key:)` 打开。重连需原客户端名、原密钥和新邀请。密钥只用于区分作业区，作业在宿主资料库本地保存，并未对宿主加密。请仅连接可信宿主。
2. 也可以用 `enqueueSpeech` 或 `enqueueTranscription(pcm16k:)`。`jobs()` 列出可见作业，`job(id)` 获取进度。文本按 token、语音按分段、转写按音频进度恢复。`job(id, action: .pause)` 发出暂停请求，等状态变为 `paused` 再恢复。退出后重新打开不会隐式启动推理。检查模型、状态和 `error`，用 `job(id, action: .resume)` 继续。异常退出只能恢复到最后一次落盘的进度。
3. `completed` 后用 `readJob(id) { chunk in … }` 顺序消费分片。对话和转写结果为 JSON，合成结果为 WAV。`.cancel` 取消，`deleteJob(id)` 删除。每个作业区上限 32 条，`expiresAt` 为最近一次状态写入后的第七天。打开或访问对应作业区时，运行库会清理过期且未运行的任务。单独重启宿主不会遍历未打开的作业区。请及时导出重要结果。

转写作业支持 `enqueueTranscription(pcm16k: pcm, precision: .source, approved: true)`。也可选择 `.auto`、`.saved` 或可用的 `.bits(n)`。`SavedJob.phaseModel` 和 `bits` 显示当前阶段的模型及权重位宽。视频进入字幕阶段，`model` 仍指画面模型，`phaseModel` 变成转写模型。位宽为 0 或缺失时，当前阶段尚未选定或没有单一位宽可报告。已确认取消的任务不会因断线变为可恢复。看到 `waitCode == "cancelling"` 时，等 `status == "cancelled"` 再删除。
4. `releaseIdle()` 只清理闲置工作进程。`idle: .short` 约 30 秒自动清理。连接仍可提交工作，最后关闭 `close()`。指定 `capMiB` 可以收紧该宿主的调度预算。它用于准入和让行，无法替代操作系统级硬限额，也不代表物理内存更小的真机。

## 画面、字幕与视频生成

完整包在宿主进程上开放以下 Swift 调用。视频采样间隔有 1、2、5、10、30 秒五档，最多 120 个采样点。启动应用选择一个不超过 25 MiB 的本机 MOV、MP4 或 M4V，用户同意后才复制到私有作业目录。受邀客户端不能指示宿主读取文件。HTTP 上传独立的文件内容。

```swift
@MainActor
func analyzeMovie(_ host: MicaRuntime, file: URL, approved: Bool) async throws -> SavedJob? {
    let plan = try await host.estimateTask(.video, audio: true, persistent: true,
        inputBytes: file.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0)
    guard plan.action == "run", approved else { return nil }
    try await host.openJobs()
    return try await host.enqueueVideoAnalysis(file, step: 2, audio: true, approved: approved)
}

@MainActor
func renderClip(_ host: MicaRuntime, approved: Bool) async throws -> SavedJob? {
    let plan = try await host.estimateTask(.generate, profile: .quick, persistent: true)
    guard plan.action == "run", approved else { return nil }
    try await host.openJobs()
    return try await host.enqueueVideoGeneration("Sunrise over a bay", profile: .quick,
                                                  seed: 42, approved: approved)
}
```

画面分析结果为带时间戳的 JSON，包含文字、标签和可选字幕。开启字幕后，`phase` 从 `video` 变为 `asr`，进度单位从帧变为毫秒。生成作业按阶段保存进度，结果是 MP4。重启后先读取原作业状态，再显式继续。

## 单独授权音色

宿主保存音色参数并选择可以使用它的应用。受邀方只能使用名称、模型和 ID，不会收到声音描述、语速或系统内部标识。API 共享与应用邀请独立。这里保存合成参数，不采集任何录音。

```swift
@MainActor
func shareVoice(_ host: MicaRuntime, approved: Bool) async throws -> Invitation? {
    guard approved else { return nil }
    let id = try await host.saveVoice("播报", options: .init(voice: "Tingting", rate: 175),
                                      approved: approved)
    return try await host.invite(name: "Reader", scopes: [.tts, .jobs], seconds: 300,
                                 voiceIDs: [id])
}
```

受邀方从 `voices()` 选择音色，用 `SpeechOptions(model: choice.model, voice: choice.id)` 调用。使用预设时不能覆盖其他参数。用 `revoke("Reader")` 撤销连接，再次邀请时重新指定音色。执行或恢复任务时会复核授权。用 `removeVoice(id, approved: true)` 删除预设。

## 语音与轮次

`voices()` 列出当前连接可选择的模型与声音，传给 `SpeechOptions(model:voice:)`。`speak` 返回单声道、有符号 16 位小端 PCM，以每包的 `rate` 和 `offset` 接收。系统声音的实时通路为 24 kHz。控制台保存的个人音色不会随授权公开。`transcribe(fileURL)` 只对启动方开放。跨应用传入 `transcribe(pcm16k: data, language: "zh")` 使用单声道 16 kHz、16 位小端 PCM，不含 WAV 文件头，最多 5 分钟。SDK 按 192 KiB 分片，结束或中断后清理临时输入。先安装相符的 Whisper 权重。

`Conversation.start` 按句分发文字和音频。`ChatOptions(firstTextTimeout:)`、`SpeechOptions(firstAudioTimeout:)` 和 `totalTimeout` 单位均为秒。前两者从各自提交时计时，包含排队与加载。整轮限时也覆盖可选转写、等待首句和音频合成。`speechUnavailable` 允许文本继续。应用按轮次 UUID 隔离回调，打断时先清空自己的播放队列，再调用 `interrupt()`。只需静音时调用 `silence()` 保留文本。`segment` 表示合成完成，设备是否播完由应用确认。SDK 不访问麦克风或扬声器。

命名的标准系统声音在首包前卡住时，若首音限时至少 3 秒，运行时可在 1.6 秒后退出辅助进程并用同名声音重试文件合成。不会延长设置的等待上限，也不会在已交付部分音频后重播。正常切换前后台文本时，预算充足就复用系统语音辅助进程。保留它会改变可执行性、模型或精度时，先回收再评估。系统压力和空闲策略仍有效。

## 批量短对话

v0.17 的启动应用可主动将 2 至 4 个独立问题交给同一模型，一次收取按原顺序返回的数组。适合离线摘要和分类。使用已安装的源精度、贪心解码和独立上下文，不复用对话缓存。批量计算的浮点运算顺序不同，即使温度为 0，输出也可能与逐条运行不同。普通对话始终单独运行，不会自动拼合多位用户的输入。

```swift
@MainActor
func answerTogether(_ runtime: MicaRuntime) async throws {
    let rows = try await runtime.batchChat([
        [ChatMessage(.user, "用一个词概括清晨的天气。")],
        [ChatMessage(.user, "Name one spring flower.")]
    ], model: "gemma3-270m-dwq", maxTokens: 32)
    for row in rows { print(row.index, row.text) }
}
```

命令行可以用 `./micactl --model gemma3-270m-dwq batch "早安" "Good morning"`。每组最多输出 256 个 token，输入与输出合计最多 1024 个 token，实际还受模型上限约束。任一组超限则整批拒绝。不支持的 KV 布局请改用单条对话。批量请求按背景优先级计入内存预算，允许前台插队，恢复时重算整批并只返回一次。取消、断开或退出不会留下可恢复的批量作业。

## 提前准备

v0.17 的启动方可以在用户聚焦输入框时调用 `prepareChat()`，或在进入语音界面时调用 `prepareSpeech(language: .zh)`。也可以在创建会话时使用 `Conversation(runtime, prewarm: ChatOptions(), prewarmSystemVoice: .zh)`，默认两项都关闭。文本仅加载模型，系统语音合成一条固定短句后丢弃样本，不使用用户输入、麦克风或扬声器。准备和首次生成耗时分开记录。

完整包的 `prepareSpeech(model: "kokoro-82m")` 可以只加载已安装的神经语音权重，不产生音频。预热会提前占用内存，建议在用户即将使用语音时调用。实际合成和首包仍需时间。关闭常驻或存在内存压力时会跳过。

返回 `prepared` 或 `resident` 表示已就绪。忙碌、内存紧张、预算不足、已有其他常驻模型、刚预热过或已关闭常驻时会跳过，分别返回 `busy`、`pressure`、`budget`、`keepResident`、`cooldown` 或 `disabled`。无需重试，可直接提交正常请求。预热让行后不会自行排队重启。开发者可以用 `make kit-load-test` 在语音包上跑中英文三轮混合负载测试。

## 读懂测量数据

终态数据包带有 `diagnostics`。通过 `MicaRuntime.onDiagnostics` 按请求接收，也可以读取本轮的 `Conversation.chatDiagnostics` 和 `speechDiagnostics`。分项包括排队、校验、加载、分词、处理输入、解码、语音准备与合成、重试、首次文字或音频。缺项表示未测得，阶段可能重叠，不能简单相加。记录只含计时、状态、次数和固定分类。非流式 HTTP 响应在可用时通过 `X-MicaRun-Timing` 返回计时。

v0.19 增加 `longestStage`、`reservedBytes`、`sampledPeakBytes`、`allocatorPeakBytes` 和 `tokensPerSecond` 等可选值。采样值是单个子进程观测到的物理占用下界，不能代表整机统一内存，也不含独立系统服务。Apple 的 `rateScope` 为 `endToEnd`，统计模型请求开始到输出结束的速度。MLX 和 llama.cpp 的 `decode` 只统计解码。调用 `releaseIdle()` 或 `status()` 获取最近一次释放的 `lastReleaseMs`。

`./micactl measure` 跑 3 轮中英文短句，每轮先卸载再生成，紧接着重复一次。文字包省略首音。命令只收取 PCM。`startupMs` 截止进程握手。`firstTextMs`、`firstSentenceMs`、`firstAudioMs` 从发起交互算到首字、可合成的首句、收到首包。`totalMs` 到该轮完成。`workerBytes` 是当时工作进程的合计占用，不含宿主与 GUI。冷启动保留完整性检查，并行导入已打包的依赖。`verifyMs` 到校验完成，`loadMs` 从校验完成到推理进程就绪。旧引擎缺失的分项会省略。短问候的 token 数太少，不能用来衡量长文速度。

源码开发者可在仓库根目录准备依赖后执行 `make developer-kits`，再执行 `make test sdk-test kit-verify kit-shared-test kit-jobs-test kit-replay-test`。导出的开发包独立运行，不需要源码仓库里的构建脚本。

执行 `make kit-soak-test` 可在临时资料库里持续 20 分钟轮流提交中英文请求。每轮有前台、受邀后台、命令行和回环 HTTP 四个调用，定期取消附加请求并更换 API 密钥。运行结束后检查空闲卸载与资料库锁释放。用 `SOAK_SECONDS=60` 可做短测。测试只用内置模型和合成输入，无需打开桌面应用。
