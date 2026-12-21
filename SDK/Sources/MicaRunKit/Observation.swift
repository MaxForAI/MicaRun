import Foundation
import Darwin

/// The owner opts in before any connection is discoverable. Only a short-lived
/// observe-only ticket is put in the login user's cache. No prompt or transcript.
@MainActor public final class StatusShare {
    public static var directory: URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("app.micarun.status-links", isDirectory: true)
    }
    private let runtime: MicaRuntime
    private let name: String
    private let file: URL
    private var ended = false
    public var onEnd: (() -> Void)?

    private init(runtime: MicaRuntime, name: String, file: URL) {
        self.runtime = runtime
        self.name = name
        self.file = file
    }

    static func isPrivate(_ url: URL, folder: Bool) -> Bool {
        var meta = stat()
        return lstat(url.path, &meta) == 0 && meta.st_uid == getuid()
            && meta.st_mode & S_IFMT == (folder ? S_IFDIR : S_IFREG)
            && meta.st_mode & 0o077 == 0 && (folder || meta.st_size <= 1024)
    }

    public static func open(_ runtime: MicaRuntime, seconds: Int = 600,
                            directory: URL? = nil) async throws -> StatusShare {
        let root = directory ?? Self.directory
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true,
                                               attributes: [.posixPermissions: 0o700])
        guard isPrivate(root, folder: true) else { throw MicaError("状态目录需要仅当前用户可读写。") }
        let name = "observer-" + UUID().uuidString
        let file = root.appendingPathComponent(name).appendingPathExtension("ticket")
        let invite = try await runtime.invite(name: name, scopes: [.observe], seconds: seconds)
        do {
            try Task.checkCancellation()
            let encoded = try JSONEncoder().encode(invite)
            try encoded.write(to: file, options: .withoutOverwriting)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
            let share = StatusShare(runtime: runtime, name: name, file: file)
            DispatchQueue.main.asyncAfter(deadline: .now() + Double(seconds)) { [weak share] in share?.end() }
            return share
        } catch {
            try? FileManager.default.removeItem(at: file)
            _ = try? await runtime.revoke(name)
            throw error
        }
    }

    /// Consume a one-use ticket only after a user requests status in the console.
    public static func available(in directory: URL? = nil) -> [Invitation] {
        let root = directory ?? Self.directory
        guard isPrivate(root, folder: true),
              let files = try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)
        else { return [] }
        return files.compactMap { file in
            guard file.pathExtension == "ticket", file.lastPathComponent.hasPrefix("observer-"),
                  isPrivate(file, folder: false), let data = try? Data(contentsOf: file), data.count < 1024,
                  let ticket = try? JSONDecoder().decode(Invitation.self, from: data),
                  file.deletingPathExtension().lastPathComponent == ticket.name else { return nil }
            return ticket
        }
    }

    public func end() {
        guard !ended else { return }
        ended = true
        try? FileManager.default.removeItem(at: file)
        Task { [runtime, name] in _ = try? await runtime.revoke(name) }
        onEnd?()
    }

    deinit {
        if !ended {
            try? FileManager.default.removeItem(at: file)
            Task { [runtime, name] in _ = try? await runtime.revoke(name) }
        }
    }
}
