import Foundation
import Darwin

@main enum SavedJobsCheck {
    static func check(_ value: Bool, _ reason: String) throws {
        if !value { throw MicaError(reason) }
    }

    @MainActor static func wait(_ client: MicaRuntime, _ id: String,
                                until: (SavedJob) -> Bool) async throws -> SavedJob {
        let started = ProcessInfo.processInfo.systemUptime
        while ProcessInfo.processInfo.systemUptime - started < 80 {
            let progress = try await client.job(id)
            if until(progress) { return progress }
            if ["failed", "cancelled", "completed"].contains(progress.status) {
                throw MicaError("Unexpected job \(progress.status) \(progress.error ?? "")")
            }
            try await Task.sleep(nanoseconds: 12_000_000)
        }
        throw MicaError("Timed out waiting for job")
    }

    static func release(_ path: URL) async throws {
        let fd = Darwin.open(path.path, O_DIRECTORY | O_RDONLY)
        try check(fd >= 0, "Missing library")
        defer { Darwin.close(fd) }
        for _ in 0..<500 {
            if flock(fd, LOCK_EX | LOCK_NB) == 0 { return }
            try await Task.sleep(nanoseconds: 40_000_000)
        }
        throw MicaError("Library not released")
    }

    @MainActor static func guest(_ host: MicaRuntime, _ key: JobKey) async throws -> MicaRuntime {
        let token = try await host.invite(name: "writer", scopes: [.chat, .jobs], seconds: 180)
        let connection = try MicaRuntime(invitation: token)
        try await connection.openJobs(key:key)
        return connection
    }

    @MainActor static func main() async throws {
        let engine = URL(fileURLWithPath:CommandLine.arguments[1])
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let key = JobKey()
        let prompt = [ChatMessage(.user, String(repeating:"春天来了，树上长出了新叶子。", count:60)
                                  + "\n请用中文写一首关于春天的长诗，多写一些。")]
        let chat = ChatOptions(model:"gemma3-270m-dwq", precision:.bits(4), maxTokens:192, temperature:0)
        let first = try MicaRuntime(engine:engine, data:dir, client:"editor", sharing:.whileConnected)
        let writer = try await guest(first, key)
        var reference = ""
        for try await packet in try await first.chat(prompt, options:chat) where packet.event == .done {
            reference = packet.text ?? ""
        }
        try check(!reference.isEmpty, "Missing uninterrupted result")
        let job = try await writer.enqueueChat(prompt, options:chat, approved:true)
        let cursor = try await wait(writer, job.id) { ($0.cursor ?? 0) >= 4 && $0.status == "running" }
        try await first.openJobs()
        try check(try await first.jobs().isEmpty, "Unexpected cross-client jobs")
        do {
            _ = try await first.job(job.id, action:.cancel)
            throw MicaError("Cross-client cancel")
        } catch let error as MicaError where error.code == .unavailable {}
        // Shut down both applications during decode. The host must release the
        // directory and the new process must start paused, without auto-inference.
        writer.close()
        first.close()
        try await release(dir)
        let impostorHost = try MicaRuntime(engine:engine, data:dir, client:"editor")
        let impostor = try await guest(impostorHost, JobKey())
        try check(try await impostor.jobs().isEmpty, "Same label bypassed key")
        impostor.close()
        impostorHost.close()
        try await release(dir)

        let next = try MicaRuntime(engine:engine, data:dir, client:"editor")
        let restored = try await guest(next, key)
        let paused = try await restored.job(job.id)
        try check(paused.status == "paused" && (paused.cursor ?? 0) >= (cursor.cursor ?? 0), "Missing progress")
        try check(try await next.status().workers == 0, "Saved job auto-started")
        _ = try await restored.job(job.id, action:.resume)
        let complete = try await wait(restored, job.id) { $0.status == "completed" }
        var output = Data()
        try await restored.readJob(job.id) { output.append($0) }
        let value = try JSONSerialization.jsonObject(with:output) as? [String:Any]
        let choices = value?["choices"] as? [[String:Any]]
        let actual = (choices?.first?["message"] as? [String:Any])?["content"] as? String
        try check(actual == reference && output.count == complete.size, "Resumed reply differs")
        try await restored.deleteJob(job.id)
        try check(try await restored.jobs().isEmpty, "Removal failed")
        print("PASS committed tokens", paused.cursor ?? 0, "of", complete.cursor ?? 0,
              "exact restart match, private scopes and cleanup")

        let extra = try await restored.enqueueChat(prompt, options:chat, approved:true)
        _ = try await restored.job(extra.id, action:.pause)
        _ = try await wait(restored, extra.id) { $0.status == "paused" }
        _ = try await restored.job(extra.id, action:.cancel)
        try check(try await restored.job(extra.id).status == "cancelled", "Cancellation failed")
        try await restored.deleteJob(extra.id)
        try await next.openJobs()
        if next.info?.supports("tts") == true {
            let say = try await next.enqueueSpeech(String(repeating:"Good morning. ",count:8), approved:true)
            let wav = try await wait(next, say.id) { $0.status == "completed" }
            var bytes = 0, parts = 0
            try await next.readJob(say.id) {
                if bytes == 0 { try check($0.starts(with: Data("RIFF".utf8)), "Not a WAV") }
                bytes += $0.count
                parts += 1
            }
            try check(parts > 1 && bytes == wav.size, "Bad chunk offsets")
            try await next.deleteJob(say.id)
            print("PASS WAV job", parts, "chunks", bytes, "bytes")
        }
        restored.close()
        next.close()
        try await release(dir)
        print("PASS pause, cancel, delete and final lease release")
    }
}
