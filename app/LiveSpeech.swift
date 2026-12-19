import Foundation
import AVFoundation

/// One local preview. PCM never traverses WebKit. The unlinked spool bounds
/// the number of audio buffers held in RAM when synthesis outruns playback.
final class LiveSpeech {
    private let engine = AVAudioEngine()
    private let player = AVAudioPlayerNode()
    private let send: (Message) -> Void
    private let id: String
    private let start = ProcessInfo.processInfo.systemUptime
    private let smooth: Bool
    private let estimated: Double
    private let cache: URL
    private var format: AVAudioFormat?
    private var writer: FileHandle?
    private var reader: FileHandle?
    private var received = 0
    private var scheduled = 0
    private var outstanding = 0
    private var rate = 0
    private var firstChunk = 0
    private var firstArrival = 0.0
    private var firstRender = 0
    private var stalls = 0
    private var phase = ""
    private var playing = false
    private var suspended = false
    private var ended = false
    private var closed = false
    var activeForRestart: Bool { !closed && (playing || outstanding > 0 || suspended) }
    private var probe: Timer?
    private var emptyAt: Double?
    private var change: NSObjectProtocol?
    #if UI_CHECKS
    private var signal = 0
    private var tapped = false
    #endif

    init(id: String, cache: URL, text: String, smooth: Bool, speed: Double = 1,
         send: @escaping (Message) -> Void) {
        self.id = id
        self.cache = cache
        self.smooth = smooth
        self.send = send
        // Full-width commas also introduce pauses in Mandarin. Fish scales
        // its output duration with the requested speaking speed.
        let cjk = text.unicodeScalars.filter {
            (0x3000...0x9fff).contains($0.value) || (0xff01...0xff60).contains($0.value)
        }.count
        let duration = Double(cjk)/3.7 + Double(max(0, text.count-cjk))/11
        estimated = max(1, duration / min(1.63, max(0.55, speed)))
    }

    private var now: Double { ProcessInfo.processInfo.systemUptime }
    private func status(_ name: String) {
        guard name != phase else { return }
        phase = name
        var item: Message = ["event":"liveSpeech", "id":id, "phase":name, "firstRenderMs":firstRender,
              "firstPacketMs":Int((firstArrival * 1000).rounded()), "stalls":stalls,
              "received":received, "sampleRate":rate]
        #if UI_CHECKS
        item["firstSignalMs"] = signal
        #endif
        send(item)
    }

    private func open(rate: Int) throws {
        guard [24000, 44100, 48000].contains(rate),
              let format = AVAudioFormat(standardFormatWithSampleRate:Double(rate), channels:1)
        else { throw CocoaError(.fileReadCorruptFile) }
        let device = engine.outputNode.outputFormat(forBus:0)
        guard device.sampleRate > 0, device.channelCount > 0 else {
            throw CocoaError(.featureUnsupported)
        }
        let url = cache.appendingPathComponent(UUID().uuidString + ".pcm")
        try Data().write(to:url, options:.withoutOverwriting)
        defer { try? FileManager.default.removeItem(at:url) }
        writer = try FileHandle(forWritingTo:url)
        reader = try FileHandle(forReadingFrom:url)
        self.format = format
        self.rate = rate
        engine.attach(player)
        engine.connect(player, to:engine.mainMixerNode, format:format)
        #if UI_CHECKS
        // Exercise the real graph without sending test speech to the speakers.
        engine.mainMixerNode.outputVolume = 0
        player.installTap(onBus:0, bufferSize:1024, format:nil) { [weak self] buffer, _ in
            guard let samples = buffer.floatChannelData?[0] else { return }
            let frames = UnsafeBufferPointer(start:samples, count:Int(buffer.frameLength))
            // -50 dBFS distinguishes a speech onset from a near-silent pre-roll.
            if frames.contains(where:{ abs($0) >= 104.0 / 32768.0 }) {
                let detected = ProcessInfo.processInfo.systemUptime
                DispatchQueue.main.async {
                    guard let self, !self.closed, self.signal == 0 else { return }
                    self.signal = Int(((detected-self.start)*1000).rounded())
                    // A muted UI check needs the onset while the audio is
                    // still active, including speech with a silent pre-roll.
                    if self.phase == "playing" {
                        self.phase = ""
                        self.status("playing")
                    }
                }
            }
        }
        tapped = true
        #endif
        engine.prepare()
        try engine.start()
        change = NotificationCenter.default.addObserver(forName:.AVAudioEngineConfigurationChange,
                                                        object:engine, queue:.main) { [weak self] _ in
            self?.stop("unavailable")
        }
    }

    /// Ignore late packets after a cancellation or a switch to another preview.
    func receive(_ item: Message) {
        guard !closed, item["id"] as? String == id, let event = item["event"] as? String else { return }
        do {
            switch event {
            case "audio":
                guard let offset = item["offset"] as? Int, offset == received, !ended,
                      let hz = item["rate"] as? Int, let b64 = item["pcm"] as? String,
                      let data = Data(base64Encoded:b64), !data.isEmpty,
                      data.count <= 49152, data.count % 2 == 0
                else { throw CocoaError(.fileReadCorruptFile) }
                if received == 0 {
                    firstArrival = now - start
                    firstChunk = data.count/2
                    try open(rate:hz)
                }
                guard rate == hz, let writer else { throw CocoaError(.fileReadCorruptFile) }
                try writer.write(contentsOf:data)
                if let emptyAt, now - emptyAt > 0.07 {
                    stalls += 1
                    playing = false
                }
                emptyAt = nil
                received += data.count/2
                try pump()
            case "done":
                ended = true
                try pump()
            case "cancelled", "failed":
                stop()
            default: break
            }
        } catch { stop("unavailable") }
    }

