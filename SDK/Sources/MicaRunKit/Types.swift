import Foundation

public struct ChatMessage: Sendable, Equatable {
    public enum Role: String, Sendable { case system, user, assistant }
    public let role: Role
    public let content: String
    public init(_ role: Role, _ text: String) { self.role = role; content = text }
    var json: [String: String] { ["role": role.rawValue, "content": content] }
}

public enum Precision: Sendable, Equatable {
    case auto, source, saved, bits(Int)
    var json: Any {
        switch self {
        case .auto: return "auto"
        case .source: return "source"
        case .saved: return "saved"
        case .bits(let bits): return bits
        }
    }
}

/// SSD can retain sensitive tensors in the owner's private library for up to 24 hours.
public enum PrefixCache: String, Sendable {
    case off, memory, ssd
    /// Explicit disk opt-in. Persist only a repeated, costly input prefix.
    case adaptiveSSD = "adaptive-ssd"
}

public struct CacheUsage: Decodable, Sendable {
    public let bytes, count, limit, lifetimeSeconds, maxEntryBytes: Int
}

public struct ChatOptions: Sendable {
    public var model: String
    public var precision: Precision
    public var maxTokens: Int
    public var temperature: Double
    public var background: Bool
    /// From submission to first nonempty visible text, including queue and load.
    public var firstTextTimeout: TimeInterval?
    public var cache: PrefixCache
    public init(model: String = "auto", precision: Precision = .auto, maxTokens: Int = 256,
                temperature: Double = 0.4, background: Bool = false, firstTextTimeout: TimeInterval? = nil,
                cache: PrefixCache = .memory) {
        self.model = model
        self.precision = precision
        self.maxTokens = maxTokens
        self.temperature = temperature
        self.background = background
        self.firstTextTimeout = firstTextTimeout
        self.cache = cache
    }

    func arguments(_ messages: [ChatMessage]) -> [String: Any] {
        ["model": model, "precision": precision.json, "maxTokens": maxTokens,
         "temperature": temperature, "messages": messages.map(\.json), "cache": cache.rawValue]
    }
}

public struct SpeechOptions: Sendable {
    public var model: String
    public var voice: String
    public var rate: Int
    public var instructions: String
    public var lightweight: Bool
    /// Seconds from submission to the first packet, including queue time. Nil allows a slow cold start.
    public var firstAudioTimeout: TimeInterval?
    public init(model: String = "macos-speech", voice: String = "auto", rate: Int = 190,
                instructions: String = "", firstAudioTimeout: TimeInterval? = nil, lightweight: Bool = false) {
        self.model = model
        self.voice = voice
        self.rate = rate
        self.instructions = instructions
        self.lightweight = lightweight
        self.firstAudioTimeout = firstAudioTimeout
    }

    func arguments(_ text: String? = nil) throws -> [String:Any] {
        var fields: [String:Any] = ["model":model, "voice":voice]
        if let text { fields["text"] = text }
        if voice.hasPrefix("preset_") {
            guard rate == 190, instructions.isEmpty, !lightweight else {
                throw MicaError("使用预设音色时不能覆盖音色参数。", code:.invalidRequest)
            }
        } else {
            fields["rate"] = rate
            fields["instructions"] = instructions
            if lightweight { fields["lightweight"] = true }
        }
        return fields
    }
}

public struct LocalModel: Decodable, Sendable, Identifiable {
    public let id, title, kind: String
    public let bits: [Int]
    public let context: Int
    public let bundled: Bool
    public let estimatedBytes: Int
}

public struct ClientUsage: Decodable, Sendable {
    public let name: String
    public let active, queued, reserved: Int
}

public struct RuntimeState: Decodable, Sendable {
    public let workers, tasks, idle, cap, bits: Int
    public let warm, pressure: String
    /// Optional status for the observed resident chat model. No prompts or layer data.
    public let calibration: String?
    public let footprint, available, active: Int?
    public let clients: [ClientUsage]?
}

public struct RuntimeInfo: Decodable, Sendable {
    public let version: String
    public let capabilities: [String]
    public let models: [LocalModel]
    public let state: RuntimeState
    public let `protocol`: Int
    public let profile: String?
    public let shared: Bool?
    /// Unix seconds. A new invitation and the same JobKey reopen a guest's paused shelf.
    public let leaseExpiresAt: Int?
    /// True when connected to the previous service while another app was using it.
    public let rejoined: Bool?
    public let features: [String]?

    /// Capability is scoped to this client. Features are additive within v1.
    public func supports(_ operation: String) -> Bool {
        capabilities.contains(operation) || features?.contains(operation) == true
    }
}

public enum TaskKind: String, Sendable { case chat, asr, tts, video, generate }
public enum VideoProfile: String, Sendable { case quick, standard, wide, native }

