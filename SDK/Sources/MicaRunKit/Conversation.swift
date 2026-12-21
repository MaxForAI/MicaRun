import Foundation

/// Segments incoming deltas without reading out decimal points as pauses.
struct Sentences {
    private(set) var buffer = ""
    mutating func push(_ delta: String, final: Bool = false) -> [String] {
        var out = [String]()
        func emit() {
            let clean = buffer.trimmingCharacters(in: .whitespacesAndNewlines)
            if !clean.isEmpty { out.append(clean) }
            buffer = ""
        }
        for c in delta {
            if c.isWhitespace && buffer.last == "." { emit() }
            buffer.append(c)
            if "。！？!?\n".contains(c) || (buffer.count >= 60 && "，,、 ".contains(c)) || buffer.count >= 220 {
                emit()
            }
        }
        if final { emit() }
        return out
    }
}

public enum TurnEvent: Sendable {
    case transcript(String)
    case chat(Packet)
    case audio(segment: Int, packet: Packet)
    /// End of synthesis for a segment. Wait for actual playback before saving it as heard.
    case segment(Int, String)
    case speechUnavailable(String)
    case completed
    case failed(String)
}

/// Coordinates one interaction, including optional file transcription and
/// pipelined speech. No microphone, persona, history, speaker or UI is required.
@MainActor public final class Conversation {
    private let runtime: MicaRuntime
    private var work: Task<Void, Never>?
    private var speechWork: Task<Void, Never>?
    private var deadline: Task<Void, Never>?
    private var preparation: Task<Void, Never>?
    public private(set) var firstSentenceMs: Int?
    public private(set) var firstAudioMs: Int?
    public private(set) var chatDiagnostics: RuntimeDiagnostics?
    public private(set) var speechDiagnostics: [RuntimeDiagnostics] = []
    private var silenced: UUID?
    public private(set) var current: UUID?

    /// Optionally prewarm on opening an interaction, before any text is typed.
    public init(_ runtime: MicaRuntime, prewarm: ChatOptions? = nil, prewarmSystemVoice: ModelLanguage? = nil) {
        self.runtime = runtime
        if prewarm != nil || prewarmSystemVoice != nil {
            preparation = Task { [runtime] in
                if let options = prewarm {
                    _ = try? await runtime.prepareChat(model:options.model,precision:options.precision)
                }
                if let language = prewarmSystemVoice, !Task.isCancelled {
                    _ = try? await runtime.prepareSpeech(language:language)
                }
            }
        }
    }

    /// Stop synthesis while allowing text generation to finish.
    public func silence() {
        silenced = current
        speechWork?.cancel()
        speechWork = nil
    }

    public func interrupt() {
        current = nil
        deadline?.cancel()
        deadline = nil
        silence()
        work?.cancel()
        work = nil
    }

    deinit { work?.cancel(); speechWork?.cancel(); deadline?.cancel(); preparation?.cancel() }

