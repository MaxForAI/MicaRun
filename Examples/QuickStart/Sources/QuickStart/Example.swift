import Foundation
import MicaRunKit

/// swift run --package-path Examples/QuickStart QuickStart "$PWD/engine" "你好"
@main struct QuickStart {
    @MainActor static func main() async {
        do {
            let args = CommandLine.arguments
            guard args.count > 1 else { throw MicaError("Usage: QuickStart /path/to/engine [message]") }
            let temporary = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            defer { try? FileManager.default.removeItem(at:temporary) }
            let host = try MicaRuntime(engine:URL(fileURLWithPath:args[1]), data:temporary, client:"example")
            defer { host.close() }
            let info = try await host.ready()
            guard info.supports("chat") else { throw MicaError("Missing chat capability") }
            let message = args.count > 2 ? args.dropFirst(2).joined(separator:" ") : "请用中文问好。"
            for try await packet in try await host.chat([.init(.user, message)],
                                                        options:.init(maxTokens:48, firstTextTimeout:40)) {
                if packet.event == .delta {
                    FileHandle.standardOutput.write(Data((packet.text ?? "").utf8))
                }
            }
            print()
            _ = try await host.releaseIdle()
        } catch {
            FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
            exit(1)
        }
    }
}
