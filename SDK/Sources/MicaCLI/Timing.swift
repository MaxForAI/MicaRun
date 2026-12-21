import Foundation
import MicaRunKit

/// Measure at the receiving side of the public SDK, through the first playable PCM.
/// No sound device, microphone, profile or third-party service is involved.
@MainActor enum Timing {
    private static func now() -> Double { ProcessInfo.processInfo.systemUptime }

    private static func one(_ owner: MicaRuntime, language: String, query: String,
                            round: Int, model: String, cold: Bool) async throws -> [String: Any] {
        if cold {
            let state = try await owner.releaseIdle()
            guard state.workers == 0 else { throw MicaError("其他任务仍在运行，无法测试冷启动。") }
        }
        let turn = Conversation(owner)
        defer { turn.interrupt() }
        let start = now()
        var text: Int?, speech: Int?, elapsed: Int?, answer: Packet?, failure: String?
        let withVoice = owner.info?.supports("tts") == true
        var frames = 0
        turn.start([ChatMessage(.user, query)],
                   chat: .init(model: model, maxTokens: 40, temperature: 0), speech: withVoice ? .init() : nil, totalTimeout: 95) { _, item in
            let ms = Int(((now() - start)*1000).rounded())
            switch item {
            case .chat(let p):
                if p.event == .delta && text == nil { text = ms }
                if p.event == .done { answer = p }
            case .audio(_, let p):
                if speech == nil { speech = ms }
                frames += (p.pcm?.count ?? 0) / 2
            case .completed: elapsed = ms
            case .speechUnavailable(let reason), .failed(let reason): failure = reason
            default: break
            }
        }
        while turn.current != nil && now() - start < 100 {
            try await Task.sleep(nanoseconds: 8_000_000)
        }
        let encode: (RuntimeDiagnostics) throws -> Any = { timing in
            try JSONSerialization.jsonObject(with:JSONEncoder().encode(timing))
        }
        if let failure {
            var report: [String:Any] = ["language":language, "round":round, "cold":cold,
                "outcome":failure.contains("超时") ? "timeout" : "failed",
                "totalMs":Int(((now()-start)*1000).rounded())]
            if let timing = turn.chatDiagnostics { report["chat"] = try encode(timing) }
            report["speech"] = try turn.speechDiagnostics.map(encode)
            return report
        }
        guard let packet = answer, let elapsed, let text, let actual = packet.model, let sentence = turn.firstSentenceMs,
              let bits = packet.bits, packet.cold == cold, !withVoice || (frames > 0 && text <= (speech ?? -1)) else {
            throw MicaError("未收到完整的文字与音频，或模型状态发生了变化。")
        }
        let state = try await owner.status()
        var result: [String:Any] = ["language": language, "round": round, "cold": cold, "model": actual, "bits": bits,
                "firstTextMs":text, "firstSentenceMs":sentence, "totalMs":elapsed, "frames":frames,
                "workerBytes": state.footprint ?? 0, "tokens": packet.tokens ?? 0, "tps": packet.tps ?? 0]
        if let measured = packet.verifyMs { result["verifyMs"] = measured }
        if let measured = packet.loadMs { result["loadMs"] = measured }
        result["outcome"] = "done"
        if let timing = turn.chatDiagnostics { result["chat"] = try encode(timing) }
        result["speech"] = try turn.speechDiagnostics.map(encode)
        if let speech { result["firstAudioMs"] = speech }
        return result
    }

    static func run(_ kit: MicaRuntime, model: String, startup: Int) async throws {
        let prompts = [("zh", "只说一句中文的早上好。"), ("en", "Say good morning in English.")]
        var runs = [[String: Any]]()
        for round in 1...3 {
            for (lang, query) in prompts {
                for cold in [true, false] {
                    do {
                        runs.append(try await one(kit, language: lang, query: query, round: round,
                                                 model: model, cold: cold))
                    } catch is CancellationError { throw CancellationError() }
                    catch {
                        runs.append(["language":lang,"round":round,"cold":cold,
                                     "outcome":(error as? MicaError)?.code == .timeout ? "timeout" : "failed"])
                    }
                }
            }
        }
        let state = try await kit.releaseIdle()
        guard state.workers == 0 else { throw MicaError("仍有任务运行。") }
        let counts = Dictionary(grouping:runs) { ($0["outcome"] as? String) ?? "failed" }.mapValues(\.count)
        let report: [String: Any] = ["version": kit.info?.version ?? "", "samples": runs, "counts": counts, "startupMs":startup,
                                     "workersAfterRelease": state.workers, "budgetBytes": state.cap]
        let data = try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys])
        FileHandle.standardOutput.write(data + Data([10]))
        guard counts["done"] == runs.count else { throw MicaError("部分轮次未完成，请检查各轮状态。") }
    }
}
