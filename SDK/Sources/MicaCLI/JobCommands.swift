import Foundation
import MicaRunKit

/// The job key is distinct from the host credential and never appears in argv,
/// standard output, a URL, or the connection file. Only loopback is permitted.
private final class NoRedirect: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping @Sendable (URLRequest?) -> Void) { completionHandler(nil) }
}

enum JobCommands {
    static func newKey() -> Data {
        var rng = SystemRandomNumberGenerator()
        return Data((0..<32).map { _ in String(format:"%02x", UInt8.random(in:.min ... .max, using:&rng)) }.joined().utf8)
    }

    private static func request(_ endpoint: LocalEndpoint, _ path: String, method: String = "GET",
                                key: String? = nil, body: Data? = nil, type: String = "application/json",
                                output: String? = nil) async throws {
        var request = URLRequest(url:endpoint.baseURL.appendingPathComponent(path), timeoutInterval:60)
        request.httpMethod = method
        request.setValue("Bearer " + endpoint.accessKey, forHTTPHeaderField:"Authorization")
        if let key { request.setValue(key, forHTTPHeaderField:"X-MicaRun-Job-Key") }
        if let body {
            request.httpBody = body
            request.setValue(type, forHTTPHeaderField:"Content-Type")
        }
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        let session = URLSession(configuration:config, delegate:NoRedirect(), delegateQueue:nil)
        defer { session.finishTasksAndInvalidate() }
        let (data, response) = try await session.data(for:request)
        guard let http = response as? HTTPURLResponse else { throw MicaError("本机服务没有响应。") }
        guard [200,202].contains(http.statusCode) else {
            let json = try? JSONSerialization.jsonObject(with:data) as? [String:Any]
            let description = (json?["error"] as? [String:Any])?["message"] as? String
            throw MicaError("HTTP \(http.statusCode) · \(description ?? "请检查本机授权和任务状态。")")
        }
        if let output {
            try Service.writePrivate(output, data:data)
            print("OK")
        } else {
            guard http.mimeType == "application/json" else {
                throw MicaError("二进制结果请用 --output 指定新文件，作业已保留。")
            }
            try FileHandle.standardOutput.write(contentsOf:data + Data([10]))
        }
    }

