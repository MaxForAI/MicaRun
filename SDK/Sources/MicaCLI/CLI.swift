import Foundation
import MicaRunKit

@main struct CLI {
    @MainActor static func main() async {
        do {
            var args = Array(CommandLine.arguments.dropFirst())
            func take(_ flag: String) -> String? {
                guard let i = args.firstIndex(of: flag), i+1 < args.count else { return nil }
                let value = args[i+1]
                args.removeSubrange(i...i+1)
                return value
            }
            let adjacent = Bundle.main.executableURL?.resolvingSymlinksInPath()
                .deletingLastPathComponent().appendingPathComponent("engine")
            let engine: URL
            if let path = take("--engine") { engine = URL(fileURLWithPath:path) }
            else if let adjacent, FileManager.default.fileExists(atPath: adjacent.appendingPathComponent("embedded.py").path) {
                engine = adjacent
            } else { engine = URL(fileURLWithPath:"dist/MicaRunKit/engine") }
            let directory = take("--scan").map { URL(fileURLWithPath:$0) }
            let connection = take("--connect"), output = take("--connection")
            let listen = take("--port"), apiPort = take("--api-port")
            let keyLimit = take("--jobs-per-key")
            let cacheMode = take("--cache") ?? "memory"
            let precisionFlag = take("--precision")
            let precisionArg = precisionFlag ?? "auto"
            let precision: Precision
            switch precisionArg {
            case "source": precision = .source
            case "saved": precision = .saved
            case "auto": precision = .auto
            case "desktop" where (connection != nil || apiPort != nil) && (args.first == "plan" || args.first == "job"):
                precision = .saved
            default:
                guard let value = Int(precisionArg), (1...32).contains(value) else { throw MicaError(usage) }
                precision = .bits(value)
            }
            let languageFlag = take("--language")
            let purpose = take("--purpose") ?? "all"
            let approved = args.last == "--approve"
            if approved { args.removeLast() }
            let folder = take("--data").map { URL(fileURLWithPath: $0) }
                ?? FileManager.default.homeDirectoryForCurrentUser
                    .appendingPathComponent("Library/Application Support/MicaRunKit CLI")
            let selected = take("--model")
            let model = selected ?? "auto"
            let jobFile = take("--job-key")
            let rawKV = take("--kv-bits"), rawWindow = take("--context"), rawOverflow = take("--overflow")
            let cmd = args.first ?? "status"
            guard let kv = KVPrecision(rawValue:rawKV == "auto" ? 0 : (Int(rawKV ?? "0") ?? -1)),
                  let window = Int(rawWindow == "auto" ? "0" : rawWindow ?? "0"),
                  window == 0 || (256...32768).contains(window),
                  let overflow = ContextOverflow(rawValue:rawOverflow ?? "reject"),
                  rawKV == nil && rawWindow == nil || cmd == "ask" || args.prefix(2).elementsEqual(["plan","chat"])
                      || args.prefix(3).elementsEqual(["job","submit","chat"]),
                  rawOverflow == nil || cmd == "ask" || args.prefix(3).elementsEqual(["job","submit","chat"]),
                  !["--kv-bits","--context","--overflow"].contains(where:args.contains)
            else { throw MicaError(usage, code:.invalidRequest) }
            let language = languageFlag ?? (cmd == "transcribe" ? "auto" : "zh")
            let text = args.dropFirst().joined(separator: " ")
            if ["help","-h","--help"].contains(cmd) { print(usage); return }
            if cmd == "version" { print(MicaRuntime.version); return }
            if cmd == "job-key" {
                guard args.count == 2 else { throw MicaError(usage) }
                try Service.writePrivate(args[1], data:JobCommands.newKey())
                print("OK")
                return
            }
            let start = ProcessInfo.processInfo.systemUptime
            guard let cache = PrefixCache(rawValue:cacheMode),
                  connection == nil || apiPort == nil,
                  keyLimit == nil || (cmd == "serve" && (1...32).contains(Int(keyLimit ?? "") ?? 0)),
                  cmd == "serve" ? (output != nil && apiPort == nil && connection == nil) : (output == nil && listen == nil),
                  !["--connect","--connection","--api-port","--port","--cache","--precision","--jobs-per-key"].contains(where:args.contains)
            else { throw MicaError(usage, code:.invalidRequest) }
            var endpoint: LocalEndpoint?
            if connection != nil || apiPort != nil {
                if let connection {
                    endpoint = try Service.read(connection)
                } else {
                    guard let port = apiPort.flatMap(Int.init), let key = ProcessInfo.processInfo.environment["MICARUN_API_KEY"]
                    else { throw MicaError("请设置 MICARUN_API_KEY 并提供本机接口端口。") }
                    endpoint = try LocalEndpoint(port:port, accessKey:key)
                }
            }
            if cmd == "job" || cmd == "plan" {
                try await JobCommands.run(args, endpoint:endpoint, keyFile:jobFile, approved:approved,
                    engine:engine, folder:folder, model:selected, language:languageFlag,
                    precision:precisionFlag == nil ? nil : precision, policy:precisionFlag,
                    kv:kv, window:window, overflow:overflow)
                return
            }
            if cmd == "ask", args.contains("--jsonl"), args != ["ask","--jsonl"] {
                throw MicaError(usage, code:.invalidRequest)
            }
            if cmd == "ask", endpoint != nil, cache == .ssd || cache == .adaptiveSSD {
                throw MicaError("只有本机启动方可以选择 SSD 缓存。", code:.forbidden)
            }
            let kit: MicaRuntime
            if let endpoint {
                let scope: Scope = cmd == "transcribe" ? .asr : cmd == "voices" ? .tts : .chat
                kit = try await endpoint.connect(client:"cli-"+UUID().uuidString, scopes:[scope])
            } else {
                kit = try MicaRuntime(engine: engine, data: folder, client: "micactl")
            }
            defer { kit.close() }
            let info = try await kit.ready()
            let startup = Int(((ProcessInfo.processInfo.systemUptime-start)*1000).rounded())
            switch cmd {
            case "serve":
                guard let file = output, let port = Int(listen ?? "0") else { throw MicaError(usage) }
                try await Service.serve(kit, file:file, port:port, jobsPerKey:keyLimit.flatMap(Int.init))
            case "cache":
                let usage = try await kit.cacheUsage()
                print("\(usage.count) entries · \(usage.bytes)/\(usage.limit) bytes")
            case "precision":
                let item = try await kit.precisionInfo(for:model)
                print(item.model, "source", item.sourceBits, "selected", item.selected, "copies", item.copies)
                for bits in item.targets {
                    print(bits, "bits", item.estimates[String(bits)] ?? 0, "bytes estimated",
                          item.manualOnly.contains(bits) ? "manual only" : "")
                }
            case "quantize", "remove-copy", "select-precision":
                guard approved, model != "auto" else { throw MicaError("请明确指定 --model 并确认 --approve。") }
                if cmd == "select-precision" {
                    print(try await kit.selectPrecision(precision, for:model, approved:true).selected)
                } else if case .bits(let bits) = precision {
                    if cmd == "remove-copy" {
                        print("Remaining copies", try await kit.removePrecision(model,bits:bits,approved:true).copies)
                    } else {
                        for try await p in try await kit.quantize(model,bits:bits,approved:true) {
                            if let label = p.label { print(label) }
                            if p.event == .done { print("Created", model, bits, "bits") }
                        }
                    }
                } else { throw MicaError("请使用 --precision 指定目标位数。") }
            case "clear-cache":
                guard approved else { throw MicaError("请确认清空缓存后加 --approve。") }
                print("Remaining", try await kit.clearCache().bytes, "bytes")
            case "status":
                print("MicaRun \(info.version) · \(info.profile ?? "legacy") · \(info.state.workers) workers · \(startup) ms")
                print("Budget \(info.state.cap) bytes · warm \(info.state.warm) · \(info.state.bits)bit")
                print("Capabilities", info.capabilities.joined(separator:", "), info.features?.joined(separator:", ") ?? "")
                for m in info.models { print(m.kind, m.id, m.bits, m.title, m.engine ?? "", m.quantization ?? "") }
            case "import":
                guard args.count == 2 && approved else { throw MicaError(usage,code:.invalidRequest) }
                print(try await kit.importLocal(URL(fileURLWithPath:args[1]),approved:approved))
            case "catalog":
                for row in try await kit.catalog(existingModels:directory) {
                    let state = row.installed ? "installed" : row.reusable ? "reusable" : row.partialBytes > 0 ? "partial" : "available"
                    let fit = !row.fitsBudget ? "over budget" : !row.fitsDisk ? "insufficient space" : ""
                    print(row.id, row.kind, "\(row.bits)bit", "\(row.bytes)B", "RAM≈\(row.estimatedBytes)B", state, fit, row.memoryPlan?.fit ?? "",
                          row.memoryPlan.map { "context=\($0.context) max=\($0.maxContext) KV=\($0.kvBits)" } ?? "")
                }
            case "recommend":
                guard let task = ModelTask(rawValue:text.isEmpty ? "chat" : text),
                      let lang = ModelLanguage(rawValue:language), let use = ModelPurpose(rawValue:purpose)
                else { throw MicaError(usage, code:.invalidRequest) }
                let choice = try await kit.recommend(task, language:lang, purpose:use)
                print(choice.chip, "\(choice.totalBytes / 1_073_741_824) GiB", "budget \(choice.capBytes/1_048_576) MiB",
                      choice.pressure)
                print("ready", choice.ready ?? "none", "suggested", choice.suggested ?? "none")
                if let suggestion = choice.suggested,
                   let row = try await kit.catalog().first(where:{ $0.id == suggestion }) {
                    print("download \(row.bytes) B · RAM ≈ \(row.estimatedBytes) B")
                }
                if let score = choice.evidence {
                    print("\(choice.language) · \(choice.readyBits ?? 0)bit", score.score, "/", score.tested.count,
                          score.passed.joined(separator:", "))
                }
                print(choice.reason)
            case "evaluate":
                guard approved, model != "auto" else { throw MicaError("请提供 --model 并通过 --approve 确认。") }
                for try await p in try await kit.evaluate(model, approved:true) {
                    if let progress = p.assessmentProgress {
                        print(progress.completed, "/", progress.total, progress.phase, progress.language ?? "", progress.task ?? "")
                    }
                    if let report = p.assessment {
                        print(report.model, "\(report.bits)bit", report.autoCandidate ? "auto" : "manual")
                        for lang in report.languages.keys.sorted() {
                            if let result = report.languages[lang] {
                                print(lang, result.score, "/", result.tested.count, result.passed.joined(separator:", "))
                            }
                        }
                    }
                }
            case "benchmark":
                let sample = try await kit.benchmark()
                print(sample.tokens, "tokens", sample.tps, "tok/s", sample.ms, "ms", sample.peak, "bytes")
            case "voices":
                for item in try await kit.voices() {
                    print(item.model, item.id, item.name, item.language ?? "")
                }
            case "reuse", "download":
                guard model != "auto" else { throw MicaError("请通过 --model 提供目录 ID。") }
                let stream: MicaRuntime.Stream
                if cmd == "reuse" {
                    guard !text.isEmpty else { throw MicaError("请指定模型文件夹。") }
                    stream = try await kit.reuse(model, from:URL(fileURLWithPath:text))
                } else {
                    guard approved else { throw MicaError("请先核对模型和体积，确认后加 --approve。") }
                    stream = try await kit.download(model, approved:true)
                }
                for try await step in stream {
                    if let p = step.progress { print(p.received, "/", p.total) }
                    if let result = step.result { print(result, model) }
                }
            case "discard", "remove":
                guard approved, model != "auto" else { throw MicaError("请提供 --model 并通过 --approve 确认。") }
                if cmd == "remove" { try await kit.removeModel(model, approved:true) }
                else { try await kit.discardPartial(model, approved:true) }
                print("OK", model)
            case "batch":
                guard ["source","auto"].contains(precisionArg), cache != .ssd, cache != .adaptiveSSD else {
                    throw MicaError("批量模式使用源模型，不写入 SSD。")
                }
                let inputs = args.dropFirst().map { [ChatMessage(.user,$0)] }
                let rows = try await kit.batchChat(inputs, model:model)
                let encoded = try JSONEncoder().encode(rows)
                print(String(decoding:encoded,as:UTF8.self))
            case "ask":
                if args == ["ask","--jsonl"] {
                    try await LineChat.run(kit, model:model, precision:precision, cache:cache,
                                           kv:kv, window:window, overflow:overflow)
                    return
                }
                let chat = try await kit.chat([ChatMessage(.user, text)], options: .init(model:model, precision:precision, cache:cache,
                    kvBits:kv, contextWindow:window, overflow:overflow))
                for try await packet in chat where packet.event == .delta {
                    FileHandle.standardOutput.write(Data((packet.text ?? "").utf8))
                }
                print()
            case "transcribe":
                let file = URL(fileURLWithPath: text)
                let id = model == "auto" ? "whisper-base" : model
                let result: Packet
                if info.supports("manage") {
                    result = try await kit.transcribe(file,language:language,model:id,precision:precision)
                } else {
                    result = try await kit.transcribe(pcm16k:Service.pcm(file),language:language,model:id,precision:precision)
                }
                print(result.text ?? "")
            case "measure":
                try await Timing.run(kit, model: model, startup: startup)
            case "check":
                try await check(kit)
            default:
                throw MicaError(usage, code: .invalidRequest)
            }
        } catch {
            FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
            exit(1)
        }
    }

