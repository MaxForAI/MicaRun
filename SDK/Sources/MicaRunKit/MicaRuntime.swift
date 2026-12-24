import Foundation

/// Owns a headless runtime or a scoped, revocable connection to a local owner.
/// Call close() on app exit. Closing a guest never shuts down its host.
@MainActor public final class MicaRuntime {
    /// In .whileConnected only previously authorized, connected compute clients
    /// extend service lifetime. The default ends every grant with its owner.
    public enum Sharing: Sendable { case privateProcess, whileConnected }
    public static let version = "0.19.0"
    public static let protocolVersion = 1
    public enum Idle: Int, Sendable { case immediate = 0, short = 30, standard = 120, fiveMinutes = 300, fifteenMinutes = 900 }
    public enum Preference: String, Sendable { case balanced, quality, speed, compact }
    public typealias Stream = AsyncThrowingStream<Packet, Error>

    private let transport: Transport
    private var pending = [String: Stream.Continuation]()
    private var waitingForAudio = Set<String>()
    private var waitingForText = Set<String>()
    var readingJob = false
    private var startup = [UUID: CheckedContinuation<RuntimeInfo, Error>]()
    private var failure: Error?
    /// Handshake snapshot. Use models for the live installed inventory.
    public private(set) var info: RuntimeInfo?
    public private(set) var models: [LocalModel] = []
    public var onModels: (([LocalModel]) -> Void)?
    public private(set) var state: RuntimeState?
    public var onState: ((RuntimeState) -> Void)?
    /// Per-request durations only. No prompt, audio or other clients' requests.
    public var onDiagnostics: ((String, RuntimeDiagnostics) -> Void)?
    public var onDisconnect: ((Error) -> Void)?
    public var isClosed: Bool { failure != nil }

    public convenience init(engine: URL? = nil, data: URL, client: String, idle: Idle = .short,
                            preference: Preference = .balanced, capMiB: Int? = nil,
                            sharing: Sharing = .privateProcess, ownerKey: OwnerKey? = nil) throws {
        guard let root = engine ?? Bundle.main.resourceURL?.appendingPathComponent("engine") else {
            throw MicaError("找不到应用内的运行组件。")
        }
        try self.init(transport: Transport(engine: root, data: data, client: client,
                                           idle: idle.rawValue, preference: preference.rawValue, capMiB: capMiB,
                                           shared: sharing == .whileConnected, ownerKey: ownerKey))
    }

    public convenience init(invitation: Invitation) throws {
        try self.init(transport: Transport(invitation: invitation))
    }

