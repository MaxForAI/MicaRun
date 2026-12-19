// Run only with UI_CHECKS so the hardware output stays muted.
#if UI_CHECKS
import Foundation

@main
struct LiveSpeechCheck {
    static func block(_ offset: Int, _ n: Int, _ rate: Int) -> Message {
        let pcm = (0..<n).map { Int16((($0+offset)%64 - 32) * 75).littleEndian }
        return ["event":"audio", "id":"voice", "rate":rate, "offset":offset,
                "pcm":pcm.withUnsafeBytes { Data($0) }.base64EncodedString()]
    }

    static func wait(_ milliseconds: Int) async throws {
        try await Task.sleep(nanoseconds:UInt64(milliseconds)*1_000_000)
    }

    @MainActor
    static func slowSpeech(_ cache:URL, rate:Int, times:[Int], ends:[Int],
                           text:String = "你好，今天天气很好，我们一起去公园散步。") async throws {
        // Replay the packet timing of a busy M3 Pro with the same synthetic
        // signal for both policies. No model download and no audible output.
        precondition(times.count == ends.count && !times.isEmpty)
        var states = [Message(),Message()]
        let players = (0...1).map { index in
            LiveSpeech(id:"voice", cache:cache, text:text,
                       smooth:index==1) { states[index] = $0 }
        }
        var offset = 0
        let start = ProcessInfo.processInfo.systemUptime
        for (at,end) in zip(times,ends) {
            let elapsed = Int(1000*(ProcessInfo.processInfo.systemUptime-start))
            if elapsed < at { try await wait(at-elapsed) }
            while offset < end {
                let count = min(24576,end-offset)
                let msg = block(offset,count,rate)
                for p in players { p.receive(msg) }
                offset += count
            }
        }
        for p in players { p.receive(["event":"done","id":"voice"]) }
        for _ in 1...70 {
            if states.allSatisfy({ $0["phase"] as? String == "drained" }) { break }
            try await wait(100)
        }
        for item in states {
            precondition(item["phase"] as? String == "drained" && item["received"] as? Int == ends.last)
        }
        let immediate = states[0]["firstSignalMs"] as! Int
        let buffered = states[1]["firstSignalMs"] as! Int
        precondition(0 < immediate && immediate < buffered && buffered < times.last!)
        precondition((states[0]["stalls"] as! Int)>0 && states[1]["stalls"] as? Int == 0)
        print("PASS same slow trace, immediate and buffered playback", rate, states)
    }

    @MainActor
    static func main() async throws {
        let cache = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at:cache, withIntermediateDirectories:true)
        defer { try? FileManager.default.removeItem(at:cache) }
        let done: Message = ["id":"voice","event":"done"]
        var heldState: Message = [:]
        let held = LiveSpeech(id:"voice",cache:cache,text:"暂停后继续",smooth:false) { heldState = $0 }
        held.receive(block(0,12000,24000))
        try await wait(110)
        held.setSuspended(true)
        held.receive(block(12000,12000,24000))
        held.receive(done)
        try await wait(1200)
        precondition(held.activeForRestart && heldState["phase"] as? String == "paused")
        held.setSuspended(false)
        try await wait(1400)
        precondition(heldState["phase"] as? String == "drained" && heldState["received"] as? Int == 24000)
        precondition(heldState["stalls"] as? Int == 0 && !held.activeForRestart)
        print("PASS 24000 Hz paused preview held the buffered tail and drained once")
        for rate in [44100,48000] {
            let part = rate/5
            var latest: Message = [:]
            var phases: [String] = []
            func preview(smooth: Bool = false) -> LiveSpeech {
                LiveSpeech(id:"voice", cache:cache, text:"今天一起去公园散步。", smooth:smooth) { item in
                    latest = item
                    phases.append(item["phase"] as! String)
                }
            }

            let voice = preview()
            voice.receive(block(0, part, rate))
            for _ in 1...70 {
                if phases.last == "playing" { break }
                try await wait(10)
            }
            precondition(phases.last == "playing", "Failed to render \(phases)")
            try await wait(400)
            precondition(phases.last == "buffering")
            for i in 1...4 { voice.receive(block(i*part, part, rate)) }
            voice.receive(done)
            try await wait(1200)
            precondition(phases.last == "drained" && latest["received"] as? Int == rate)
            precondition(latest["stalls"] as? Int == 1 && (latest["firstSignalMs"] as! Int)>0)
            print("PASS \(rate) Hz, active graph, rebuffer, final tail", latest)

            let smooth = preview(smooth:true)
            smooth.receive(block(0, part, rate))
            try await wait(80)
            precondition(phases.last == "buffering")
            for i in 1...18 { smooth.receive(block(i*part, part, rate)) }
            smooth.receive(done)
            try await wait(350)
            precondition(phases.last == "playing")
            try await wait(3970)
            precondition(phases.last == "drained" && latest["received"] as? Int == 19*part)
            precondition(latest["stalls"] as? Int == 0 && (latest["firstSignalMs"] as! Int)>0)
            print("PASS \(rate) Hz, smooth playback, spooled tail", latest)

            let cancel = preview()
            cancel.receive(block(0, part, rate))
            cancel.cancel("other")
            try await wait(80)
            cancel.cancel("voice")
            cancel.receive(block(part, part, rate))
            cancel.receive(done)
            try await wait(380)
            precondition(phases.last == "stopped" && latest["received"] as? Int == part)
            let invalid = preview()
            invalid.receive(block(5, part, rate))
            precondition(phases.last == "unavailable")
            let files = try FileManager.default.contentsOfDirectory(atPath:cache.path)
            precondition(files.isEmpty)
            print("PASS \(rate) Hz, cancel, ignore late data, reject gaps and clean up")
        }
        try await slowSpeech(cache,rate:48000,
            times:[0,1571,3117,4635,7289,10111],
            ends:[30720,69120,107520,145920,184320,222728])
        try await slowSpeech(cache,rate:44100,
            times:[0,1947,4026,6512,8684,10885,13077,15731,16209],
            ends:[12288,45056,77824,110592,143360,176128,208896,241664,247808])
        // The first three intervals were followed by a four-second gap.
        try await slowSpeech(cache,rate:48000,
            times:[0,1725,2510,4161,8335,9741,10692],
            ends:[30720,69120,107520,145920,184320,222720,261128],
            text:"Today is a beautiful day. Let's take a walk in the park.")
    }
}
#endif
