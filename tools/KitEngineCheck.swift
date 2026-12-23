import Foundation

// Exercise the actual runtime, decoding public Swift types rather than raw JSON.
@main struct KitEngineCheck {
    @MainActor static func main() async throws {
        guard CommandLine.arguments.count == 3 else { throw MicaError("Provide engine and Qwen3 GGUF URLs.") }
        let temp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let engine = URL(fileURLWithPath:CommandLine.arguments[1])
        let gguf = URL(fileURLWithPath:CommandLine.arguments[2])
        let runtime = try MicaRuntime(engine:engine, data:temp, client:"EngineCheck")
        defer {
            runtime.close()
            try? FileManager.default.removeItem(at:temp)
        }
        let info = try await runtime.ready()
        guard info.version == "0.19.0", info.supports("chatWindow"), info.supports("importLocal"),
              info.supports("stageDiagnostics") else { throw MicaError("Missing v0.19 feature flags") }
        let rows = try await runtime.catalog()
        guard let model = rows.first(where:{$0.id=="qwen3-14b-4bit"}),
              let memory = model.memoryPlan, !model.installed, memory.kv8,
              memory.engine == "mlx", memory.downloadBytes > 8_000_000_000 else {
            throw MicaError("Missing memory estimate")
        }
        let before = try await runtime.estimateTask(.chat, model:model.id, kvBits:.q8, contextWindow:8192)
        guard before.modelReady == false, before.engine == "mlx", before.kvBits == 8,
              before.downloadBytes == memory.downloadBytes, before.context == 8192 else {
            throw MicaError("Missing pre-download plan")
        }
        do {
            _ = try await runtime.importLocal(gguf, approved:false)
            throw MicaError("Unexpected import")
        } catch let error as MicaError where error.code == .forbidden {}
        let name = try await runtime.importLocal(gguf, approved:true)
        let prompt = [ChatMessage(.system,"Be brief."),
                      ChatMessage(.user,String(repeating:"An older message. ",count:350)),
                      ChatMessage(.assistant,"Understood."),
                      ChatMessage(.user,"What is 6 times 7?")]
        let opts = ChatOptions(model:name, maxTokens:40, temperature:0, kvBits:.q8,
                               contextWindow:512, overflow:.compact)
        let p = try await runtime.estimate(prompt, options:opts)
        guard p.contextChecked == true, p.engine == "llama.cpp", p.compactedTurns == 1, p.kvBits == 8,
              p.context == 512, p.action == "run" else { throw MicaError("Wrong GGUF estimate") }
        var answers = 0
        var streamed = ""
        var telemetry = [RuntimeDiagnostics]()
        runtime.onDiagnostics = { _, value in telemetry.append(value) }
        for try await packet in try await runtime.chat(prompt, options:opts) {
            if packet.event == .delta { streamed += packet.text ?? "" }
            if packet.event == .done {
                guard packet.text == streamed, !streamed.isEmpty, packet.kvBits == 8, packet.bits == 4,
                      packet.compacted == true, p.promptTokens == packet.promptTokens,
                      packet.diagnostics?.engine == "llama.cpp",
                      packet.diagnostics?.firstTextMs != nil, packet.diagnostics?.tokensPerSecond != nil,
                      packet.diagnostics?.sampledPeakBytes != nil else {
                    throw MicaError("Incomplete GGUF reply or diagnostics")
                }
                answers += 1
            }
        }
        guard answers == 1, telemetry.first?.context == 512 else { throw MicaError("Missing diagnostics callback") }
        let idle = try await runtime.releaseIdle()
        guard idle.workers == 0, idle.lastReleaseMs != nil else { throw MicaError("Worker still loaded") }
        print("PASS packaged Swift import, preflight, exact compaction, streaming, timings and release")
        if info.state.foundationStatus == "ready" {
            let system = "apple-foundation"
            let bg = try await runtime.estimate(prompt, options:.init(model:system,background:true))
            let saved = try await runtime.estimateTask(.chat,model:system,persistent:true)
            guard bg.action == "reject", saved.action == "reject" else { throw MicaError("System replay was offered") }
            let question = [ChatMessage(.user,"Give me two words about the moon.")]
            let selected = ChatOptions(model:system,maxTokens:48,temperature:0)
            for try await packet in try await runtime.chat(question,options:selected) where packet.event == .done {
                guard packet.engine == "foundation", packet.kvBits == 0,
                      packet.diagnostics?.rateScope == "endToEnd" else { throw MicaError("Invalid system packet") }
                answers += 1
            }
            guard answers == 2 else { throw MicaError("No on-device answer") }
            _ = try await runtime.releaseIdle()
            print("PASS on-device Apple live chat and non-replayable job guard")
        }
        try await runtime.removeModel(name,approved:true)
        guard FileManager.default.fileExists(atPath:gguf.path),
              !FileManager.default.fileExists(atPath:temp.appendingPathComponent("models/"+name).path),
              !FileManager.default.fileExists(atPath:temp.appendingPathComponent("imports/"+name+".json").path)
        else { throw MicaError("Import ownership mismatch") }
        print("PASS source preservation and private copy removal")
    }
}
