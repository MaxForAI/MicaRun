// Resolve installed Apple voices by identifier, including localized names and quality variants.
import Foundation
import AVFoundation

@main
struct VoiceWorker {
    static func main() throws {
        let args = CommandLine.arguments
        if args.count == 2 && args[1] == "--stream" {
            let stream = VoiceStream()
            stream.read()
            withExtendedLifetime(stream) { RunLoop.main.run() }
            return
        }
        if args.count == 2 && args[1] == "--list" {
            let voices = AVSpeechSynthesisVoice.speechVoices().filter { voice in
                !voice.voiceTraits.contains(.isPersonalVoice) && !voice.identifier.isEmpty
            }.map { voice -> [String:Any] in
                ["voice":"apple:"+voice.identifier,"name":voice.name,
                 "language":voice.language,"quality":voice.quality.rawValue]
            }
            FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject:voices))
            return
        }
        guard args.count == 5, let rate = Int(args[2]), (100...310).contains(rate),
              let voice = AVSpeechSynthesisVoice(identifier:args[1]),
              voice.identifier == args[1], !voice.voiceTraits.contains(.isPersonalVoice),
              AVSpeechSynthesisVoice.speechVoices().contains(where: { $0.identifier == args[1] })
        else { exit(2) }
        let text = try String(contentsOfFile:args[3],encoding:.utf8)
        guard !text.isEmpty, text.unicodeScalars.count <= 5000 else { exit(2) }
        let utterance = AVSpeechUtterance(string:text)
        utterance.voice = voice
        utterance.rate = min(AVSpeechUtteranceMaximumSpeechRate,
                             max(AVSpeechUtteranceMinimumSpeechRate,
                                 AVSpeechUtteranceDefaultSpeechRate * Float(rate) / 190))
        let synthesizer = AVSpeechSynthesizer()
        let sink = SpeechFile(url:URL(fileURLWithPath:args[4]))
        synthesizer.delegate = sink
        synthesizer.write(utterance) { buffer in sink.consume(buffer) }
        withExtendedLifetime((synthesizer, sink)) { RunLoop.main.run() }
    }
}

// Some voices end with a nonempty final buffer and didFinish, others with
// a zero-length buffer. Close the file exactly once before reporting success.
private final class SpeechFile: NSObject, AVSpeechSynthesizerDelegate {
    private let path: URL
    private let lock = NSLock()
    private var output: AVAudioFile?
    private var finished = false
    private var frames: Int64 = 0

    init(url: URL) { path = url }

    func consume(_ buffer: AVAudioBuffer) {
        guard let audio = buffer as? AVAudioPCMBuffer else { exit(3) }
        guard audio.frameLength > 0 else { finish(); return }
        lock.lock()
        defer { lock.unlock() }
        guard !finished else { return }
        do {
            if output == nil {
                output = try AVAudioFile(forWriting:path, settings:audio.format.settings,
                                         commonFormat:audio.format.commonFormat,
                                         interleaved:audio.format.isInterleaved)
            }
            try output?.write(from:audio)
            frames += Int64(audio.frameLength)
        } catch { exit(5) }
    }

    private func finish() {
        lock.lock()
        defer { lock.unlock() }
        guard !finished else { return }
        finished = true
        output = nil
        let status: Int32 = frames > 0 ? 0 : 4
        DispatchQueue.main.async { exit(status) }
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        finish()
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) {
        exit(6)
    }
}
