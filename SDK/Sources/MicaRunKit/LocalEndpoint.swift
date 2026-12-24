import Foundation

private final class LoopbackOnly: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

/// Treat this like a password. Logging either the hostname or port alone is safe.
public struct LocalEndpoint: Codable, Sendable, CustomStringConvertible, CustomDebugStringConvertible {
    public let port: Int
    public let accessKey: String
    enum CodingKeys: String, CodingKey { case port, accessKey = "key" }
    public var description: String { "MicaRun localhost \(port) (private)" }
    public var debugDescription: String { description }
    public var baseURL: URL { URL(string:"http://127.0.0.1:\(port)/v1")! }

    public init(port: Int, accessKey: String) throws {
        guard (1024...65535).contains(port), accessKey.utf8.count == 48,
              accessKey.range(of: #"^mica-[a-zA-Z0-9_-]{43}$"#, options:.regularExpression) != nil else {
            throw MicaError("请提供有效的本机接口端口和密钥。", code:.invalidRequest)
        }
        self.port = port
        self.accessKey = accessKey
    }

    public init(from decoder: Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        try self.init(port: fields.decode(Int.self, forKey:.port), accessKey: fields.decode(String.self, forKey:.accessKey))
    }

    /// Exchange the existing local HTTP credential for one inference-only Unix socket.
    /// No client names, other clients' tasks, jobs, file paths or management rights.
    @MainActor public func connect(client: String, scopes: [Scope] = [.chat],
                                   seconds: Int = 300) async throws -> MicaRuntime {
        guard !scopes.isEmpty, scopes.allSatisfy({ [.chat, .asr, .tts].contains($0) }),
              (1...300).contains(seconds) else {
            throw MicaError("请选择推理权限和 1 至 300 秒的连接时长。", code:.invalidRequest)
        }
        var request = URLRequest(url:baseURL.appendingPathComponent("runtime/invitations"), timeoutInterval:5)
        request.httpMethod = "POST"
        request.setValue("Bearer " + accessKey, forHTTPHeaderField:"Authorization")
        request.setValue("application/json", forHTTPHeaderField:"Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject:[
            "name":client, "scopes":scopes.map(\.rawValue), "ttl":seconds
        ])
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        let session = URLSession(configuration:config, delegate:LoopbackOnly(), delegateQueue:nil)
        defer { session.finishTasksAndInvalidate() }
        let (data, response) = try await session.data(for:request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200, data.count <= 4096 else {
            let code = (response as? HTTPURLResponse)?.statusCode
            throw MicaError("本机接口拒绝连接，请检查版本、权限和密钥。",
                            code:code == 401 || code == 403 ? .forbidden : .unavailable)
        }
        let invite = try JSONDecoder().decode(Invitation.self, from:data)
        guard invite.name == client else { throw MicaError("授权应用不匹配。", code:.forbidden) }
        let runtime = try MicaRuntime(invitation:invite)
        do {
            let hello = try await runtime.ready()
            guard Set(hello.capabilities) == Set(scopes.map(\.rawValue)) else {
                throw MicaError("授权范围不匹配。", code:.forbidden)
            }
            return runtime
        } catch {
            runtime.close()
            throw error
        }
    }
}

extension MicaRuntime {
    /// No network listener exists by default. Bind only to 127.0.0.1.
    public func startLocalAPI(port: Int = 0) async throws -> LocalEndpoint {
        try await startLocalAPI(port:port, jobsPerKey:nil)
    }

    /// Limit new persistent HTTP jobs per application key, within the shared
    /// 32-job ceiling. Existing jobs remain accessible and resumable.
    public func startLocalAPI(port: Int = 0, jobsPerKey: Int?, maxQueued: Int? = nil,
                              memoryMiB: Int? = nil) async throws -> LocalEndpoint {
        try await require("localAPI")
        var options: [String:Any] = ["port":port]
        if maxQueued != nil || memoryMiB != nil {
            try await require("clientLimits")
            options["maxQueued"] = maxQueued
            options["memoryMiB"] = memoryMiB
        }
        if let jobsPerKey {
            guard (1...32).contains(jobsPerKey) else {
                throw MicaError("每个作业密钥可保存 1 至 32 条作业。",code:.invalidRequest)
            }
            try await require("jobsPerKey")
            options["jobsPerKey"] = jobsPerKey
        }
        guard let endpoint = try await result("startAPI", options).endpoint else {
            throw MicaError("无法启用本机接口。")
        }
        return endpoint
    }

    public func rotateLocalKey() async throws -> LocalEndpoint {
        guard let endpoint = try await result("rotateAPI").endpoint else { throw MicaError("无法轮换密钥。") }
        return endpoint
    }

    public func stopLocalAPI() async throws {
        _ = try await result("stopAPI")
    }
}
