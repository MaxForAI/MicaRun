# MicaRunKit · v0.15.0 本地开发版

一款 Mac 应用可以自带 MicaRun。开发者在构建时编译 Swift 包，复制运行资源。最终用户只需打开自己的应用。已有的桌面控制台和 OpenAI 风格接口可独立使用。

## 在 Apple Silicon Mac 上构建

需要 macOS 14 以上版本及包含 Swift 5.9 或更高版本的 Apple 开发工具。首次准备构建资源需要网络，已有项目缓存可跳过第一条。运行阶段不拉取模型。

```sh
make deps
make runtime-kit sdk-build sdk-test
BIN=$(swift build --package-path SDK -c release --show-bin-path)
"$BIN/micactl" status
"$BIN/micactl" ask "你好"
"$BIN/micactl" check
"$BIN/micactl" measure > .build/latency.json
```

在另一个 Swift 包中添加 `.package(name: "MicaRunKit", path: "../MicaRun/SDK")`，为应用 target 链接 `.product(name: "MicaRunKit", package: "MicaRunKit")`。把 `dist/MicaRunKit/engine`、`ThirdParty` 和 `version.txt` 原样放到最终应用的 `Contents/Resources`。应用自行完成嵌套可执行文件的签名和分发校验。本地开发包不会自动上传或公证。

## 一轮流式对话

```swift
import Foundation
import MicaRunKit

@MainActor
func ask() async throws {
    let support = try FileManager.default.url(for: .applicationSupportDirectory,
                                               in: .userDomainMask, appropriateFor: nil, create: true)
    let runtime = try MicaRuntime(data: support.appendingPathComponent("Example/Runtime"),
                                  client: "Example", idle: .short)
    defer { runtime.close() }
    let info = try await runtime.ready()
    print(info.models.map(\.title))
    let input = [ChatMessage(.user, "给我一个适合散步的时间。")]
    let estimate = try await runtime.estimate(input)
    print(estimate.action, estimate.bytes)
    let stream = try await runtime.chat(input)
    for try await item in stream where item.event == .delta {
        print(item.text ?? "", terminator: "")
    }
}
```

`micactl measure` 会在本机跑 3 轮中英文短句。每一轮先显式卸载再生成一次，随后立即重复一次。`firstTextMs` 和 `firstAudioMs` 均以调用 `Conversation.start` 为起点，终点分别是 SDK 收到第一段文字和第一个可播放的 PCM 包。数字不含应用或宿主的进程启动，也不含扬声器延迟。`totalMs` 到合成结束，`workerBytes` 是随后观察到的推理子进程合计占用。命令只接收音频，不播放。

常驻应用在整个会话中保留一个 `MicaRuntime`。控制器启动时不会加载权重。点击输入或按下说话键时，可调用 `warm()` 提示系统预热。它通过正常准入检查，只校验和加载权重。低内存或有其他任务时可能被拒绝，首次生成仍可能需要编译计算内核。`estimate` 是即时预测，不会挤出其他模型。自动选择以请求实际入队时的预算为准，使用 `started` 或 `done` 的 model、bits 字段展示实际选择。

- `ChatOptions(model: "auto", precision: .auto)` 允许调度器根据可用量、当前权重、经验证的本地副本和模型结构选择。固定模型时不会另选别的模型。指定 `.source` 保持原权重，`.bits(4)` 需要明确模型且本地存在该版本。精度变化只在可校准的结构上生效，降档时仅切换部分层。SDK 预测和预热不生成量化副本。
- `background: true` 用于可让行的长任务。相同模型与位宽在内存充足时，后台生成在 MLX 处理完输入分块或生成 token 后让行。最多保留一份 192 MiB、30 秒的 KV 缓存。恢复需要相同内部随机标识、相同精度层级和完全一致的 token 前缀。缓存不落盘。结构不支持、安全余量不足或精度改变时，从已提交 token 恢复。缓存复用量由 `reusedTokens` 报告。
- `onState` 报告任务数、工作进程、模型和进程占用。`releaseIdle()` 释放空闲进程。空闲超时也会卸载，控制器仍可接单。观察者退出不影响被观察应用。关闭拥有者会终止其私有引擎和它签发的临时连接。
- 当应用需要语音时，`transcribe` 接受本地音频文件，`speak` 产出单声道 16 位小端 PCM。`Conversation.start` 可以接收语音或文本输入，按句衔接生成和合成。消费方按轮次 UUID 隔离音频，先停止播放器，再调用 `interrupt()`。需要保留转写和文字时，停止播放器后调用 `silence()`，即使还在转写也会取消本轮之后的合成。只有播放器确认播放完毕的语句才适合写入语音上下文。语音模型可选，轻量包只附带 Gemma 3 270M IT 4 位。系统声音使用 macOS 已有资源。
- 聊天、语音、取消、状态和预算是 v0.15 SDK 的接口。控制台继续提供下载、量化、视频、作业恢复及本地 HTTP。短交互不写入作业日志。需要跨重启恢复时请显式使用[持久作业接口](api.md)。

