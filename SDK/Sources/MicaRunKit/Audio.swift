import Foundation

public struct VoiceOption: Decodable, Sendable {
    public let model, id, name: String
    public let language: String?
}

extension MicaRuntime {
    /// Saves parameters only, privately. This never opts the voice into HTTP sharing.
    public func saveVoice(_ name: String, options: SpeechOptions, approved: Bool) async throws -> String {
        try await require("voicePresets")
        guard !options.voice.hasPrefix("preset_") else { throw MicaError("请先选择原始声音。") }
        let packet = try await result("saveVoice", ["name":name, "args":try options.arguments(), "approved":approved])
        guard let id = packet.result, id.hasPrefix("preset_") else { throw MicaError("未能保存音色。") }
        return id
    }

    public func removeVoice(_ id: String, approved: Bool) async throws {
        try await require("voicePresets")
        _ = try await result("removeVoice", ["preset":id, "approved":approved])
    }

    public func voices() async throws -> [VoiceOption] {
        try await require("voices")
        guard let choices = try await result("voices").voices else { throw MicaError("未收到音色列表。") }
        return choices
    }

    /// PCM input can cross an explicit ASR grant. Host filesystem paths never do.
    /// Samples are mono, signed Int16 little-endian, 16 kHz, at most five minutes.
    public func transcribe(pcm16k pcm: Data, language: String = "auto",
                           model: String = "whisper-base", background: Bool = false,
                           precision: Precision = .auto) async throws -> Packet {
        try await withUpload(pcm) { id in
            try await result("asr", ["args":["model":model, "language":language, "upload":id,
                                             "precision":precision.json],
                                      "background":background])
        }
    }

    func withUpload<T>(_ pcm: Data, use: @MainActor (String) async throws -> T) async throws -> T {
        try await require("pcm16")
        guard !pcm.isEmpty, pcm.count <= 32000 * 300, pcm.count.isMultiple(of: 2) else {
            throw MicaError("请传入不超过 5 分钟的 16 kHz 单声道 PCM。", code: .invalidRequest)
        }
        let id = UUID().uuidString
        do {
            _ = try await result("beginAudio", ["upload": id, "bytes": pcm.count])
            let size = 192 * 1024
            for offset in stride(from: 0, to: pcm.count, by: size) {
                try Task.checkCancellation()
                let start = pcm.startIndex + offset
                let chunk = pcm[start..<min(start + size, pcm.endIndex)]
                _ = try await result("appendAudio", ["upload":id, "offset":offset, "data":chunk.base64EncodedString()])
            }
            return try await use(id)
        } catch {
            // A cancelled Task cannot await another request. Abort only its own upload.
            try? send(["op":"discardAudio", "id":UUID().uuidString, "upload":id])
            throw error
        }
    }
}