public struct Estimate: Codable, Sendable {
    public let action, model, reason: String
    public let bytes, bits, level: Int
    public let contextChecked: Bool?
    public let context, promptTokens, maxOutputTokens, kvBytes: Int?
    public let kind, code, resumeUnit: String?
    public let supported, modelReady, persistent: Bool?
    public let diskRequiredBytes, peakStageBytes, inputLimitBytes: Int?
    public let jobLimitChecked, keyJobLimitChecked: Bool?
}

public struct Invitation: Codable, Sendable, CustomStringConvertible, CustomDebugStringConvertible {
    // Do not log or save the capability. One successful connection consumes it.
    let path, token: String
    public let name: String
    public var description: String { "MicaRun invitation for \(name) (private)" }
    public var debugDescription: String { description }
}

public enum Scope: String, Sendable { case chat, asr, tts, observe, jobs }

public struct RuntimeTask: Decodable, Sendable, Identifiable {
    public let id, kind, stage: String
    public let background, running: Bool
}

/// Times relative to submission or durations in milliseconds. Fields can
/// overlap, particularly synthesis during decode and model imports during verification.
public struct RuntimeDiagnostics: Codable, Sendable {
    public let outcome: String
    public let totalMs: Double
    public let cold: Bool?
    public let queueMs, verifyMs, loadMs, tokenizeMs, prefillMs, decodeMs: Double?
    public let firstTextMs, firstAudioMs, diskReadMs, diskWriteMs: Double?
    public let setupMs, importsMs, weightsMs, conversionMs, generationMs, preparationMs: Double?
    public let beforeGenerateMs, retryAfterMs: Double?
    public let resumes, retries: Int?
    public let retryReason: String?
}

public struct BatchReply: Codable, Sendable {
    public let index, tokens, promptTokens: Int
    public let text, finish: String
}

public struct Packet: Decodable, Sendable {
    public let batchResults: [BatchReply]?
    public enum Kind: String, Decodable, Sendable {
        case queued, started, stage, delta, audio, done, failed, cancelled, ready, state
    }
    public let event: Kind
    public let id, kind, model, label, text, voice, message, finish, choice: String?
    public let waitMs, visibleMs, elapsedMs, tokens, promptTokens, bits, precisionLevel: Int?
    public let context, maxOutputTokens: Int?
    public let activeBytes, peakBytes, cachedTokens, reusedTokens, resumed, cursor: Int?
    public let cacheSource: String?
    public let prefixTokens, savedPrefixTokens, prefixBytes: Int?
    public let diskReadMs, diskWriteMs: Double?
    public let diskSaved: Bool?
    public let diskDecision: String?
    public let cache: CacheUsage?
    public let diagnostics: RuntimeDiagnostics?
    public let cold, deferred, keptWorker, accepted: Bool?
    public let tps, duration: Double?
    /// Little-endian mono signed 16-bit PCM. Offset is expressed in frames.
    public let pcm: Data?
    public let rate, offset: Int?
    public let state: RuntimeState?
    public let plan: Estimate?
    public let invitation: Invitation?
    public let endpoint: LocalEndpoint?
    public let precisionInfo: PrecisionInfo?
    public let percent: Int?
    public let tasks: [RuntimeTask]?
    public let code, result: String?
    public let models: [LocalModel]?
    public let catalog: [CatalogModel]?
    public let recommendation: ModelRecommendation?
    public let sample: DeviceSample?
    public let assessmentProgress: AssessmentProgress?
    public let assessment: ModelAssessment?
    public let progress: TransferProgress?
    public let voices: [VoiceOption]?
    public let loadMs, verifyMs: Int?
    public let job: SavedJob?
    public let jobs: [SavedJob]?
    public let chunk: Data?
    public let total: Int?
}

public struct MicaError: LocalizedError, Sendable {
    public enum Code: String, Sendable {
        case startup, disconnected, incompatible, unsupported, invalidRequest, forbidden
        case unavailable, timeout, busy, integrity, transfer, insufficientSpace, contextLength, runtime
    }
    public let code: Code
    public let message: String
    public let diagnostics: RuntimeDiagnostics?
    public let promptTokens, context, maxOutputTokens: Int?
    public var errorDescription: String? { message }
    public init(_ message: String, code: Code = .runtime) {
        self.message = message; self.code = code
        diagnostics = nil
        promptTokens = nil; context = nil; maxOutputTokens = nil
    }
    init(_ packet: Packet, fallback: Code) {
        diagnostics = packet.diagnostics
        message = packet.message ?? "本地运行请求失败。"
        code = packet.code.flatMap(Code.init) ?? fallback
        promptTokens = packet.promptTokens
        context = packet.context
        maxOutputTokens = packet.maxOutputTokens
    }
}
