import Foundation

public enum ModelTask: String, Sendable { case chat, asr, tts }
public enum ModelLanguage: String, Sendable { case zh, en, ja, ko }
public struct StorageItem: Decodable, Sendable {
    public let model: String
    public let bytes: Int
}

public struct StorageReport: Decodable, Sendable {
    public let sizes: [String:Int]
    public let totalBytes, modelBytes, freeBytes, pendingBytes, limitMiB, expiresIn, skipped: Int
    public let transferActive, incomplete, budgetInvalid: Bool
    public let candidates: [StorageItem]
    public let ticket: String
    public let removedBytes: Int?
}

public enum ModelPurpose: String, Sendable { case all, general, writing, code, follow, instruction }

public struct ChatMemoryPlan: Decodable, Sendable {
    public let fit, engine: String
    public let context, maxContext, trainedContext, kvBits: Int
    public let kv8: Bool
    public let kvBytes: Int?
    public let bytes, downloadBytes, roomBytes: Int
}

public struct CatalogModel: Decodable, Identifiable, Sendable {
    public let id, title, kind, repository, revision: String
    public let license, publisher, specialty, architecture, upstream: String?
    public let context: Int?
    public let manualOnly, autoCandidate: Bool
    public let bits, bytes, estimatedBytes, partialBytes: Int
    public let installed, bundled, managed, fitsBudget, fitsDisk: Bool
    /// Name and size match the selected directory. Installation still verifies every digest.
    public let reusable: Bool
    public let memoryPlan: ChatMemoryPlan?
}

public struct ModelRecommendation: Decodable, Sendable {
    public let kind, language, purpose, reason, chip, pressure: String
    /// Usable locally. A separate suggestion is optional, never downloaded implicitly.
    public let ready, suggested: String?
    public let totalBytes, capBytes, diskBytes, reserveBytes: Int
    public let availableBytes: Int?
    /// Starter benchmark, not a speed prediction for the suggested model.
    public let measuredTps: Double?
    public let readyBits: Int?
    /// Observations for the exact ready model, revision, precision and requested language.
    public let evidence: LanguageEvidence?
}

public struct LanguageEvidence: Decodable, Sendable {
    public let tested, passed, errors: [String]
    public let score, peak: Int
    public let eligible: Bool
    public let firstMs, coldMs, tps: Double?
}

public struct AssessmentProgress: Decodable, Sendable {
    public let model, phase: String
    public let bits, completed, total: Int
    public let compare: Bool?
    public let weightBits, kvBits: Int?
    public let language, task: String?
}

public struct PrecisionComparison: Decodable, Sendable {
    public let context, sourceBits, time: Int
    /// Per-language results for source (if different), regular (KV16), and compact (KV8, if supported).
    public let profiles: [String: [String: LanguageEvidence]]
}

public struct ModelAssessment: Decodable, Sendable {
    public let model, revision: String
    public let bits, time: Int
    public let autoCandidate: Bool
    public let languages: [String: LanguageEvidence]
    public let comparison: PrecisionComparison?
}

public struct DeviceSample: Decodable, Sendable {
    public let tokens, ms, peak, time: Int
    public let tps: Double
}

public struct TransferProgress: Decodable, Sendable {
    public let received, total: Int
    public let resumable: Bool
}

/// Administrative calls are only available on the private initiating connection.
/// Obtain user consent for the exact model and size before passing approved=true.
extension MicaRuntime {
    /// Local owner only. The ticket covers specific paused downloads for three minutes.
    public func storageStatus() async throws -> StorageReport {
        try await libraryStorage("storageStatus", [:])
    }

    /// Zero disables the limit. Existing models and jobs are never removed.
    public func setStorageBudget(limitMiB: Int, approved: Bool) async throws -> StorageReport {
        try await libraryStorage("storageBudget", ["limitMiB":limitMiB, "approved":approved])
    }

    public func discardDownloads(_ models: [String], ticket: String, approved: Bool) async throws -> StorageReport {
        try await libraryStorage("storageClean", ["models":models, "ticket":ticket, "approved":approved])
    }