### 系统语音的时延与释放

在 SDK 的短交互中，系统声音使用 AVSpeechSynthesizer 回调，实时转换成 24 kHz 单声道 PCM。流式路径在内存中分片传输音频。每个片段使用独立的请求编号并检查样本偏移，恢复时检验已交付前缀，避免重复。指定的本地声音在首包前无法合成时，运行时可按原路径尝试同一系统声音。首包交付后的错误会停止朗读并保留文本。

对时延有要求的应用可以用 `SpeechOptions(firstAudioTimeout: 5)` 给每句朗读设置 5 秒首包限时。计时从 SDK 提交语音任务开始，覆盖排队和加载，首包到达便解除限时。超时取消该语音请求并通知应用，文字生成可继续。默认值为空，适合需要较长时间加载的语音模型。

如果设置了至少 3 秒的首包限时，使用 Tingting 或 Samantha 等按名称选择的系统声音时，原生渲染启动后 1.6 秒仍未送出第一包，运行时会先退出这条语音进程，再用同名 macOS 系统声音尝试文件合成。临时文本与音频只写到独立任务目录，任务结束即清理。备用路径要等这段话合成完毕才返回音频，不延长应用设置的总限时。已发出部分音频、正在复核断点、按标识符指定的声音和神经语音不会触发这个计时切换。前台轮次使用 macOS 的用户发起活动标记，结束时归还，允许系统闲置睡眠。

系统语音和神经语音共用一个合成槽位。只要内存充足，连续交互可复用同一系统辅助进程。预算同时核算已驻留开销和未兑现的预留。保留语音会改变对话模型、精度或准入结果时，运行时会先释放语音再重新评估。空闲最多 30 秒、手动释放、内存压力、取消正在合成的任务或宿主退出时，都会结束相应进程。控制台的完整文件导出仍按可恢复分段保存。

## 资料与共享

每个私有实例使用自己的空目录。运行时自动创建 `.micarunkit` 标记，拒绝未知非空目录。引擎退出后可向此目录下的 `models/<catalog-id>/` 加入完整的已校验权重。不要传入桌面版资料目录。目录租约在进程退出时释放。应用自行管理同一台 Mac 上多份私有模型带来的磁盘和内存成本。

默认没有监听端口或本地套接字。需要协作时，拥有者调用 `invite(name:scopes:seconds:)`，通过受信渠道将一次性邀请直接交给对方的 `MicaRuntime(invitation:)`。使用当前登录用户私有目录内的 Unix 套接字。有效期 1 至 3600 秒，最多 8 个临时授权，可用 `revoke` 立即撤销。邀请是持有者凭据，不要打印、长期保存或通过剪贴板发送。该机制没有校验其他软件的代码签名，使用范围是同一登录用户下的可信本机应用。

| 授权 | 允许操作 |
| --- | --- |
| chat | 预估、提交和取消自己的文本任务，按预算预热 |
| tts | 使用标准系统声音生成自己的语音 |
| observe | 查看资源汇总、已授权的客户端名称和任务数量 |

受邀方不能查看其他应用的提示词、结果、音频，不能打开文件或读取保存的音色，不能启动 HTTP 服务、写设置、下载模型或清退其他应用的进程。运行时内部编号与各连接的请求编号分开。关闭受邀应用只撤回自己的工作。

控制台查看状态需由拥有者调用 `StatusShare.open(runtime)` 并持有返回对象，再在控制台「运行状态」点「查看已授权应用」。只读票据最多使用一次，默认 10 分钟。拥有者调用 `end()` 或退出会撤销授权。控制台断开后，如需重新连接请在拥有者处重新授权。该功能仅供同一 Mac 下的登录用户使用。

## 验证

```sh
make test sdk-test
python3 -B tools/kit_smoke.py --idle --native
make kit-ui-test
```

`kit_smoke.py` 在临时目录用真实 MLX 模型检查中英文输出、授权界限、同名任务、后台让行与逐字恢复、语音、取消、预热和卸载。`--pack` 可重复传入现有目录，复制到临时库。单次让行可能发生在第一块输入完成前，或超过保留上限。测试缓存命中可使用 `--require-cache` 并调整输入长度和提交时机。测试使用系统合成的音频做转写，无需打开麦克风。

`--native` 检验原生系统声音的热复用、分片与取消，`--require-warm-stop` 检验文本被打断后复用工作进程。`--cap-mib` 可以缩小单个运行时的调度预算，`--during-decode` 允许在已有输出时插入前台任务。下面的命令使用已经下载好的 4B 模型目录，检验后台恢复后的文字与不中断时完全相同。`--output` 的 `foregroundMs` 从插入前台请求算到第一段文本，`totalMs` 从后台任务提交算到它恢复并生成完毕。`cursor` 只统计已经输出的 token，`reused` 也包括输入。

```sh
python3 -B tools/kit_smoke.py --pack "$MODEL_ROOT/qwen3-4b-instruct" \
  --cap-mib 5700 --during-decode --delay .095 --repeat 68 --require-cache \
  --output .build/shared.json
```
