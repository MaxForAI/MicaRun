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
    private var silenced: UUID?
    public private(set) var current: UUID?

    public init(_ runtime: MicaRuntime) { self.runtime = runtime }

    /// Stop synthesis while allowing text generation to finish.
    public func silence() {
        silenced = current
        speechWork?.cancel()
        speechWork = nil
    }

    public func interrupt() {
        current = nil
        silence()
        work?.cancel()
        work = nil
    }

    deinit { work?.cancel(); speechWork?.cancel() }

    /// For voice input, supply prior messages and an audio file. The returned transcript
    /// is appended as the user turn. For text, include the final user message in messages.
    @discardableResult public func start(_ messages: [ChatMessage], audio: URL? = nil, language: String = "auto",
                                         recognizer: String = "whisper-base", chat: ChatOptions = .init(),
                                         speech: SpeechOptions? = nil,
                                         receive: @escaping @MainActor (UUID, TurnEvent) -> Void) -> UUID {
        interrupt()
        let id = UUID()
        current = id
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
                            for try await p in packets where p.event == .audio {
                                try Task.checkCancellation()
                                guard let pcm = p.pcm, !pcm.isEmpty, pcm.count % 2 == 0, p.offset == frames,
                                      let rate = p.rate, (8000...96000).contains(rate) else {
                                    throw MicaError("语音片段不完整。")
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
                    let stream = try await runtime.chat(context, options: chat)
                    for try await packet in stream {
                        try Task.checkCancellation()
                        notify(.chat(packet))
                        if shouldSpeak, self?.silenced != id, packet.event == .delta, let delta = packet.text {
                            for line in splitter.push(delta) { queue.yield(line) }
                        }
                    }
                    try Task.checkCancellation()
                    for line in splitter.push("", final: true) { queue.yield(line) }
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
            if self?.current == id { self?.current = nil; self?.work = nil }
        }
        return id
    }
}
