// On-device only. The parent owns admission, cancellation, idle exit and fallback.
import Foundation
import FoundationModels

private typealias Object = [String: Any]
private func emit(_ packet: Object) {
    guard var data = try? JSONSerialization.data(withJSONObject: packet) else { exit(2) }
    data.append(10)
    FileHandle.standardOutput.write(data)
}

private func elapsed(_ start: TimeInterval) -> Int {
    Int((ProcessInfo.processInfo.systemUptime - start) * 1000)
}

@available(macOS 26.0, *)
private func availability() -> Object {
    let model = SystemLanguageModel.default
    let status: String
    switch model.availability {
    case .available: status = "ready"
    case .unavailable(let reason):
        switch reason {
        case .appleIntelligenceNotEnabled: status = "disabled"
        case .modelNotReady: status = "notReady"
        case .deviceNotEligible: status = "notEligible"
        @unknown default: status = "unavailable"
        }
    @unknown default: status = "unavailable"
    }
    let languages = ["zh", "en", "ja", "ko"].filter {
        model.supportsLocale(Locale(identifier:$0 == "zh" ? "zh-Hans" : $0))
    }
    return ["status":status, "context":model.contextSize, "languages":languages]
}

@available(macOS 26.0, *)
private func count(_ text: String) async throws -> Int {
    if #available(macOS 26.4, *) {
        return try await SystemLanguageModel.default.tokenCount(for: Prompt(text))
    }
    // Older systems have no public token counter. Mark counts as estimates.
    return max(1, text.utf8.count / 2)
}

@available(macOS 26.0, *)
private func answer(_ request: Object, measure: Bool) async throws {
    let start = ProcessInfo.processInfo.systemUptime
    let model = SystemLanguageModel.default
    guard model.isAvailable, let messages = request["messages"] as? [[String:String]],
          let last = messages.last, last["role"]=="user", let input = last["content"] else {
        emit(["event":"rejected","reason":"template","message":"系统模型暂不可用，或最后一条消息不是用户输入。"])
        return
    }
    let instructions = messages.filter { $0["role"] == "system" }.compactMap { $0["content"] }.joined(separator:"\n\n")
    let history = messages.dropLast().filter { $0["role"] != "system" }
    // Never turn untrusted assistant history into privileged instructions.
    // The system model cannot replay externally unsigned assistant transcript entries.
    var prompt = input
    if !history.isEmpty {
        let data = try JSONSerialization.data(withJSONObject: Array(history), options: [.sortedKeys])
        prompt = "Previous conversation (JSON)\n" + String(decoding: data, as: UTF8.self) + "\nCurrent user message\n" + input
    }
    let maximum = request["maxTokens"] as? Int ?? 512
    let context = min(model.contextSize,request["context"] as? Int ?? model.contextSize)
    let tokens = try await count(prompt) + (instructions.isEmpty ? 0 : count(instructions))
    var estimate = true
    if #available(macOS 26.4, *) { estimate = false }
    if measure {
        emit(["tokens":tokens,"estimated":estimate])
        return
    }
    if tokens + maximum > context {
        emit(["event":"rejected","reason":"context_length","context":context,"promptTokens":tokens,
              "maxOutputTokens":max(0,context-tokens),"message":"对话超过系统模型的可用上下文。"])
        return
    }
    let temperature = request["temperature"] as? Double ?? 0.4
    let options = GenerationOptions(samplingMode: temperature == 0 ? .greedy : nil,
                                    temperature: temperature == 0 ? nil : temperature,
                                    maximumResponseTokens:maximum)
    let session = LanguageModelSession(model:model, instructions:instructions.isEmpty ? nil : instructions)
    let tokenMs = elapsed(start)
    var first: Int?
    var output = ""
    var sequence = 0
    emit(["event":"prefill"])
    for try await snapshot in session.streamResponse(to:prompt, options:options) {
        let text = snapshot.content
        guard text.hasPrefix(output), text != output else { continue }
        first = first ?? elapsed(start)
        sequence += 1
        emit(["event":"piece","token":sequence,"text":String(text.dropFirst(output.count))])
        output = text
    }
    let duration = elapsed(start)
    guard let first else {
        emit(["event":"rejected","reason":"no_visible_output","message":"系统模型未生成可见答复。"])
        return
    }
    let generated = try await count(output)
    let decodeMs = max(0,duration-first)
    emit(["event":"done","activeBytes":0,"tokens":generated,"promptTokens":tokens,
          "estimatedTokens":estimate,"finish":generated >= maximum ? "length" : "stop",
          "tail":"","tokenizeMs":tokenMs,"firstMs":first,"decodeMs":decodeMs,
          "seconds":Double(duration)/1000,"tps":Double(generated)*1000/Double(max(1,duration)),"rateScope":"endToEnd",
          "context":context,"precisionLevel":0,"changes":0])
}

@main private struct FoundationWorker {
    static func main() async {
        guard #available(macOS 26.0, *) else { emit(["status":"unsupportedOS"]); return }
        let mode = CommandLine.arguments.dropFirst().first
        if mode == "--probe" { emit(availability()); return }
        let parent = getppid()
        DispatchQueue.global(qos:.utility).async {
            while getppid() == parent { usleep(300_000) }
            _exit(0)
        }
        let measure = mode == "--count"
        if !measure {
            guard mode == "--serve", readLine() == "verified", SystemLanguageModel.default.isAvailable else {
                emit(["event":"fatal","message":"Apple Intelligence 未就绪，请在系统设置中检查，或选择本地模型。"])
                return
            }
            emit(["event":"ready","device":"Apple Foundation Models","activeBytes":0])
        }
        while let line = readLine() {
            do {
                guard let req = try JSONSerialization.jsonObject(with: Data(line.utf8)) as? Object else { break }
                if req["messages"] != nil { try await answer(req,measure:measure) }
            } catch {
                emit(["event":"rejected","reason":"template","message":"系统模型无法完成此请求。请检查语言、上下文长度与系统模型状态。"])
            }
            if measure { break }
        }
    }
}