    static let usage = """
    micactl [--engine DIR] [--data DIR] [--model ID] COMMAND
      serve --connection NEW_PRIVATE_FILE [--port 0] [--jobs-per-key N]   (stdin: release | status | stop)
      --connect PRIVATE_FILE status | ask TEXT | transcribe FILE | voices
      --api-port PORT status | ask TEXT               (MICARUN_API_KEY)
      [--connect FILE [--job-key PRIVATE_FILE]] plan chat|asr|tts|video|generate [--persistent] [--input-bytes N]
        [--audio] [--audio-model ID] [--profile quick|standard|wide|native] [--voice ID]
      job-key NEW_PRIVATE_FILE       (create once per client and keep for restarts)
      --connect FILE --job-key PRIVATE_FILE job list | get ID | pause ID | cancel ID
        job resume ID --approve | delete ID --approve | result ID [--output NEW_FILE]
        job submit chat|tts|generate TEXT [--voice ID] [--profile quick] [--seed N] --approve
        job submit video|asr FILE [--step 5] [--audio] [--language auto] --approve
      cache | clear-cache --approve | ask TEXT [--cache memory|adaptive-ssd|ssd|off]
      ask --jsonl [--cache memory|adaptive-ssd|ssd|off]  (one independent {"text":"..."} per line)
      --model ID batch "TEXT 1" "TEXT 2" ["TEXT 3" "TEXT 4"]
      --model ID precision | ask TEXT [--precision auto|source|saved|BITS]
      --model ID --precision BITS quantize | select-precision | remove-copy --approve
      version | status | ask TEXT | check | measure | benchmark | voices
      import MODEL.gguf|MLX_DIR --approve
      ask TEXT | plan chat | job submit chat TEXT   [--kv-bits auto|8|16] [--context auto|256...32768]
      ask TEXT | job submit chat TEXT   [--overflow reject|compact]
      catalog [--scan MODEL_PARENT] | transcribe FILE [--language LANG]
      recommend [chat|asr|tts] [--language zh|en|ja|ko] [--purpose all|writing|code|general|follow|instruction]
      reuse MODEL_FOLDER | download --approve | evaluate --approve | discard --approve | remove --approve
    """

