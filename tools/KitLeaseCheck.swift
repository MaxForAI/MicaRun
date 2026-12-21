import Foundation
import Darwin

/// Test-only control over anonymous pipes. Credentials never go on argv, to the
/// terminal, or into a persistent rendezvous file.
@main enum LeaseCheck {
    static func write(_ value: Data) { FileHandle.standardOutput.write(value + Data([10])) }
    static func line(_ text: String) { write(Data(text.utf8)) }

    @MainActor static func main() async throws {
        guard CommandLine.arguments.count == 4, isatty(STDOUT_FILENO) == 0 else { exit(64) }
        let args = CommandLine.arguments
        let runtime = try MicaRuntime(engine: URL(fileURLWithPath: args[1]), data: URL(fileURLWithPath: args[2]),
                                      client: "first", capMiB: 2150,
                                      sharing: args[3] == "shared" ? .whileConnected : .privateProcess)
        defer { runtime.close() }
        let hello = try await runtime.ready()
        guard hello.shared == (args[3] == "shared"), hello.supports("sharing") else { exit(65) }
        line("ready")
        while let input = await Task.detached(operation: { readLine() }).value {
            let parts = input.components(separatedBy: " ")
            switch parts.first {
            case "grant":
                let scopes = parts[2].split(separator: ",").compactMap { Scope(rawValue: String($0)) }
                let invite = try await runtime.invite(name: parts[1], scopes: scopes, seconds: Int(parts[3])!)
                write(try JSONEncoder().encode(invite))
            case "revoke":
                line(try await runtime.revoke(parts[1]) ? "revoked" : "missing")
            case "warm":
                let packet = try await runtime.warm()
                line(packet.model ?? "missing")
            case "close": return
            default: exit(66)
            }
        }
    }
}
