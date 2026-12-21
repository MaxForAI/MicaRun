import Foundation
import MicaRunKit

@main struct CLI {
    @MainActor static func main() async {
        do {
            var args = Array(CommandLine.arguments.dropFirst())
            func take(_ flag: String) -> String? {
                guard let i = args.firstIndex(of: flag), i+1 < args.count else { return nil }
                let value = args[i+1]
                args.removeSubrange(i...i+1)
                return value
            }
            let engine = URL(fileURLWithPath: take("--engine") ?? "dist/MicaRunKit/engine")
            let folder = take("--data").map { URL(fileURLWithPath: $0) }
                ?? FileManager.default.homeDirectoryForCurrentUser
                    .appendingPathComponent("Library/Application Support/MicaRunKit CLI")
            let model = take("--model") ?? "auto"
            let cmd = args.first ?? "status"
            let text = args.dropFirst().joined(separator: " ")
            let kit = try MicaRuntime(engine: engine, data: folder, client: "micactl")
            defer { kit.close() }
            let info = try await kit.ready()
            switch cmd {
            case "status":
                print("MicaRun \(info.version) · \(info.state.workers) workers")
                for m in info.models { print(m.kind, m.id, m.bits, m.title) }
            case "ask":
                let chat = try await kit.chat([ChatMessage(.user, text)], options: .init(model: model))
                for try await packet in chat where packet.event == .delta {
                    FileHandle.standardOutput.write(Data((packet.text ?? "").utf8))
                }
                print()
            case "transcribe":
                let result = try await kit.transcribe(URL(fileURLWithPath: text))
                print(result.text ?? "")
            case "measure":
                try await Timing.run(kit, model: model)
            case "check":
                try await check(kit)
            default:
                throw MicaError("micactl [--engine DIR] [--data DIR] [--model MODEL] status | ask TEXT | transcribe FILE | check | measure")
            }
        } catch {
            FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
            exit(1)
        }
    }

    @MainActor static func check(_ kit: MicaRuntime) async throws {
        let prompt = [ChatMessage(.user, "你好，请用一句中文打招呼。")]
        let plan = try await kit.estimate(prompt)
        let initial = try await kit.status()
        guard initial.workers == 0, plan.action == "run" else { throw MicaError("Unexpected cold state") }
        let warmed = try await kit.warm(model: plan.model)
        guard warmed.model == plan.model else { throw MicaError("Wrong model") }
        let invite = try await kit.invite(name: "second-app", scopes: [.chat])
        let guest = try MicaRuntime(invitation: invite)
        defer { guest.close() }
        let guestInfo = try await guest.ready()
        guard guestInfo.capabilities == ["chat"] else { throw MicaError("Bad grant") }
        var text = "", finished = false
        for try await p in try await guest.chat(prompt, options: .init(maxTokens: 40, temperature: 0)) {
            if let delta = p.text, p.event == .delta { text += delta }
            if p.event == .done { finished = p.text == text && p.cold == false }
        }
        guard !text.isEmpty, finished else { throw MicaError("Missing deltas") }
        print("PASS guest stream", text)
        let active = try await kit.status()
        guard active.clients?.count == 2, try await kit.revoke(invite.name) else {
            throw MicaError("Revocation failed")
        }
        // A cold voice cannot be ready within a millisecond. No late audio
        // from this cancelled request may be delivered to the next consumer.
        do {
            let absent = try await kit.speak("测试超时。", options: .init(firstAudioTimeout: 0.001))
            for try await p in absent where p.event == .audio { throw MicaError("Unexpected audio") }
            throw MicaError("A missing first packet did not time out")
        } catch let error as MicaError where error.message.contains("超时") {}
        print("PASS first audio deadline and cancellation")
        var frames = 0
        for try await p in try await kit.speak("本地语音测试。") where p.event == .audio {
            guard p.offset == frames, let data = p.pcm, p.rate == 24000 else { throw MicaError("PCM gap") }
            frames += data.count / 2
        }
        guard frames > 1000 else { throw MicaError("Missing PCM") }
        let clean = try await kit.releaseIdle()
        guard clean.workers == 0, clean.clients?.count == 1 else { throw MicaError("Worker or peer remains") }
        print("PASS scoped socket, PCM frames", frames, "workers", clean.workers)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let share = try await StatusShare.open(kit, seconds: 20, directory: dir)
        guard let ticket = StatusShare.available(in: dir).first else { throw MicaError("Missing ticket") }
        let observer = try MicaRuntime(invitation: ticket)
        defer { observer.close() }
        let monitoring = try await observer.ready()
        guard monitoring.capabilities == ["observe"], monitoring.models.isEmpty else {
            throw MicaError("Observer can see private capabilities")
        }
        do {
            _ = try await observer.releaseIdle()
            throw MicaError("Observer could manage resources")
        } catch let error as MicaError where error.message.contains("无权") {}
        share.end()
        try await Task.sleep(nanoseconds: 250_000_000)
        guard observer.isClosed, StatusShare.available(in: dir).isEmpty else {
            throw MicaError("Monitor survived revocation")
        }
        print("PASS explicitly shared status and live revocation")
    }
}
