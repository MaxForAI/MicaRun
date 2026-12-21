import Foundation
import Darwin

/// Two copies of a native host compete for the same private directory,
/// first empty and then with a worker leased by another client.
@main enum SharedRace {
    @MainActor static func compete(engine: URL, data: URL, key: OwnerKey,
                                   rejoining: Bool) async throws -> MicaRuntime {
        let clients = try (0..<2).map { _ in
            try MicaRuntime(engine:engine,data:data,client:"original",
                            capMiB:2150,sharing:.whileConnected,ownerKey:key)
        }
        var winners: [MicaRuntime] = []
        for client in clients {
            do {
                let hello = try await client.ready()
                guard hello.shared == true, hello.rejoined == rejoining, hello.supports("manage"),
                      hello.state.workers == (rejoining ? 1 : 0) else { throw CocoaError(.coderInvalidValue) }
                winners.append(client)
            } catch let error as MicaError {
                guard [.startup,.forbidden,.disconnected].contains(error.code) else { throw error }
                client.close()
            }
        }
        guard winners.count==1 else { throw MicaError("Expected one exclusive owner") }
        return winners[0]
    }

    @MainActor static func run(_ engine: URL, _ data: URL) async throws {
        let key = OwnerKey()
        let saved = try JSONEncoder().encode(key)
        let original = try await compete(engine:engine,data:data,key:key,rejoining:false)
        defer { original.close() }
        let grant = try await original.invite(name:"guest",scopes:[.chat],seconds:90)
        let guest = try MicaRuntime(invitation:grant)
        defer { guest.close() }
        _ = try await guest.ready()
        _ = try await original.warm()
        original.close()
        let restored = try JSONDecoder().decode(OwnerKey.self,from:saved)
        let owner = try await compete(engine:engine,data:data,key:restored,rejoining:true)
        defer { owner.close() }
        var replied = false
        for try await p in try await guest.chat([.init(.user,"你好！")],options:.init(maxTokens:24,temperature:0)) {
            if p.event == .done {
                replied = p.cold == false && !(p.text ?? "").isEmpty
            }
        }
        guard replied, try await owner.revoke("guest"), try await owner.releaseIdle().workers==0
        else { throw MicaError("Owner could not manage the existing worker") }
        owner.close()
        let fd = Darwin.open(data.path,O_RDONLY | O_DIRECTORY)
        guard fd >= 0 else { throw MicaError("Unexpected library") }
        defer { Darwin.close(fd) }
        for _ in 0..<300 {
            if flock(fd,LOCK_EX | LOCK_NB)==0 { return }
            try await Task.sleep(nanoseconds:40_000_000)
        }
        throw MicaError("Library remained busy after final owner closed")
    }

    @MainActor static func main() async {
        do {
            let engine = URL(fileURLWithPath:CommandLine.arguments[1])
            let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            try FileManager.default.createDirectory(at:folder,withIntermediateDirectories:false)
            defer { try? FileManager.default.removeItem(at:folder) }
            for i in 1...3 {
                try await run(engine,folder.appendingPathComponent("library\(i)"))
                print("PASS concurrent launch, keyed rejoin, one warm worker, revocation and release",i)
            }
        } catch {
            print("FAILED",error)
            exit(1)
        }
    }
}