    private func libraryStorage(_ operation: String, _ packet: [String:Any]) async throws -> StorageReport {
        try await require(operation)
        guard let report = try await result(operation,packet).storage else {
            throw MicaError("无法读取本机存储清单。")
        }
        return report
    }

    func require(_ feature: String) async throws {
        let hello = try await ready()
        guard hello.supports(feature) else {
            throw MicaError("此版本或连接未提供 \(feature) 功能。", code: .unsupported)
        }
    }

    /// Copy and validate a trusted local GGUF file (all shards) or an MLX directory.
    /// Available only to the initiating application. Returns the installed model ID.
    public func importLocal(_ url: URL, approved: Bool) async throws -> String {
        try await require("importLocal")
        guard approved, url.isFileURL else { throw MicaError("请确认导入受信任的本机模型。", code:.forbidden) }
        let reply = try await result("importLocal", ["directory": url.standardizedFileURL.path, "approved":true])
        guard let name = reply.model, !name.isEmpty else { throw MicaError("未取得模型编号。") }
        return name
    }

    /// Optional read-only scan of the explicitly selected parent of model directories.
    public func catalog(existingModels: URL? = nil) async throws -> [CatalogModel] {
        try await require("catalog")
        var fields = [String: Any]()
        if let url = existingModels {
            guard url.isFileURL else { throw MicaError("请选择本机目录。", code: .invalidRequest) }
            fields["directory"] = url.standardizedFileURL.path
        }
        guard let rows = try await result("catalog", fields).catalog else { throw MicaError("无法读取模型目录。") }
        return rows
    }

    /// Reads hardware, live pressure and an optional earlier benchmark. Does not load weights.
    public func recommend(_ kind: ModelTask = .chat, language: ModelLanguage = .zh,
                          purpose: ModelPurpose = .all) async throws -> ModelRecommendation {
        try await require("recommend")
        guard let recommendation = try await result("recommend", [
            "kind": kind.rawValue, "language": language.rawValue, "purpose": purpose.rawValue
        ]).recommendation else { throw MicaError("无法生成推荐。") }
        return recommendation
    }

    /// Explicit opt-in. Uses the bundled model and a fixed, local probe, never the user's prompts.
    public func benchmark() async throws -> DeviceSample {
        try await require("benchmark")
        guard let value = try await result("benchmark").sample else { throw MicaError("未收到检测结果。") }
        return value
    }

    /// By default, run 20 short local checks. With compare, run 24 per profile
    /// (48 or 72 total). Persist scores and task IDs only. Enrollment is opt-in.
    public func evaluate(_ model: String, bits: Int? = nil, enroll: Bool = false,
                         compare: Bool = false, approved: Bool) async throws -> Stream {
        try await require("evaluate")
        var fields: [String:Any] = ["model":model, "approved":approved, "enroll":enroll]
        if compare {
            try await require("comparePrecision")
            fields["compare"] = true
        }
        if let bits { fields["bits"] = bits }
        return try await request("evaluate", fields)
    }

    /// Repeating an approved request resumes validated parts. Cancel the consuming
    /// Task to pause the transfer. The currently installed library stays available.
    public func download(_ model: String, approved: Bool) async throws -> Stream {
        try await require("install")
        return try await request("install", ["model":model, "approved":approved, "method":"download"])
    }

    /// Import only pinned catalog files from the selected model folder. Never falls back to HTTP.
    public func reuse(_ model: String, from directory: URL) async throws -> Stream {
        try await require("install")
        guard directory.isFileURL else { throw MicaError("请选择本机目录。", code: .invalidRequest) }
        return try await request("install", ["model":model, "approved":true, "method":"local",
                                             "directory":directory.standardizedFileURL.path])
    }

    public func discardPartial(_ model: String, approved: Bool) async throws {
        try await require("discard")
        _ = try await result("discard", ["model":model, "approved":approved])
    }

    public func removeModel(_ model: String, approved: Bool) async throws {
        try await require("remove")
        _ = try await result("remove", ["model":model, "approved":approved])
    }
}