    /// For voice input, supply prior messages and an audio file. The returned transcript
    /// is appended as the user turn. For text, include the final user message in messages.
    @discardableResult public func start(_ messages: [ChatMessage], audio: URL? = nil, language: String = "auto",
                                         recognizer: String = "whisper-base", chat: ChatOptions = .init(),
                                         speech: SpeechOptions? = nil, totalTimeout: TimeInterval? = nil,
                                         receive: @escaping @MainActor (UUID, TurnEvent) -> Void) -> UUID {
        interrupt()
        let id = UUID()
        current = id
        firstSentenceMs = nil
        firstAudioMs = nil
        chatDiagnostics = nil
        speechDiagnostics.removeAll()
        let started = ProcessInfo.processInfo.systemUptime
        if let seconds = totalTimeout {
            deadline = Task { @MainActor [weak self] in
                let valid = seconds > 0 && seconds <= 3600
                if valid { try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000)) }
                guard !Task.isCancelled, let self, current == id else { return }
                interrupt()
                receive(id, .failed(valid ? "本轮等待超时，已取消剩余任务。" : "整轮等待时间应大于 0 且不超过 3600 秒。"))
            }
            guard seconds > 0 && seconds <= 3600 else { return id }
        }
        work = Task { @MainActor [weak self, runtime] in
            // An accessory app can be occluded while the user awaits a reply.
            // Limit the activity to foreground work. Do not inhibit display or system sleep.
            let activity = chat.background ? nil : ProcessInfo.processInfo.beginActivity(
                options: .userInitiatedAllowingIdleSystemSleep, reason: "Responding to a local conversation")
            defer { if let activity { ProcessInfo.processInfo.endActivity(activity) } }
            let notify: @MainActor (TurnEvent) -> Void = { [weak self] event in
                guard self?.current == id, !Task.isCancelled else { return }
                receive(id, event)
            }
            do {
                var context = messages
                if let audio {
                    let result = try await runtime.transcribe(audio, language: language, model: recognizer)
                    try Task.checkCancellation()
                    guard let text = result.text, !text.isEmpty else { throw MicaError("没有识别到语音。") }
                    notify(.transcript(text))
                    context.append(ChatMessage(.user, text))
                }
                // Mute can arrive while waiting for ASR, before the reader exists.
                try Task.checkCancellation()
                let shouldSpeak = self?.current == id && self?.silenced != id && speech != nil
                let (segments, queue) = AsyncStream<String>.makeStream()
                let reader = Task { @MainActor in
                    guard shouldSpeak, let speech else { return }
                    do {
                        var index = 0
                        for await sentence in segments {
                            try Task.checkCancellation()
                            let packets = try await runtime.speak(sentence, options: speech)
                            var frames = 0
                            for try await p in packets {
                                try Task.checkCancellation()
                                if let timing = p.diagnostics, self?.current == id {
                                    self?.speechDiagnostics.append(timing)
                                }
                                guard p.event == .audio else { continue }
                                guard let pcm = p.pcm, !pcm.isEmpty, pcm.count % 2 == 0, p.offset == frames,
                                      let rate = p.rate, (8000...96000).contains(rate) else {
                                    throw MicaError("语音片段不完整。")
                                }
                                if self?.current == id && self?.firstAudioMs == nil {
                                    self?.firstAudioMs = Int(((ProcessInfo.processInfo.systemUptime-started)*1000).rounded())
                                }
                                notify(.audio(segment: index, packet: p))
                                frames += pcm.count/2
                            }
                            try Task.checkCancellation()
                            guard frames > 0 else { throw MicaError("未收到语音数据。") }
                            notify(.segment(index, sentence))
                            index += 1
                        }
                    } catch is CancellationError {
                        return
                    } catch {
                        notify(.speechUnavailable(error.localizedDescription))
                    }
                }
                if self?.current == id { self?.speechWork = reader }
                defer {
                    queue.finish()
                    reader.cancel()
                    if self?.current == id { self?.speechWork = nil }
                }
                try await withTaskCancellationHandler {
                    var splitter = Sentences()
                    let accept: @MainActor (String) -> Void = { [weak self] sentence in
                        guard let self, current == id else { return }
                        if firstSentenceMs == nil {
                            firstSentenceMs = Int(((ProcessInfo.processInfo.systemUptime - started)*1000).rounded())
                        }
                        if shouldSpeak, silenced != id { queue.yield(sentence) }
                    }
                    let stream = try await runtime.chat(context, options: chat)
                    for try await packet in stream {
                        try Task.checkCancellation()
                        if let timing = packet.diagnostics, self?.current == id {
                            self?.chatDiagnostics = timing
                        }
                        notify(.chat(packet))
                        if packet.event == .delta, let delta = packet.text {
                            for line in splitter.push(delta) { accept(line) }
                        }
                    }
                    try Task.checkCancellation()
                    for line in splitter.push("", final: true) { accept(line) }
                    queue.finish()
                    await reader.value
                    try Task.checkCancellation()
                } onCancel: { reader.cancel() }
                notify(.completed)
            } catch is CancellationError {
                // The application already stopped its own player synchronously.
            } catch {
                notify(.failed(error.localizedDescription))
            }
            if self?.current == id {
                self?.deadline?.cancel()
                self?.deadline = nil
                self?.current = nil
                self?.work = nil
            }
        }
        return id
    }
}