    private static func upload(_ file: String, _ fields: [String:String]) throws -> (Data,String) {
        let limit = 25 * 1024 * 1024
        let url = URL(fileURLWithPath:file)
        let values = try url.resourceValues(forKeys:[.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        guard values.isRegularFile == true, values.isSymbolicLink != true, (values.fileSize ?? limit) < limit
        else { throw MicaError("请提供小于 25 MiB 的本机媒体文件。") }
        let handle = try FileHandle(forReadingFrom:url)
        defer { try? handle.close() }
        let boundary = "mica" + UUID().uuidString.replacingOccurrences(of:"-", with:"")
        var data = Data()
        for (key,value) in fields {
            guard value.utf8.count < 100, value.utf8.allSatisfy({ (32...126).contains($0) }) else {
                throw MicaError("媒体参数无效。")
            }
            data.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(key)\"\r\n\r\n\(value)\r\n".utf8))
        }
        data.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"input\"\r\n\r\n".utf8))
        data.append(try handle.read(upToCount:limit) ?? Data())
        data.append(Data("\r\n--\(boundary)--\r\n".utf8))
        guard data.count <= limit else { throw MicaError("媒体请求上限为 25 MiB。") }
        return (data, "multipart/form-data; boundary=\(boundary)")
    }

    @MainActor static func run(_ input: [String], endpoint: LocalEndpoint?, keyFile: String?, approved: Bool,
                               engine: URL, folder: URL, model: String?, language: String?,
                               precision: Precision?, policy: String?) async throws {
        var args = input
        let bad = MicaError(CLI.usage, code:.invalidRequest)
        func take(_ flag: String) throws -> String? {
            guard let i = args.firstIndex(of:flag) else { return nil }
            guard i+1 < args.count else { throw bad }
            defer { args.removeSubrange(i...i+1) }
            return args[i+1]
        }
        func flag(_ item: String) -> Bool {
            guard let i = args.firstIndex(of:item) else { return false }
            args.remove(at:i)
            return true
        }
        let output = try take("--output")
        let audio = flag("--audio"), persistent = flag("--persistent")
        let audioModel = try take("--audio-model"), rawProfile = try take("--profile")
        let voice = try take("--voice"), step = try take("--step"), seed = try take("--seed")
        let bytes = try take("--input-bytes")
        let profile = rawProfile.flatMap(VideoProfile.init(rawValue:))
        guard rawProfile == nil || profile != nil,
              endpoint == nil || policy == nil || policy == "source" || policy == "desktop" else { throw bad }
        if input[0] == "plan" {
            guard args.count == 2, let kind = TaskKind(rawValue:args[1]), let size = Int(bytes ?? "0"),
                  size >= 0, seed == nil, step == nil, output == nil, language == nil,
                  voice == nil || kind == .tts else { throw bad }
            if let endpoint {
                var options: [String:Any] = ["kind":kind.rawValue, "persistent":persistent, "inputBytes":size]
                options["model"] = model
                options["profile"] = rawProfile
                options["audioModel"] = audioModel
                options["precision"] = policy
                options["voice"] = voice
                if audio || kind == .video { options["audio"] = audio }
                try await request(endpoint, "runtime/estimate", method:"POST",
                                  body:JSONSerialization.data(withJSONObject:options))
            } else {
                let kit = try MicaRuntime(engine:engine, data:folder, client:"micactl")
                defer { kit.close() }
                let estimate = try await kit.estimateTask(kind, model:model, precision:precision, profile:profile,
                    audio:audio, audioModel:audioModel, persistent:persistent, inputBytes:size, voice:voice)
                try FileHandle.standardOutput.write(contentsOf:JSONEncoder().encode(estimate) + Data([10]))
            }
            return
        }
        guard let endpoint, let keyFile, args.count >= 2, !persistent, bytes == nil else { throw bad }
        let key = String(decoding:try Service.privateContents(keyFile), as:UTF8.self)
        guard key.utf8.count == 64, key.range(of:#"^[0-9a-f]{64}$"#,options:.regularExpression) != nil
        else { throw MicaError("请使用 job-key 创建的私有作业凭据。") }
        let action = args[1]
        if ["submit","resume","delete"].contains(action) && !approved {
            throw MicaError("此操作会保存输入或更改已保存的作业，请在确认后追加 --approve。", code:.forbidden)
        }
        guard output == nil || action == "result" else { throw bad }
        if action == "submit" {
            guard args.count >= 4, let kind = TaskKind(rawValue:args[2]),
                  (policy == nil || kind == .chat), (voice == nil || kind == .tts),
                  (seed == nil && profile == nil || kind == .generate),
                  (!audio && audioModel == nil && step == nil || kind == .video),
                  (language == nil || kind == .asr) else { throw bad }
            let text = args.dropFirst(3).joined(separator:" ")
            var fields: [String:Any] = [:]
            fields["model"] = model
            switch kind {
            case .chat:
                fields["messages"] = [["role":"user","content":text]]
                fields["precision"] = policy
            case .tts:
                fields["input"] = text
                fields["voice"] = voice
            case .generate:
                fields["prompt"] = text
                fields["profile"] = rawProfile
                if let seed {
                    guard let number = UInt32(seed) else { throw bad }
                    fields["seed"] = number
                }
            case .asr, .video:
                guard args.count == 4 else { throw bad }
                var params = [String:String]()
                params["model"] = model
                params["language"] = language
                if kind == .video {
                    params["step"] = step
                    params["audio"] = audio ? "true" : "false"
                    params["audio_model"] = audioModel
                }
                let (body,type) = try upload(text, params)
                let route = kind == .video ? "jobs/videos/analysis" : "jobs/audio/transcriptions"
                try await request(endpoint, route, method:"POST", key:key, body:body, type:type)
                return
            }
            let body: [String:Any] = ["kind":kind.rawValue, "request":fields]
            try await request(endpoint, "jobs", method:"POST", key:key, body:JSONSerialization.data(withJSONObject:body))
            return
        }
        if action == "list", args.count == 2 {
            try await request(endpoint, "jobs", key:key)
            return
        }
        guard args.count == 3, args[2].utf8.count == 36,
              args[2].range(of:#"^job_[0-9a-f]{32}$"#,options:.regularExpression) != nil else { throw bad }
        let path = "jobs/" + args[2]
        switch action {
        case "get": try await request(endpoint,path,key:key)
        case "delete": try await request(endpoint,path,method:"DELETE",key:key)
        case "pause","resume","cancel": try await request(endpoint,path+"/"+action,method:"POST",key:key)
        case "result": try await request(endpoint,path+"/result",key:key,output:output)
        default: throw bad
        }
    }
}
