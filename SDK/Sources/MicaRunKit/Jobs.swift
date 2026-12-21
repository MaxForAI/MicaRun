import Foundation

/// An invited application creates this once and keeps it in its own Keychain.
/// The key only works with a new, valid jobs grant for the same client label.
/// Never send it over the network, store it in a shared folder or log it.
public struct JobKey: Codable, Sendable, CustomStringConvertible, CustomDebugStringConvertible {
    let value: String
    public init() {
        var random = SystemRandomNumberGenerator()
        value = (0..<32).map { _ in String(format: "%02x", UInt8.random(in: .min ... .max, using: &random)) }.joined()
    }
    public var description: String { "MicaRun job key (private)" }
    public var debugDescription: String { description }
}

public struct SavedJob: Decodable, Sendable, Identifiable {
    public let id, kind, model, status: String
    public let error, cursorUnit, contentType: String?
    public let cursor, total, size, attempt: Int?
    public let createdAt, updatedAt, expiresAt: Int
    enum CodingKeys: String, CodingKey {
        case id, kind, model, status, error, cursor, total, size, attempt
        case cursorUnit = "cursor_unit", contentType = "content_type"
        case createdAt = "created_at", updatedAt = "updated_at", expiresAt = "expires_at"
    }
}

public enum JobAction: String, Sendable { case get, pause, resume, cancel }

extension MicaRuntime {
    /// Opt in once per connection. A private owner uses its own data directory
    /// and client label. Guests also need a .jobs scope and their private key.
    public func openJobs(key: JobKey? = nil) async throws {
        try await require("jobs")
        var fields = [String:Any]()
        if let key { fields["key"] = key.value }
        _ = try await result("openJobs", fields)
    }

    public func jobs() async throws -> [SavedJob] {
        guard let list = try await result("jobs").jobs else { throw MicaError("无法读取持久作业。") }
        return list
    }

    private func enqueue(_ kind: String, args: [String:Any], approved: Bool) async throws -> SavedJob {
        guard let item = try await result("enqueue", ["kind":kind, "args":args, "approved":approved]).job else {
            throw MicaError("作业未入队。")
        }
        return item
    }

    /// Saved jobs use background scheduling. Live first-packet deadlines do not apply.
    public func enqueueChat(_ messages: [ChatMessage], options: ChatOptions = .init(),
                            approved: Bool) async throws -> SavedJob {
        try await enqueue("chat", args: options.arguments(messages), approved: approved)
    }

    public func enqueueSpeech(_ text: String, options: SpeechOptions = .init(),
                              approved: Bool) async throws -> SavedJob {
        try await enqueue("tts", args:["text":text, "model":options.model, "rate":options.rate,
                                       "voice":options.voice, "instructions":options.instructions], approved:approved)
    }

    public func enqueueTranscription(pcm16k pcm: Data, language: String = "auto",
                                     model: String = "whisper-base", approved: Bool) async throws -> SavedJob {
        guard approved else { throw MicaError("请先授权保存音频和转写进度。", code: .forbidden) }
        return try await withUpload(pcm) { id in
            try await enqueue("asr", args:["upload":id, "model":model, "language":language], approved:true)
        }
    }

    /// Pause acknowledges the request. Wait for status == "paused" before resuming.
    public func job(_ id: String, action: JobAction = .get) async throws -> SavedJob {
        guard let item = try await result("job", ["target":id, "action":action.rawValue]).job else {
            throw MicaError("无法读取作业状态。")
        }
        return item
    }

    public func deleteJob(_ id: String) async throws {
        _ = try await result("job", ["target":id, "action":"delete"])
    }

    /// JSON for chat and transcription, WAV for speech. The caller can stream
    /// to a file without exposing or modifying the runtime's own result file.
    public func readJob(_ id: String, consume: (Data) throws -> Void) async throws {
        guard !readingJob else { throw MicaError("请先完成当前结果的读取。", code: .busy) }
        readingJob = true
        defer {
            readingJob = false
            try? send(["op":"closeJob", "id":UUID().uuidString])
        }
        var offset = 0, expected: Int?
        repeat {
            let part = try await result("readJob", ["target":id, "offset":offset])
            guard let bytes = part.chunk, !bytes.isEmpty, let total = part.total,
                  expected == nil || total == expected, part.offset == offset, bytes.count <= total - offset else {
                throw MicaError("作业结果分片不连续。", code: .integrity)
            }
            expected = total
            try Task.checkCancellation()
            try consume(bytes)
            offset += bytes.count
        } while offset != expected
    }
}