    private func ready() -> Bool {
        if ended || playing { return true }
        if !smooth && stalls == 0 { return true }
        // Estimate the reserve needed for the remaining text, excluding
        // startup and the first inference. After the first underrun, even a
        // low-latency preview should avoid repeatedly playing half a word.
        let ahead = Double(received - scheduled)/Double(rate)
        let seconds = Double(received-firstChunk)/Double(rate)
        guard seconds >= 0.4 else { return false }
        let throughput = seconds/max(0.01, now-start-firstArrival)
        let remaining = max(0, estimated - Double(scheduled)/Double(rate))
        // The first pair of bursts can be much faster than later bursts.
        // Leave some headroom for jitter and collect more than one interval.
        let reserve = remaining*max(0, 1-throughput*0.86) + 0.50
        // A few fast arrivals can hide the next long GPU wait. Keep a
        // larger fraction of slow utterances ready, tapering to zero once
        // the measured generator is comfortably faster than playback.
        let jitter = remaining * min(0.70, max(0, 1.5-throughput))
        let minimum = stalls == 0 ? 1.6 : min(Double(stalls)*2, 3)
        return ahead >= min(8, max(minimum, reserve, jitter))
    }

    // Keep buffered samples and the exact playback position during a manual
    // hold. A memory-pressure yield alone may continue draining the player.
    func setSuspended(_ hold: Bool) {
        guard !closed, suspended != hold else { return }
        suspended = hold
        emptyAt = nil
        if hold {
            if player.isPlaying { player.pause() }
            probe?.invalidate()
            probe = nil
            playing = false
            status("paused")
        } else if received > 0 || ended {
            do { try pump() } catch { stop("unavailable") }
        } else {
            status("buffering")
        }
    }

    private func pump() throws {
        guard !closed, !suspended else { return }
        if ended && outstanding == 0 && scheduled == received {
            stop(received == 0 ? "unavailable" : "drained")
            return
        }
        guard let reader, let format else { throw CocoaError(.fileReadUnknown) }
        guard outstanding > 0 || ready() else { status("buffering"); return }
        while scheduled < received && outstanding < rate*3 {
            let count = min(received-scheduled, rate/2, rate*3-outstanding)
            guard let data = try reader.read(upToCount:count*2), data.count == count*2,
                  let pcm = AVAudioPCMBuffer(pcmFormat:format, frameCapacity:AVAudioFrameCount(count)),
                  let samples = pcm.floatChannelData?[0] else { throw CocoaError(.fileReadCorruptFile) }
            pcm.frameLength = AVAudioFrameCount(count)
            data.withUnsafeBytes { bytes in
                for i in 0..<count {
                    let n = bytes.loadUnaligned(fromByteOffset:i*2, as:Int16.self)
                    samples[i] = Float(Int16(littleEndian:n))/32768
                }
            }
            scheduled += count
            outstanding += count
            player.scheduleBuffer(pcm, completionCallbackType:.dataPlayedBack) { [weak self] _ in
                // Stopping the player inside its own completion can deadlock.
                DispatchQueue.main.async { self?.completed(count) }
            }
        }
        if !playing && outstanding > 0 {
            playing = true
            if !player.isPlaying { player.play() }
            if firstRender > 0 {
                status("playing")
            } else if probe == nil {
                status("starting")
                let deadline = now + 5
                probe = Timer.scheduledTimer(withTimeInterval:0.01, repeats:true) { [weak self] _ in
                    guard let self else { return }
                    if self.now > deadline { self.stop("unavailable") }
                    else { self.checkRender() }
                }
            }
        }
    }

    private func checkRender() {
        guard !closed, !suspended, let nodeTime = player.lastRenderTime,
              let position = player.playerTime(forNodeTime:nodeTime), position.sampleTime > 0 else { return }
        probe?.invalidate()
        probe = nil
        firstRender = max(1, Int(((now-start)*1000).rounded()))
        status("playing")
    }

    private func completed(_ count: Int) {
        guard !closed else { return }
        if firstRender == 0 { checkRender() }
        outstanding -= count
        if !suspended && !ended && outstanding == 0 && scheduled == received {
            emptyAt = now
            DispatchQueue.main.asyncAfter(deadline:.now()+0.07) { [weak self] in
                guard let self, !self.closed, self.emptyAt != nil else { return }
                self.status("buffering")
            }
        }
        do { try pump() } catch { stop("unavailable") }
    }

    func cancel(_ task: String) {
        if task == id { stop() }
    }

    func stop(_ reason: String = "stopped") {
        guard !closed else { return }
        closed = true
        if let change { NotificationCenter.default.removeObserver(change) }
        probe?.invalidate()
        if format != nil {
            #if UI_CHECKS
            if tapped { player.removeTap(onBus:0) }
            #endif
            player.stop()
            engine.stop()
        }
        try? writer?.close()
        try? reader?.close()
        reader = nil
        writer = nil
        status(reason)
    }
}