    @MainActor static func check(_ kit: MicaRuntime) async throws {
        let prompt = [ChatMessage(.user, "你好，请用一句中文打招呼。")]
        let plan = try await kit.estimate(prompt)
        let initial = try await kit.status()
        guard initial.workers == 0, plan.action == "run" else { throw MicaError("Unexpected cold state") }
        let warmed = try await kit.warm(model: plan.model)
        guard warmed.model == plan.model else { throw MicaError("Wrong model") }
        let invite = try await kit.invite(name: "second-app", scopes: [.chat])
        let guest = try MicaRuntime(invitation: invite)
        defer { guest.close() }
        let guestInfo = try await guest.ready()
        guard guestInfo.capabilities == ["chat"] else { throw MicaError("Bad grant") }
        var text = "", finished = false
        for try await p in try await guest.chat(prompt, options: .init(maxTokens: 40, temperature: 0)) {
            if let delta = p.text, p.event == .delta { text += delta }
            if p.event == .done { finished = p.text == text && p.cold == false }
        }
        guard !text.isEmpty, finished else { throw MicaError("Missing deltas") }
        print("PASS guest stream", text)
        let active = try await kit.status()
        guard active.clients?.count == 2, try await kit.revoke(invite.name) else {
            throw MicaError("Revocation failed")
        }
        if kit.info?.supports("tts") != true {
            guard try await kit.releaseIdle().workers == 0 else { throw MicaError("Model still resident") }
            print("PASS text-only kit · 0 workers")
            return
        }
        // A cold voice cannot be ready within a millisecond. No late audio
        // from this cancelled request may be delivered to the next consumer.
        do {
            let absent = try await kit.speak("测试超时。", options: .init(firstAudioTimeout: 0.001))
            for try await p in absent where p.event == .audio { throw MicaError("Unexpected audio") }
            throw MicaError("A missing first packet did not time out")
        } catch let error as MicaError where error.message.contains("超时") {}
        print("PASS first audio deadline and cancellation")
        var frames = 0
        for try await p in try await kit.speak("本地语音测试。") where p.event == .audio {
            guard p.offset == frames, let data = p.pcm, p.rate == 24000 else { throw MicaError("PCM gap") }
            frames += data.count / 2
        }
        guard frames > 1000 else { throw MicaError("Missing PCM") }
        let clean = try await kit.releaseIdle()
        guard clean.workers == 0, clean.clients?.count == 1 else { throw MicaError("Worker or peer remains") }
        print("PASS scoped socket, PCM frames", frames, "workers", clean.workers)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let share = try await StatusShare.open(kit, seconds: 20, directory: dir)
        guard let ticket = StatusShare.available(in: dir).first else { throw MicaError("Missing ticket") }
        let observer = try MicaRuntime(invitation: ticket)
        defer { observer.close() }
        let monitoring = try await observer.ready()
        guard monitoring.capabilities == ["observe"], monitoring.models.isEmpty else {
            throw MicaError("Observer can see private capabilities")
        }
        do {
            _ = try await observer.releaseIdle()
            throw MicaError("Observer could manage resources")
        } catch let error as MicaError where error.message.contains("无权") {}
        share.end()
        try await Task.sleep(nanoseconds: 250_000_000)
        guard observer.isClosed, StatusShare.available(in: dir).isEmpty else {
            throw MicaError("Monitor survived revocation")
        }
        print("PASS explicitly shared status and live revocation")
    }
}
