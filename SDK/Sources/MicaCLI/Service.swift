import Darwin
import AudioToolbox
import Foundation
import MicaRunKit

/// A private file created by the CLI. Never overwrite a pre-existing
/// path or unlink someone else's replacement.
final class LeaseFile {
    private let url: URL
    private let fd: Int32

    convenience init(_ url: URL, endpoint: LocalEndpoint) throws {
        try self.init(url, data: JSONEncoder().encode(endpoint))
    }

    init(_ url: URL, data: Data) throws {
        self.url = url
        fd = open(url.path, O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw MicaError("连接文件已存在或目录不可写，请选择一个新文件。") }
        do {
            try write(data)
        } catch {
            remove()
            throw error
        }
    }

    func write(_ data: Data) throws {
        try data.withUnsafeBytes { buffer in
            guard let start = buffer.baseAddress else { return }
            var offset = 0
            while offset < buffer.count {
                let n = Darwin.write(fd, start.advanced(by:offset), buffer.count - offset)
                if n < 0 && errno == EINTR { continue }
                guard n > 0 else { throw MicaError("写入文件失败，请检查磁盘空间。") }
                offset += n
            }
        }
    }

    static func stage(for destination: URL) throws -> LeaseFile {
        var existing = stat()
        guard lstat(destination.path, &existing) != 0, errno == ENOENT else {
            throw MicaError("导出文件已存在或路径不可用，请选择新文件。")
        }
        let folder = destination.deletingLastPathComponent()
        return try LeaseFile(folder.appendingPathComponent(".micactl-" + UUID().uuidString), data: Data())
    }

    private var owned: Bool {
        var original = stat(), current = stat()
        return fstat(fd, &original) == 0 && lstat(url.path, &current) == 0 &&
            original.st_ino == current.st_ino && original.st_dev == current.st_dev
    }

    func publish(to destination: URL) throws {
        guard owned, fsync(fd) == 0,
              renamex_np(url.path, destination.path, UInt32(RENAME_EXCL)) == 0 else {
            throw MicaError("导出失败，请确认空间足够且文件名没有被占用。")
        }
    }

    func remove() { if owned { unlink(url.path) } }
    deinit { if fd >= 0 { Darwin.close(fd) } }
}

enum Service {
    /// A connected CLI reads its own file locally and sends only bounded PCM.
    static func pcm(_ url: URL) throws -> Data {
        var file: ExtAudioFileRef?
        guard ExtAudioFileOpenURL(url as CFURL, &file) == noErr, let file else {
            throw MicaError("无法读取音频文件。")
        }
        defer { ExtAudioFileDispose(file) }
        var format = AudioStreamBasicDescription(mSampleRate:16000, mFormatID:kAudioFormatLinearPCM,
            mFormatFlags:kAudioFormatFlagIsSignedInteger | kAudioFormatFlagIsPacked,
            mBytesPerPacket:2, mFramesPerPacket:1, mBytesPerFrame:2, mChannelsPerFrame:1, mBitsPerChannel:16, mReserved:0)
        guard ExtAudioFileSetProperty(file,kExtAudioFileProperty_ClientDataFormat,
              UInt32(MemoryLayout.size(ofValue:format)),&format) == noErr else {
            throw MicaError("无法转换音频采样率。")
        }
        var result = Data(), buffer = Data(count:32000)
        while result.count <= 9_600_000 {
            var frames: UInt32 = 16000
            let status = buffer.withUnsafeMutableBytes { storage -> OSStatus in
                var list = AudioBufferList(mNumberBuffers:1, mBuffers:AudioBuffer(
                    mNumberChannels:1, mDataByteSize:32000, mData:storage.baseAddress))
                return ExtAudioFileRead(file,&frames,&list)
            }
            guard status == noErr, frames <= 16000 else { throw MicaError("无法转换音频，请检查文件完整性。") }
            guard frames > 0 else { return result }
            result.append(buffer.prefix(Int(frames)*2))
        }
        throw MicaError("本机共享转写支持 5 分钟以内的音频。")
    }

    static func writePrivate(_ path: String, data: Data) throws {
        _ = try LeaseFile(URL(fileURLWithPath:path), data:data)
    }

    static func read(_ path: String) throws -> LocalEndpoint {
        try JSONDecoder().decode(LocalEndpoint.self, from: privateContents(path))
    }

    static func privateContents(_ path: String) throws -> Data {
        let fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK)
        guard fd >= 0 else { throw MicaError("找不到连接文件。") }
        defer { Darwin.close(fd) }
        var s = stat()
        guard fstat(fd, &s) == 0, s.st_uid == getuid(), s.st_mode & S_IFMT == S_IFREG,
              s.st_mode & 0o077 == 0, s.st_nlink == 1, s.st_size > 0, s.st_size <= 4096 else {
            throw MicaError("需要当前用户的私有连接文件。")
        }
        let handle = FileHandle(fileDescriptor:fd, closeOnDealloc:false)
        return try handle.read(upToCount:4096) ?? Data()
    }

    @MainActor static func serve(_ kit: MicaRuntime, file: String, port: Int, jobsPerKey: Int?) async throws {
        let (stream, continuation) = AsyncStream.makeStream(of:String.self, bufferingPolicy:.bufferingNewest(8))
        let signals = [SIGINT, SIGTERM, SIGHUP].map { number -> DispatchSourceSignal in
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal:number, queue:.main)
            source.setEventHandler { continuation.finish() }
            source.resume()
            return source
        }
        defer { for source in signals { source.cancel() } }
        kit.onDisconnect = { _ in continuation.finish() }
        let endpoint = try await kit.startLocalAPI(port:port, jobsPerKey:jobsPerKey)
        let lease = try LeaseFile(URL(fileURLWithPath:file), endpoint:endpoint)
        defer { lease.remove() }
        print("Ready \(endpoint.baseURL) · release | status | stop")
        fflush(stdout)
        let reader = Task.detached {
            while !Task.isCancelled, let line = readLine() {
                if line == "stop" { continuation.finish(); break }
                continuation.yield(line)
            }
        }
        defer { reader.cancel() }
        for await command in stream {
            switch command {
            case "release":
                let state = try await kit.releaseIdle()
                print("Released idle models · \(state.workers) workers")
            case "status":
                let state = try await kit.status()
                print("Status · \(state.workers) workers · \(state.cap) bytes · \(state.warm)")
            default: print("release | status | stop")
            }
            fflush(stdout)
        }
        if !kit.isClosed { try await kit.stopLocalAPI() }
    }
}
