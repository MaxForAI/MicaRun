import Foundation
import Darwin

/// Generate once and store in the host app's own Keychain. Reuse on every
/// shared launch to recover management rights while a guest stays connected.
public struct OwnerKey: Codable, Sendable, CustomStringConvertible, CustomDebugStringConvertible {
    let value: String
    public init() { value = JobKey().value }
    public var description: String { "MicaRun owner key (private)" }
    public var debugDescription: String { description }
}

// A single private child or a single-use authorized Unix socket, never a TCP server.
final class Transport: @unchecked Sendable {
    private let reader, writer: FileHandle
    private let process: Process?
    private let shared: Bool
    private let writes = DispatchQueue(label: "app.micarun.kit.write", qos: .userInitiated)
    private var ended = false // touched on writes only

    init(engine: URL, data: URL, client: String, idle: Int, preference: String, capMiB: Int?, shared: Bool,
         ownerKey: OwnerKey? = nil) throws {
        self.shared = shared
        guard engine.isFileURL, data.isFileURL else {
            throw MicaError("请指定本机运行组件和资料目录。", code: .invalidRequest)
        }
        let engine = engine.standardizedFileURL
        let input = Pipe(), output = Pipe(), child = Process()
        let python = engine.appendingPathComponent("python/bin/python3.13")
        let entry = engine.appendingPathComponent("embedded.py")
        guard FileManager.default.isExecutableFile(atPath: python.path),
              FileManager.default.isReadableFile(atPath: entry.path) else {
            throw MicaError("找不到 MicaRun 组件，请检查应用包是否完整。", code: .startup)
        }
        if shared && !FileManager.default.isReadableFile(atPath: engine.appendingPathComponent("kit.json").path) {
            throw MicaError("共享生命周期需要包含功能清单的新版运行包。", code: .incompatible)
        }
        process = child
        reader = output.fileHandleForReading
        writer = input.fileHandleForWriting
        child.executableURL = python
        child.arguments = ["-I", "-B", "-u", entry.path, "--data", data.path, "--name", client,
                           "--idle", String(idle), "--preference", preference]
        if shared { child.arguments?.append("--shared") }
        if let key = ownerKey {
            guard shared, key.value.utf8.count == 64, key.value.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil else {
                throw MicaError("请在共享模式使用有效的恢复密钥。", code: .invalidRequest)
            }
            child.arguments?.append("--owner-key")
        }
        if let capMiB { child.arguments?.append(contentsOf: ["--cap-mib", String(capMiB)]) }
        child.standardInput = input
        child.standardOutput = output
        child.standardError = FileHandle.nullDevice
        child.currentDirectoryURL = FileManager.default.temporaryDirectory
        child.environment = [
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8",
            "HOME": NSHomeDirectory(), "TMPDIR": NSTemporaryDirectory()
        ]
        _ = fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1)
        try child.run()
        if let key = ownerKey { try writer.write(contentsOf: Data((key.value + "\n").utf8)) }
    }

    init(invitation: Invitation) throws {
        shared = false
        let path = invitation.path
        guard path.range(of: #"^/tmp/mcr-[a-zA-Z0-9_-]+/local$"#, options: .regularExpression) != nil,
              path.utf8.count < 104, invitation.token.utf8.count == 43 else {
            throw MicaError("连接邀请格式错误。", code: .invalidRequest)
        }
        var info = stat()
        guard lstat(path, &info) == 0, info.st_uid == getuid(), info.st_mode & S_IFMT == S_IFSOCK,
              info.st_mode & 0o077 == 0 else { throw MicaError("连接邀请已过期或无效。", code: .unavailable) }
        var address = sockaddr_un()
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        address.sun_family = sa_family_t(AF_UNIX)
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: path.utf8) }
        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { throw MicaError("无法建立本地连接。", code: .disconnected) }
        _ = fcntl(fd, F_SETFD, FD_CLOEXEC)
        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &yes, socklen_t(MemoryLayout.size(ofValue: yes)))
        let result = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        guard result == 0 else {
            Darwin.close(fd)
            throw MicaError("本地共享实例已关闭。", code: .disconnected)
        }
        process = nil
        reader = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        writer = reader
        var auth = try JSONEncoder().encode(invitation)
        auth.append(10)
        try writer.write(contentsOf: auth)
    }

    func read(_ receive: @escaping @Sendable (Result<Data, Error>) -> Void) {
        let file = reader
        DispatchQueue.global(qos: .userInitiated).async {
            var buffer = Data()
            do {
                // FileHandle.read(upToCount:) can wait for a full buffer on pipes.
                // A single read(2) returns immediately after the first small frame.
                defer { withExtendedLifetime(file) {} }
                let fd = file.fileDescriptor
                var bytes = [UInt8](repeating: 0, count: 65536)
                while true {
                    let n = Darwin.read(fd, &bytes, 65536)
                    if n < 0 && errno == EINTR { continue }
                    if n <= 0 { break }
                    buffer.append(contentsOf: bytes.prefix(n))
                    while let end = buffer.firstIndex(of: 10) {
                        guard buffer.distance(from: buffer.startIndex, to: end) <= 2_097_152 else {
                            throw MicaError("运行组件返回的数据包过大。")
                        }
                        receive(.success(Data(buffer[..<end])))
                        buffer.removeSubrange(...end)
                    }
                    guard buffer.count <= 2_097_152 else { throw MicaError("运行组件返回的数据包过大。") }
                }
                throw MicaError("本地连接已结束。", code: .disconnected)
            } catch {
                receive(.failure(error))
            }
        }
    }

    func send(_ data: Data) {
        writes.async { [self] in
            guard !ended else { return }
            do { try writer.write(contentsOf: data) }
            catch { finish() }
        }
    }

    func finish() {
        writes.async { [self] in
            guard !ended else { return }
            ended = true
            if process == nil {
                _ = Darwin.shutdown(writer.fileDescriptor, SHUT_RDWR)
            }
            try? writer.close() // EOF closes just this session, even after an app crash.
            if let child = process, !shared {
                DispatchQueue.global().asyncAfter(deadline: .now() + 12) {
                    if child.isRunning { child.terminate() }
                }
            }
        }
    }
}
