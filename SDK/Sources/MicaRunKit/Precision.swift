import Foundation

public struct PrecisionInfo: Decodable, Sendable {
    public let model, selected: String
    public let sourceBits: Int
    public let targets, copies, manualOnly, damaged: [Int]
    /// Decimal bit depth to byte count.
    public let estimates, bytes: [String:Int]
}

extension MicaRuntime {
    public func precisionInfo(for model: String) async throws -> PrecisionInfo {
        try await require("precisionInfo")
        guard let info = try await result("precisionInfo", ["model":model]).precisionInfo else {
            throw MicaError("无法读取当前模型的精度信息。")
        }
        return info
    }

    /// Explicit, cancellable conversion from the installed source. Never changes
    /// the source file or selects the new copy on behalf of the caller.
    public func quantize(_ model: String, bits: Int, approved: Bool) async throws -> Stream {
        try await require("quantize")
        return try await request("quantize", ["model":model, "bits":bits, "approved":approved])
    }

    @discardableResult public func selectPrecision(_ precision: Precision, for model: String,
                                                    approved: Bool) async throws -> PrecisionInfo {
        try await require("selectPrecision")
        guard precision != .saved, let info = try await result("selectPrecision", [
            "model":model, "precision":precision.json, "approved":approved
        ]).precisionInfo else { throw MicaError("无法保存精度偏好。") }
        return info
    }

    @discardableResult public func removePrecision(_ model: String, bits: Int,
                                                   approved: Bool) async throws -> PrecisionInfo {
        try await require("removePrecision")
        guard let info = try await result("removePrecision", [
            "model":model, "bits":bits, "approved":approved
        ]).precisionInfo else { throw MicaError("无法移除精度副本。") }
        return info
    }
}
