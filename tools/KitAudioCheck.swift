import Foundation

/// Real SDK integration. All speech stays in memory and no speaker is opened.
@main enum AudioCheck {
    static func verify(_ value: Bool, _ message: String) throws {
        if !value { throw MicaError(message) }
    }

    @MainActor static func main() async throws {
        let args = CommandLine.arguments
        guard args.count == 3 else { throw MicaError("Usage: check ENGINE WHISPER_BASE_FOLDER") }
        let data = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: data) }
        let origin = URL(fileURLWithPath: args[2])
        let owner = try MicaRuntime(engine: URL(fileURLWithPath: args[1]), data: data, client: "test")
        defer { owner.close() }
        let info = try await owner.ready()
        let catalog = try await owner.catalog(existingModels: origin.deletingLastPathComponent())
        try verify(catalog.contains { $0.id == "whisper-base" && $0.reusable }, "Missing local source")
        let advice = try await owner.recommend(.asr, language: .en)
        try verify(advice.ready == nil && advice.suggested != nil, "Bad recommendation")
        try verify(info.supports("benchmark") && info.protocol == MicaRuntime.protocolVersion, "Wrong features")
        do {
            let stream = try await owner.download("whisper-base", approved: false)
            for try await _ in stream {}
            throw MicaError("Download did not require approval")
        } catch let error as MicaError where error.code == .forbidden {}
        var progress = 0
        for try await p in try await owner.reuse("whisper-base", from: origin) {
            if let update = p.progress { progress = update.received }
        }
        try verify(progress > 1000 && owner.models.contains { $0.id == "whisper-base" }, "Import did not finish")
        let grant = try await owner.invite(name: "speech", scopes: [.asr, .tts, .jobs], seconds: 180)
        let guest = try MicaRuntime(invitation: grant)
        defer { guest.close() }
        let active = try await guest.ready()
        try verify(active.supports("pcm16") && !active.supports("chat"), "Incorrect audio scopes")
        let voices = try await guest.voices()
        try verify(voices.contains { $0.id == "Samantha" } && voices.allSatisfy { $0.model == "macos-speech" },
                   "Missing standard voice choices")
        do {
            _ = try await guest.transcribe(origin)
            throw MicaError("Guest obtained host file access")
        } catch let error as MicaError where error.code == .forbidden {}
        let say = "Good morning. Welcome to the local speech recognition test. Can you hear me clearly today?"
        var pcm24 = Data()
        for try await p in try await guest.speak(say, options: .init(voice: "Samantha", firstAudioTimeout: 18))
            where p.event == .audio {
            try verify(p.offset == pcm24.count / 2 && p.rate == 24000, "PCM discontinuity")
            pcm24.append(p.pcm!)
        }
        // Known speech fixture only: decimate 24k to 16k and cross a chunk boundary.
        var pcm16 = Data()
        for index in 0..<(pcm24.count/3) {
            let offset = (index * 3 / 2) * 2
            pcm16.append(pcm24[offset..<(offset+2)])
        }
        while pcm16.count <= 192 * 1024 { pcm16.append(Data(count: 16000)) }
        let asr = try await guest.transcribe(pcm16k: pcm16, language: "en")
        try verify(asr.text?.lowercased().contains("morning") == true, "Unexpected ASR")
        print("PASS voices", voices.count, "multi-frame PCM bytes", pcm16.count, "recognized", asr.text ?? "")
        try await guest.openJobs(key: JobKey())
        let plan = try await guest.estimateTask(.asr, precision: .source, persistent: true, inputBytes: pcm16.count)
        try verify(plan.inputLimitBytes == 9_600_000 && plan.jobLimitChecked == true, "Incorrect PCM admission")
        let saved = try await guest.enqueueTranscription(pcm16k: pcm16, language: "en", precision: .source, approved: true)
        for _ in 0..<600 {
            let state = try await guest.job(saved.id)
            if state.status == "completed" {
                try verify(state.bits == plan.bits && state.phaseModel == plan.model, "ASR differed from estimate")
                break
            }
            try verify(!["failed", "cancelled", "paused"].contains(state.status), state.error ?? state.status)
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        var result = Data()
        try await guest.readJob(saved.id) { result.append($0) }
        let transcription = try JSONSerialization.jsonObject(with: result) as? [String:Any]
        try verify((transcription?["text"] as? String) == asr.text, "Saved ASR differs from live ASR")
        try await guest.deleteJob(saved.id)
        try verify(try await guest.jobs().isEmpty, "ASR artifact not removed")
        print("PASS guest ASR saved result matches live output, then removed")
        let prompt = [ChatMessage(.user, "只回答你好。")]
        do {
            for try await _ in try await owner.chat(prompt, options: .init(firstTextTimeout: 0.001)) {}
            throw MicaError("No text deadline")
        } catch let error as MicaError where error.code == .timeout {}
        let turn = Conversation(owner)
        var terminal = [String](), late = 0
        turn.start(prompt, speech: .init(), totalTimeout: 0.01) { _, event in
            if case .failed(let message) = event { terminal.append(message) }
            else if !terminal.isEmpty { late += 1 }
        }
        try await Task.sleep(nanoseconds: 400_000_000)
        try verify(terminal.count == 1 && terminal[0].contains("超时") && turn.current == nil, "No turn deadline")
        var ok = false
        turn.start(prompt, chat: .init(maxTokens: 48, temperature: 0, firstTextTimeout: 35),
                   totalTimeout: 45) { _, event in
            if case .completed = event { ok = true }
            if case .failed(let reason) = event { print("Turn failed", reason) }
        }
        while turn.current != nil { try await Task.sleep(nanoseconds: 10_000_000) }
        try verify(ok && turn.firstSentenceMs != nil && late == 0 && terminal.count == 1, "Late or missing text")
        try verify(try await owner.tasks().isEmpty, "Leaked task")
        try await owner.removeModel("whisper-base", approved: true)
        try verify(!owner.models.contains { $0.id == "whisper-base" }, "Inventory not updated")
        try verify(try await owner.releaseIdle().workers == 0, "Remaining workers")
        print("PASS text and total deadlines, next turn, model removal, zero workers")
    }
}
