import Foundation
import AVFoundation

/// Serialized local synthesis for short, interactive utterances. No microphone,
/// speaker, filesystem path or playback device. Only signed 16-bit PCM leaves here.
final class VoiceStream {
    struct Request: Decodable {
        let id, voice, text: String
        let rate: Int
    }

    private let synth = AVSpeechSynthesizer()
    private let installed = AVSpeechSynthesisVoice.speechVoices().filter {
        !$0.voiceTraits.contains(.isPersonalVoice) && !$0.identifier.isEmpty
    }
    private var live: PCMStream?

    func read() {
        // Wait for the next utterance without blocking the synthesizer's run loop.
        DispatchQueue.global(qos: .userInitiated).async { [self] in
            guard let line = readLine() else { exit(0) }
            guard line.utf8.count <= 8192,
                  let request = try? JSONDecoder().decode(Request.self, from: Data(line.utf8)),
                  request.id.count == 32, request.id.allSatisfy(\.isHexDigit),
                  !request.text.isEmpty, request.text.unicodeScalars.count <= 1024,
                  (100...310).contains(request.rate) else { exit(2) }
            DispatchQueue.main.async { self.speak(request) }
        }
    }

    private func speak(_ request: Request) {
        let voice: AVSpeechSynthesisVoice?
        if request.voice.hasPrefix("apple:") {
            voice = installed.first { "apple:" + $0.identifier == request.voice }
        } else {
            let suffix = "." + request.voice.lowercased()
            let choices = installed.filter { $0.name == request.voice || $0.identifier.lowercased().hasSuffix(suffix) }
            voice = choices.first { $0.identifier.contains(".compact.") } ?? choices.first
        }
        guard let voice, live == nil else { exit(2) }
        let utterance = AVSpeechUtterance(string: request.text)
        utterance.voice = voice
        utterance.rate = min(AVSpeechUtteranceMaximumSpeechRate,
                             max(AVSpeechUtteranceMinimumSpeechRate,
                                 AVSpeechUtteranceDefaultSpeechRate * Float(request.rate) / 190))
        let stream = PCMStream(request.id) { [weak self] in
            self?.live = nil
            self?.read()
        }
        live = stream
        synth.delegate = stream
        synth.write(utterance) { buffer in stream.consume(buffer) }
    }
}

private final class PCMStream: NSObject, AVSpeechSynthesizerDelegate {
    private let identifier: String
    private let next: () -> Void
    private let lock = NSLock()
    private let target = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 24_000,
                                       channels: 1, interleaved: true)!
    private var converter: AVAudioConverter?
    private var finished = false
    private var frames = 0
    private var samples = Data()
    private var first = true
    init(_ id: String, next: @escaping () -> Void) {
        self.identifier = id
        self.next = next
    }

    private func send(_ pcm: Data?) {
        var message: [String: Any] = ["id": identifier, "samples": frames,
                                      "event": pcm == nil ? "end" : "chunk"]
        if let pcm { message["pcm"] = pcm.base64EncodedString() }
        do {
            var data = try JSONSerialization.data(withJSONObject: message)
            data.append(10)
            try FileHandle.standardOutput.write(contentsOf: data)
        } catch { exit(7) }
    }

    private func convert(_ input: AVAudioPCMBuffer?) {
        guard let converter else { exit(3) }
        var pending = input
        while true {
            guard let output = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: 2400) else { exit(3) }
            var error: NSError?
            let status = converter.convert(to: output, error: &error) { _, state in
                if let data = pending {
                    pending = nil
                    state.pointee = .haveData
                    return data
                }
                state.pointee = input == nil ? .endOfStream : .noDataNow
                return nil
            }
            guard status != .error && error == nil else { exit(4) }
            if output.frameLength > 0 {
                guard let samples = output.int16ChannelData?[0] else { exit(4) }
                frames += Int(output.frameLength)
                guard frames <= 120*24_000 else { exit(4) }
                self.samples.append(Data(bytes: samples, count: Int(output.frameLength)*2))
                // First packet at ~20 ms of audio, then ~100 ms to bound IPC and playback overhead.
                if self.samples.count >= (first ? 960 : 4800) {
                    send(self.samples)
                    first = false
                    self.samples.removeAll(keepingCapacity: true)
                }
            }
            if status != .haveData || output.frameLength == 0 { return }
        }
    }

    func consume(_ buffer: AVAudioBuffer) {
        guard let audio = buffer as? AVAudioPCMBuffer else { exit(3) }
        guard audio.frameLength > 0 else { finish(); return }
        lock.lock()
        defer { lock.unlock() }
        guard !finished else { return }
        if converter == nil {
            converter = AVAudioConverter(from: audio.format, to: target)
        }
        guard converter?.inputFormat == audio.format else { exit(3) }
        convert(audio)
    }

    private func finish() {
        lock.lock()
        defer { lock.unlock() }
        guard !finished else { return }
        finished = true
        if converter != nil { convert(nil) }
        guard frames > 0 else { exit(5) }
        if !samples.isEmpty { send(samples) }
        send(nil)
        DispatchQueue.main.async(execute: next)
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        finish()
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) {
        exit(6)
    }
}
