import Foundation

/// Real SDK clients. The foreground application requests speech from its
/// generated text. Captures PCM arrival, never opens a playback device.
@main enum InteractiveCheck {
    struct Sample: Encodable {
        let model, lang: String
        let round, firstTextMs, firstSentenceMs, firstAudioMs, firstPCMBytes, pcmBytes, cursor: Int
        let backgroundTokens, reusedTokens, waitMs: Int
        let sameText, overlap, warmText: Bool
    }

    static func now() -> Double { ProcessInfo.processInfo.systemUptime }

    @MainActor static func sample(_ host: MicaRuntime, _ peer: MicaRuntime, _ batch: [ChatMessage],
                                  _ options: ChatOptions, _ reference: String,
                                  _ lang: String, _ trial: Int) async throws -> Sample {
        let turn = Conversation(host)
        let request = lang == "zh" ? "请只用一句话说早上好。" : "Say good morning in one sentence."
        var first: Double?, start: Double?, audio: Double?, backgroundEnd: Double?
        var wait = 0, bytes = 0, initialBytes = 0, cursor = 0, saved = 0, tokens = 0
        var done = false, warm = false
        var text = "", failure = ""
        for try await p in try await peer.chat(batch, options:options) {
            if p.deferred == true { cursor = p.cursor ?? 0 }
            if p.event == .done {
                backgroundEnd = now()
                saved = p.reusedTokens ?? 0
                tokens = p.tokens ?? 0
                guard p.text == reference && p.text == text else { throw MicaError("Background diverged") }
            }
            guard p.event == .delta else { continue }
            text += p.text ?? ""
            guard start == nil, text.count >= 12 else { continue }
            start = now()
            turn.start([.init(.user,request)], chat:.init(model:options.model, maxTokens:48, temperature:0,
                       firstTextTimeout:45), speech:.init(firstAudioTimeout:30), totalTimeout:60) { _,event in
                switch event {
                case .chat(let packet):
                    if packet.event == .delta && first == nil { first = now() }
                    if packet.event == .done { warm = packet.cold == false; wait = packet.waitMs ?? 0 }
                case .audio(_, let packet):
                    if audio == nil { audio = now(); initialBytes = packet.pcm?.count ?? 0 }
                    bytes += packet.pcm?.count ?? 0
                case .failed(let error), .speechUnavailable(let error): failure = error
                case .completed: done = true
                default: break
                }
            }
        }
        while turn.current != nil { try await Task.sleep(nanoseconds:5_000_000) }
        guard failure.isEmpty, done, let start, let first, let audio, let sentence = turn.firstSentenceMs,
              let backgroundEnd, cursor > 0, bytes > 0, tokens > cursor, warm, saved > 0 else {
            throw MicaError("Missing handoff/response: \(failure), cursor \(cursor), cache \(saved), bytes \(bytes)")
        }
        let ms = { (end: Double) in Int(((end - start) * 1000).rounded()) }
        return Sample(model:options.model, lang:lang, round:trial, firstTextMs:ms(first), firstSentenceMs:sentence,
                      firstAudioMs:ms(audio), firstPCMBytes:initialBytes, pcmBytes:bytes, cursor:cursor,
                      backgroundTokens:tokens, reusedTokens:saved, waitMs:wait, sameText:true,
                      overlap:audio < backgroundEnd, warmText:warm)
    }

    @MainActor static func main() async {
        do {
            let args = CommandLine.arguments
            guard args.count == 4 else { throw MicaError("Usage: check ENGINE MODEL_FOLDER OUTPUT") }
            let source = URL(fileURLWithPath:args[2]).standardizedFileURL
            let model = source.lastPathComponent
            let data = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            defer { try? FileManager.default.removeItem(at:data) }
            let host = try MicaRuntime(engine:URL(fileURLWithPath:args[1]),data:data,client:"foreground",
                                       sharing:.whileConnected)
            defer { host.close() }
            for try await _ in try await host.reuse(model,from:source) {}
            let peer = try MicaRuntime(invitation:try await host.invite(name:"writer",scopes:[.chat],seconds:500))
            defer { peer.close() }
            let batch = [ChatMessage(.user,"Write a detailed 2000-word sea adventure story in ten chapters, with dialogue. Begin with the storm.")]
            let options = ChatOptions(model:model,maxTokens:384,temperature:0,background:true)
            var reference = ""
            for try await p in try await peer.chat(batch,options:options) where p.event == .done {
                reference = p.text ?? ""
            }
            guard reference.count > 120 else { throw MicaError("Background was too short") }
            var values = [Sample]()
            for trial in 1...3 {
                for lang in ["zh", "en"] {
                    let result = try await sample(host,peer,batch,options,reference,lang,trial)
                    values.append(result)
                    print(result)
                }
            }
            guard try await host.releaseIdle().workers == 0 else { throw MicaError("Unreleased workers") }
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.prettyPrinted,.sortedKeys]
            try encoder.encode(values).write(to:URL(fileURLWithPath:args[3]),options:.atomic)
            print("PASS six foreground turns, received PCM, background text identical, all workers released")
        } catch {
            FileHandle.standardError.write(Data((error.localizedDescription+"\n").utf8))
            exit(1)
        }
    }
}
