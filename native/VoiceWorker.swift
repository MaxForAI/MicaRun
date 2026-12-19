// Resolve installed Apple voices by identifier, including localized names and quality variants.
import Foundation
import AVFoundation

@main
struct VoiceWorker {
    static func main() throws {
        let args = CommandLine.arguments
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
        var output: AVAudioFile?
        let path = URL(fileURLWithPath:args[4])
        synthesizer.write(utterance) { buffer in
            guard let audio = buffer as? AVAudioPCMBuffer else { exit(3) }
            if audio.frameLength == 0 {
                guard let file = output, file.length > 0 else { exit(4) }
                output = nil
                DispatchQueue.main.async { exit(0) }
                return
            }
            do {
                if output == nil {
                    output = try AVAudioFile(forWriting:path, settings:audio.format.settings,
                                             commonFormat:audio.format.commonFormat,
                                             interleaved:audio.format.isInterleaved)
                }
                try output?.write(from:audio)
            } catch { exit(5) }
        }
        withExtendedLifetime(synthesizer) { RunLoop.main.run() }
    }
}