    private init(transport: Transport) {
        self.transport = transport
        // FIFO dispatch preserves the relative order of deltas, audio and completion.
        transport.read { [weak self] frame in
            let parsed = frame.flatMap { data -> Result<(Packet, RuntimeInfo?), Error> in
                Result {
                    let decoder = JSONDecoder()
                    let p = try decoder.decode(Packet.self, from: data)
                    let info = p.event == .ready ? try decoder.decode(RuntimeInfo.self, from: data) : nil
                    return (p, info)
                }
            }
            DispatchQueue.main.async { [weak self] in
                guard let self, !self.isClosed else { return }
                switch parsed {
                case .success(let (p, info)): receive(p, handshake: info)
                case .failure(let error): disconnect(error)
                }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 40) { [weak self] in
            if self?.info == nil { self?.disconnect(MicaError("本地运行组件启动超时。", code: .timeout)) }
        }
    }

    deinit { transport.finish() }

    public func ready() async throws -> RuntimeInfo {
        if let failure { throw failure }
        if let info { return info }
        let key = UUID()
        return try await withTaskCancellationHandler {
            try Task.checkCancellation()
            return try await withCheckedThrowingContinuation { startup[key] = $0 }
        } onCancel: {
            Task { @MainActor [weak self] in
                self?.startup.removeValue(forKey: key)?.resume(throwing: CancellationError())
            }
        }
    }

    public func close() { disconnect(CancellationError(), notify: false) }

    private func disconnect(_ error: Error, notify: Bool = true) {
        guard failure == nil else { return }
        failure = error
        transport.finish()
        for waiter in startup.values { waiter.resume(throwing: error) }
        startup.removeAll()
        for stream in pending.values { stream.finish(throwing: error) }
        pending.removeAll()
        waitingForAudio.removeAll()
        waitingForText.removeAll()
        if notify { onDisconnect?(error) }
    }

    private func receive(_ p: Packet, handshake: RuntimeInfo?) {
        if let hello = handshake {
            guard info == nil, hello.protocol == Self.protocolVersion else {
                disconnect(MicaError("运行组件与客户端的协议版本不一致。", code: .incompatible))
                return
            }
            info = hello
            for waiter in startup.values { waiter.resume(returning: hello) }
            startup.removeAll()
        }
        if let inventory = p.models {
            models = inventory
            onModels?(inventory)
        }
        if let current = p.state {
            state = current
            onState?(current)
        }
        guard let id = p.id else {
            if p.event == .failed { disconnect(MicaError(p, fallback: .startup)) }
            return
        }
        guard let sink = pending[id] else { return } // packets from an interrupted turn
        if let timing = p.diagnostics { onDiagnostics?(id, timing) }
        if p.event == .audio { waitingForAudio.remove(id) }
        if p.event == .delta, p.text?.isEmpty == false { waitingForText.remove(id) }
        if p.event == .failed || p.event == .cancelled || p.event == .done {
            waitingForAudio.remove(id)
            waitingForText.remove(id)
        }
        switch p.event {
        case .failed:
            pending.removeValue(forKey: id)
            sink.finish(throwing: MicaError(p, fallback: .runtime))
        case .cancelled:
            pending.removeValue(forKey: id)
            sink.finish(throwing: CancellationError())
        default:
            if case .dropped = sink.yield(p) {
                cancel(id, error: MicaError("应用读取过慢，已停止本轮输出。"))
            } else if p.event == .done {
                pending.removeValue(forKey: id)
                sink.finish()
            }
        }
    }

    func send(_ object: [String: Any]) throws {
        if let failure { throw failure }
        guard JSONSerialization.isValidJSONObject(object) else { throw MicaError("请求参数无效。") }
        var data = try JSONSerialization.data(withJSONObject: object)
        data.append(10)
        guard data.count <= 524288 else { throw MicaError("请求内容过长。") }
        transport.send(data)
    }

    private func cancel(_ id: String, error: Error = CancellationError()) {
        waitingForAudio.remove(id)
        waitingForText.remove(id)
        guard let sink = pending.removeValue(forKey: id) else { return }
        sink.finish(throwing: error)
        try? send(["id": UUID().uuidString, "op": "cancel", "target": id])
    }

    /// Start a request. Cancelling the Swift task consuming the stream signals the worker.
    func request(_ op: String, _ fields: [String: Any], firstAudioTimeout: TimeInterval? = nil,
                 firstTextTimeout: TimeInterval? = nil) async throws -> Stream {
        if let limit = firstTextTimeout, !(limit > 0 && limit <= 3600) {
            throw MicaError("首字等待时间应大于 0 且不超过 3600 秒。", code: .invalidRequest)
        }
        _ = try await ready()
        try Task.checkCancellation()
        let id = UUID().uuidString
        var msg = fields
        msg["id"] = id
        msg["op"] = op
        let (stream, sink) = Stream.makeStream(bufferingPolicy: .bufferingOldest(512))
        sink.onTermination = { [weak self] cause in
            if case .cancelled = cause {
                Task { @MainActor in self?.cancel(id) }
            }
        }
        pending[id] = sink
        do { try send(msg) } catch {
            pending.removeValue(forKey: id)
            sink.finish(throwing: error)
            throw error
        }
        if let limit = firstTextTimeout {
            waitingForText.insert(id)
            DispatchQueue.main.asyncAfter(deadline: .now() + limit) { [weak self] in
                guard let self, waitingForText.remove(id) != nil else { return }
                cancel(id, error: MicaError("等待首字超时，已取消本轮请求。", code: .timeout))
            }
        }
        if let limit = firstAudioTimeout {
            waitingForAudio.insert(id)
            DispatchQueue.main.asyncAfter(deadline: .now() + limit) { [weak self] in
                guard let self, waitingForAudio.remove(id) != nil else { return }
                cancel(id, error: MicaError("等待语音超时，已取消本段朗读。", code: .timeout))
            }
        }
        return stream
    }

    func result(_ op: String, _ fields: [String: Any] = [:]) async throws -> Packet {
        for try await packet in try await request(op, fields) where packet.event == .done { return packet }
        try Task.checkCancellation()
        throw MicaError("没有收到完整结果。")
    }

    public func chat(_ messages: [ChatMessage], options: ChatOptions = .init()) async throws -> Stream {
        if options.needsWindow { try await require("chatWindow") }
        return try await request("chat", ["args": options.arguments(messages), "background": options.background],
                          firstTextTimeout: options.firstTextTimeout)
    }

    /// Exclusive to the initiating application. Greedy batching can change
    /// the answer relative to running each item independently. The whole
    /// batch yields to interactive work. Results retain the input order.
    public func batchChat(_ inputs: [[ChatMessage]], model: String, maxTokens: Int = 128) async throws -> [BatchReply] {
        try await require("batchChat")
        guard (2...4).contains(inputs.count), (1...256).contains(maxTokens), model != "auto"
        else { throw MicaError("请指定模型并提交 2 至 4 组短对话。",code:.invalidRequest) }
        let args: [String:Any] = ["inputs":inputs.map { $0.map(\.json) },"model":model,"maxTokens":maxTokens]
        guard let rows = try await result("batchChat",["args":args]).batchResults,
              rows.map(\.index) == Array(inputs.indices) else { throw MicaError("批量对话返回不完整。") }
        return rows
    }

    public func estimate(_ messages: [ChatMessage], options: ChatOptions = .init(),
                         exact: Bool = true) async throws -> Estimate {
        if options.needsWindow { try await require("chatWindow") }
        guard let plan = try await result("plan", ["kind": "chat", "args": options.arguments(messages),
                                                  "background": options.background, "exact": exact]).plan
        else { throw MicaError("无法预估本次请求。") }
        return plan
    }

    /// An admission snapshot without reading the input or loading any models.
    /// For tokenizer-aware text estimates use estimate(_:options:exact:).
    public func estimateTask(_ kind: TaskKind, model: String? = nil, precision: Precision? = nil,
                             profile: VideoProfile? = nil, audio: Bool = false, audioModel: String? = nil,
                             persistent: Bool = false, inputBytes: Int = 0, voice: String? = nil,
                             kvBits: KVPrecision = .auto, contextWindow: Int = 0) async throws -> Estimate {
        try await require("taskPlan")
        var args: [String:Any] = ["kind":kind.rawValue, "persistent":persistent, "inputBytes":inputBytes]
        if kvBits != .auto || contextWindow != 0 {
            guard kind == .chat else { throw MicaError("上下文仅用于对话。", code:.invalidRequest) }
            try await require("chatWindow")
            args["kvBits"] = kvBits.rawValue
            args["contextWindow"] = contextWindow
        }
        if let model { args["model"] = model }
        if let precision { args["precision"] = precision.json }
        if let profile { args["profile"] = profile.rawValue }
        if audio { args["audio"] = true }
        if let audioModel { args["audioModel"] = audioModel }
        if let voice { args["voice"] = voice }
        guard let plan = try await result("taskPlan", ["args":args]).plan else {
            throw MicaError("无法预估本次请求。")
        }
        return plan
    }

    public func cacheUsage() async throws -> CacheUsage {
        guard let usage = try await result("cacheStatus").cache else { throw MicaError("无法获取缓存用量。") }
        return usage
    }

    @discardableResult public func clearCache() async throws -> CacheUsage {
        guard let usage = try await result("clearCache").cache else { throw MicaError("无法清空缓存。") }
        return usage
    }

    public func warm(model: String = "auto", precision: Precision = .auto) async throws -> Packet {
        try await result("warm", ["args": ["model": model, "precision": precision.json]])
    }

    /// Hint that the user is about to type. No text or prompt is required.
    /// A skipped hint returns its reason without disturbing existing work.
    @discardableResult public func prepareChat(model: String = "auto",
                                               precision: Precision = .auto) async throws -> Packet {
        try await require("prepareChat")
        return try await result("prepareChat", ["args":["model":model,"precision":precision.json]])
    }

    /// Prepare the standard macOS speech worker using a built-in greeting.
    /// No microphone, speaker, exported file or client audio event is used.
    @discardableResult public func prepareSpeech(language: ModelLanguage = .zh,
                                                 voice: String = "auto", model: String = "macos-speech",
                                                 lightweight: Bool = false) async throws -> Packet {
        try await require("prepareSpeech")
        if model != "macos-speech" { try await require("prepareNeuralSpeech") }
        let args: [String:Any] = ["language":language.rawValue, "voice":voice, "model":model, "lightweight":lightweight]
        return try await result("prepareSpeech", ["args":args])
    }

    public func transcribe(_ file: URL, language: String = "auto", model: String = "whisper-base",
                           background: Bool = false, precision: Precision = .auto) async throws -> Packet {
        guard file.isFileURL else { throw MicaError("只接受本机音频文件。") }
        guard try await ready().supports("manage") else {
            throw MicaError("受邀连接仅支持已授权的 PCM 音频，请使用 transcribe(pcm16k:)。", code: .forbidden)
        }
        return try await result("asr", ["args": ["model": model, "language": language, "path": file.path,
                                                 "precision":precision.json],
                                        "background": background])
    }

    public func speak(_ text: String, options: SpeechOptions = .init()) async throws -> Stream {
        var args = try options.arguments(text)
        if let timeout = options.firstAudioTimeout, !(timeout > 0 && timeout <= 3600) {
            throw MicaError("语音等待时间应大于 0 且不超过 3600 秒。")
        }
        // Leave room for a same-voice retry inside the caller's existing deadline.
        if let timeout = options.firstAudioTimeout, timeout >= 3 { args["retrySlowVoice"] = true }
        return try await request("tts", ["args": args], firstAudioTimeout: options.firstAudioTimeout)
    }

    /// Only tasks belonging to this connection are visible. No other client's
    /// request identifiers or text ever appear here.
    public func tasks() async throws -> [RuntimeTask] {
        guard let tasks = try await result("tasks").tasks else { throw MicaError("无法读取任务。") }
        return tasks
    }

    @discardableResult public func cancel(id: String) async throws -> Bool {
        let accepted = try await result("cancel", ["target": id]).accepted == true
        if accepted {
            waitingForAudio.remove(id)
            waitingForText.remove(id)
            pending.removeValue(forKey: id)?.finish(throwing: CancellationError())
        }
        return accepted
    }

    public func status() async throws -> RuntimeState {
        guard let value = try await result("status").state else { throw MicaError("无法读取运行状态。") }
        return value
    }

    @discardableResult public func releaseIdle() async throws -> RuntimeState {
        guard let value = try await result("release").state else { throw MicaError("无法读取释放结果。") }
        return value
    }

    /// A guest can never increase its own queue or memory limit.
    public func invite(name: String, scopes: [Scope], seconds: Int = 300,
                       voiceIDs: [String] = [], maxQueued: Int? = nil, memoryMiB: Int? = nil) async throws -> Invitation {
        var args: [String:Any] = ["name":name, "scopes":scopes.map(\.rawValue), "ttl":seconds]
        if maxQueued != nil || memoryMiB != nil {
            try await require("clientLimits")
            args["maxQueued"] = maxQueued
            args["memoryMiB"] = memoryMiB
        }
        if !voiceIDs.isEmpty {
            try await require("voicePresets")
            args["voiceIDs"] = voiceIDs
        }
        guard let grant = try await result("invite", args).invitation
        else { throw MicaError("无法生成本机连接邀请。") }
        return grant
    }

    @discardableResult public func revoke(_ name: String) async throws -> Bool {
        try await result("revoke", ["name": name]).accepted == true
    }
}
