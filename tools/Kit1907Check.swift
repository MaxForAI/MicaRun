import Foundation

// A real Swift host, two guest sessions and a loopback HTTP client. No user library.
@main struct Kit1907Check {
    @MainActor static func main() async {
        do { try await run() }
        catch { print("Check failed",error.localizedDescription); exit(1) }
    }

    static func request(_ server: LocalEndpoint, _ path: String,
                        _ body: [String:String]? = nil) async throws -> [String:Any] {
        var r = URLRequest(url:server.baseURL.appendingPathComponent(path),timeoutInterval:10)
        r.setValue("Bearer \(server.accessKey)",forHTTPHeaderField:"Authorization")
        r.setValue(String(repeating:"a",count:64),forHTTPHeaderField:"X-MicaRun-Job-Key")
        if let body {
            r.httpMethod = "POST"
            r.httpBody = try JSONSerialization.data(withJSONObject:body)
            r.setValue("application/json",forHTTPHeaderField:"Content-Type")
        }
        let (data,response) = try await URLSession.shared.data(for:r)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              let json = try JSONSerialization.jsonObject(with:data) as? [String:Any] else {
            throw MicaError("Loopback \(path) failed")
        }
        return json
    }

    @MainActor static func run() async throws {
        guard (2...3).contains(CommandLine.arguments.count) else { throw MicaError("Expected a staged engine path") }
        let temp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let engine = URL(fileURLWithPath:CommandLine.arguments[1])
        let host = try MicaRuntime(engine:engine,data:temp,client:"Host",sharing:.whileConnected)
        defer {
            host.close()
            try? FileManager.default.removeItem(at:temp)
        }
        let info = try await host.ready()
        guard info.supports("clientLimits"), info.supports("comparePrecision"),
              info.supports("storageStatus") else { throw MicaError("Missing SDK capabilities") }
        let budget = try await host.setStorageBudget(limitMiB:2048,approved:true)
        let report = try await host.storageStatus()
        guard report.limitMiB == 2048, budget.candidates.isEmpty, !report.budgetInvalid,
              report.sizes.values.reduce(0,+) == report.totalBytes else { throw MicaError("Storage mismatch") }
        print("PASS storage")
        let small = try MicaRuntime(invitation:try await host.invite(
            name:"Small",scopes:[.chat],maxQueued:1,memoryMiB:128))
        defer { small.close() }
        let writer = try MicaRuntime(invitation:try await host.invite(
            name:"Writer",scopes:[.chat],maxQueued:2,memoryMiB:3072))
        defer { writer.close() }
        let model = "gemma3-270m-dwq"
        let low = try await small.estimateTask(.chat,model:model)
        let smallState = try await small.status()
        guard low.action == "reject", low.code == "clientMemory",
              smallState.usage?.maxQueued == 1, smallState.clients == nil,
              smallState.usage?.memoryLimitBytes == 128*1048576 else { throw MicaError("Guest limits") }
        print("PASS guest budget and visibility")
        guard !(try await small.ready()).supports("storageClean") else { throw MicaError("Guest has storage access") }
        let api = try await host.startLocalAPI(jobsPerKey:3,maxQueued:2,memoryMiB:128)
        let web = try await request(api,"runtime/estimate",["kind":"chat","model":model])
        let webState = try await request(api,"runtime")
        guard web["code"] as? String == "clientMemory", web["action"] as? String == "reject",
              let usage = webState["usage"] as? [String:Any], usage["maxQueued"] as? Int == 2,
              usage["memoryLimitBytes"] as? Int == 128*1048576, webState["clients"] == nil else {
            throw MicaError("HTTP limits")
        }
        print("PASS HTTP budget and visibility")
        let prompt = [ChatMessage(.user,"Say hello in one short sentence.")]
        let options = ChatOptions(model:model,maxTokens:24,temperature:0)
        let quote = try await writer.estimate(prompt,options:options)
        guard quote.action == "run", quote.contextChecked == true else { throw MicaError("Swift estimate") }
        var streamed = ""
        var completed = false
        for try await event in try await writer.chat(prompt,options:options) {
            if event.event == .delta { streamed += event.text ?? "" }
            if event.event == .done {
                completed = !streamed.isEmpty && streamed == event.text && quote.promptTokens == event.promptTokens
            }
        }
        let status = try await writer.status()
        let others = try await small.status()
        let owner = try await host.status()
        guard completed, status.usage?.done == 1, status.usage?.maxQueued == 2,
              status.clients == nil, others.usage?.done == 0,
              let tokens = status.usage?.outputTokens, tokens > 0,
              owner.clients?.first(where:{$0.name == "Writer"})?.outputTokens == tokens else {
            throw MicaError("Guest accounting or stream mismatch")
        }
        try await host.stopLocalAPI()
        _ = try await host.releaseIdle()
        print("PASS embedded stream, private usage and owner totals",tokens,"tokens")
        if CommandLine.arguments.count == 3 {
            let source = URL(fileURLWithPath:CommandLine.arguments[2])
            let initial = try await host.setStorageBudget(limitMiB:128,approved:true)
            var refused = false
            do { _ = try await host.importLocal(source,approved:true) } catch is MicaError { refused = true }
            let after = try await host.storageStatus()
            guard refused, after.modelBytes == initial.modelBytes else { throw MicaError("Over-budget import") }
            _ = try await host.setStorageBudget(limitMiB:2048,approved:true)
            let id = try await host.importLocal(source,approved:true)
            guard let fixture = host.models.first(where: { $0.id == id }),
                  fixture.kind == "chat", !fixture.bundled, fixture.bits.contains(4),
                  fixture.kv8 == true else { throw MicaError("The imported fixture lacks 4-bit chat or KV8 support") }
            let count = try await host.storageStatus()
            guard count.modelBytes > 300_000_000 else { throw MicaError("Import not counted") }
            print("PASS import budget and retry",count.modelBytes,"bytes")
            var finished = false
            for try await event in try await host.evaluate(id,compare:true,approved:true) {
                if let progress = event.assessmentProgress {
                    guard progress.compare == true, progress.total == 48 else { throw MicaError("Progress format") }
                }
                if let result = event.assessment?.comparison {
                    guard result.sourceBits == 4, result.context == 2048,
                          result.profiles.count == 2, result.profiles["compact"]?.count == 4,
                          result.profiles["regular"]?["en"]?.tested.count == 6 else {
                        throw MicaError("Bad comparison packet")
                    }
                    finished = true
                }
            }
            guard finished else { throw MicaError("Missing matched precision report") }
            print("PASS 48 Swift matched language checks")
        }
    }
}
