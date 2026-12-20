import AppKit
import AVFoundation
import AVKit
import UniformTypeIdentifiers

final class Media: NSObject, AVAudioRecorderDelegate, AVAudioPlayerDelegate, NSWindowDelegate {
    private var recorder: AVAudioRecorder?
    private var recordingID = ""
    private var wantsRecording = false
    private var player: AVAudioPlayer?
    private var heldPreview = false
    private var citationTimer:Timer?
    private(set) var live: LiveSpeech?
    private var files: [String: URL] = [:]
    private var movies = Set<String>()
    private var generated: [String:URL] = [:]
    private var preview: NSWindow?
    var busyForRestart: Bool {
        wantsRecording || recorder != nil || player?.isPlaying == true || heldPreview ||
            live?.activeForRestart == true || preview?.isVisible == true
    }
    private let cache: URL
    var send: ((Message) -> Void)?
    var push: ((Message) -> Void)?

    init(cache: URL) { self.cache = cache }

    func register(_ item: Message) {
        guard let id = item["id"] as? String, let path = item["path"] as? String else { return }
        let url = URL(fileURLWithPath: path).resolvingSymlinksInPath()
        guard url.path.hasPrefix(cache.resolvingSymlinksInPath().path + "/") else { return }
        if item["kind"] as? String == "generate", url.lastPathComponent == id + ".mp4" {
            generated[id] = url
        } else { files[id] = url }
    }

    func choose(_ url: URL, id: String, movie: Bool) {
        guard url.isFileURL, !id.isEmpty else { return }
        files[id] = url
        if movie { movies.insert(id) }
        send?(["event":movie ? "videoFile":"file", "id":id, "name":url.lastPathComponent])
    }

    func filePanel(in window: NSWindow, id: String, movie: Bool = false) {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = movie ? [.mpeg4Movie, .quickTimeMovie, UTType(filenameExtension:"m4v") ?? .mpeg4Movie]
                                          : [.audio, .wav, .mp3, .mpeg4Audio, .aiff]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.message = movie ? L("选择在本机分析的视频") : L("选择在本机转写的音频文件")
        panel.beginSheetModal(for: window) { [weak self] response in
            guard response == .OK, let url = panel.url else { return }
            self?.choose(url, id:id, movie:movie)
        }
    }

    func submit(_ message: Message) {
        var request = message
        guard var args = message["args"] as? Message, let file = args["file"] as? String,
              let url = files[file], movies.contains(file) == (message["kind"] as? String == "video") else {
            send?(["event":"failed", "id":message["id"] as? String ?? "", "message":L("请重新选择媒体文件。")])
            return
        }
        args["path"] = url.path
        request["args"] = args
        push?(request)
    }

    private func failure(_ description: String) {
        send?(["event":"error","message":description])
    }

    #if UI_CHECKS
    var syntheticInput: String?
    #endif

    func startRecording(_ id: String, meeting:Bool = false) {
        guard recorder == nil && !wantsRecording else { return }
        wantsRecording = true
        recordingID = id
        stopPlaying()
        #if UI_CHECKS
        if let source = syntheticInput {
            files[id] = files[source]
            send?(["event":"recording", "id":id])
            return
        }
        #endif
        AVCaptureDevice.requestAccess(for: .audio) { [weak self] granted in
            DispatchQueue.main.async {
                guard let self, self.wantsRecording, self.recordingID == id else { return }
                self.wantsRecording = false
                guard granted else {
                    self.send?(["event":"recordStopped"])
                    self.failure(L("麦克风不可用。可在系统设置的隐私与安全性中允许 MicaRun 使用麦克风，也可以导入音频。"))
                    return
                }
                let url = self.cache.appendingPathComponent(UUID().uuidString + ".m4a")
                let format: [String: Any] = [AVFormatIDKey:kAudioFormatMPEG4AAC, AVSampleRateKey: 24000,
                                             AVNumberOfChannelsKey:1, AVEncoderBitRateKey:64000]
                do {
                    self.recorder = try AVAudioRecorder(url: url, settings: format)
                    self.recorder?.delegate = self
                    guard self.recorder?.record(forDuration: meeting ? 7199 : 600) == true else { throw CocoaError(.fileWriteUnknown) }
                    self.send?(["event":"recording", "id":id])
                } catch {
                    self.recorder = nil
                    self.send?(["event":"recordStopped"])
                    self.failure(L("无法开始录音。请检查麦克风设备后重试。"))
                }
            }
        }
    }

    func stopRecording(discard: Bool = false) {
        wantsRecording = false
        #if UI_CHECKS
        if syntheticInput != nil {
            let id = recordingID
            recordingID = ""
            send?(["event":"recordStopped"])
            if !discard && !id.isEmpty {
                send?(["event":"file","id":id,"recorded":true,"name":"sample.wav"])
            }
            return
        }
        #endif
        if discard { recordingID = "" }
        if let recorder { recorder.stop() }
        else { send?(["event":"recordStopped"]) }
    }

    func audioRecorderDidFinishRecording(_ recorder: AVAudioRecorder, successfully flag: Bool) {
        let id = recordingID
        self.recorder = nil
        recordingID = ""
        send?(["event":"recordStopped","discarded":!flag || id.isEmpty])
        guard !id.isEmpty else { return }
        guard flag else { failure(L("录音没有保存，请重试。")); return }
        files[id] = recorder.url
        send?(["event":"file", "id":id, "name":L("麦克风录音.m4a"), "recorded":true])
    }

    func beginSpeech(_ id: String, text: String, smooth: Bool, speed: Double) {
        stopPlaying()
        live = LiveSpeech(id:id, cache:cache, text:text, smooth:smooth, speed:speed) { [weak self] item in
            if let phase = item["phase"] as? String, ["drained","stopped","unavailable"].contains(phase) {
                self?.live = nil
            }
            self?.send?(item)
        }
    }

    func playCitation(_ item:Message, archive:URL) {
        guard let path = item["path"] as? String, let key = item["key"] as? String,
              let index = item["index"] as? Int, let start = item["start"] as? Int,
              let end = item["end"] as? Int, start>=0, end>start, end<=7200000,
              key.range(of:"^[0-9a-f]{32}$",options:.regularExpression) != nil else { return }
        let file = URL(fileURLWithPath:path).resolvingSymlinksInPath()
        let session = cache.resolvingSymlinksInPath().path + "/"
        let saved = archive.resolvingSymlinksInPath().path + "/notes/" + key + "/"
        let stem = file.deletingPathExtension().lastPathComponent
        guard (file.path.hasPrefix(session) && stem == key) ||
              (file.path.hasPrefix(saved) && stem == "audio") else {
            failure(L("找不到原来的录音或文件已改变。"))
            return
        }
        stopPlaying()
        do {
            let sound = try AVAudioPlayer(contentsOf:file)
            guard Double(start)/1000 < sound.duration else { throw CocoaError(.fileReadCorruptFile) }
            sound.delegate = self
            player = sound
            sound.currentTime = Double(start)/1000
            #if UI_CHECKS
            if ProcessInfo.processInfo.environment["MICARUN_TEST_NOTES"] == "1" { sound.volume = 0 }
            #endif
            guard sound.play() else { throw CocoaError(.fileReadUnknown) }
            let limit = min(Double(end)/1000 + 0.15,sound.duration)
            citationTimer = Timer.scheduledTimer(withTimeInterval:0.05,repeats:true) { [weak self, weak sound] timer in
                guard let self, let sound, self.player === sound else { timer.invalidate(); return }
                if sound.currentTime >= limit { self.stopPlaying() }
            }
            send?(["event":"playing","id":"note-" + key + "-" + String(index),
                   "position":Int(sound.currentTime*1000)])
        } catch {
            stopPlaying()
            failure(L("音频播放失败，请检查输出设备。"))
        }
    }

    func play(_ id: String) {
        stopPlaying()
        guard let url = files[id] else { failure(L("音频已失效，请重新合成。")); return }
        do {
            player = try AVAudioPlayer(contentsOf: url)
            player?.delegate = self
            guard player?.play() == true else { throw CocoaError(.fileReadUnknown) }
            send?(["event":"playing","id":id])
        } catch {
            failure(L("音频播放失败，请检查输出设备。"))
        }
    }

    func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        if self.player === player { stopPlaying() }
    }

    func setSpeechSuspended(_ hold: Bool) {
        live?.setSuspended(hold)
        if hold && player?.isPlaying == true {
            heldPreview = true
            player?.pause()
        } else if !hold && heldPreview {
            heldPreview = false
            if player?.play() != true { stopPlaying() }
        }
    }

    func stopPlaying() {
        citationTimer?.invalidate()
        citationTimer = nil
        heldPreview = false
        live?.stop()
        live = nil
        player?.stop()
        player = nil
        send?(["event":"playing","id":""])
    }

    private func destination(in window:NSWindow, ext:String, write:@escaping (URL)->Void) {
        let name = "MicaRun." + ext
        #if UI_CHECKS
        if let dir = ProcessInfo.processInfo.environment["MICARUN_UI_CHECK"] {
            write(URL(fileURLWithPath:dir).appendingPathComponent(name))
            return
        }
        #endif
        let panel = NSSavePanel()
        panel.allowedContentTypes = [UTType(filenameExtension:ext) ?? .plainText]
        panel.nameFieldStringValue = name
        panel.beginSheetModal(for:window) { result in
            if result == .OK, let target = panel.url { write(target) }
        }
    }

    func exportJob(_ url:URL, in window:NSWindow) {
        let file = url.resolvingSymlinksInPath()
        guard file.path.hasPrefix(cache.resolvingSymlinksInPath().path + "/"),
              file.lastPathComponent.hasPrefix("export-"),
              ["mp4","wav","json"].contains(file.pathExtension) else { return }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [UTType(filenameExtension:file.pathExtension) ?? .data]
        panel.nameFieldStringValue = "MicaRun." + file.pathExtension
        panel.beginSheetModal(for:window) { [weak self] result in
            defer { try? FileManager.default.removeItem(at:file) }
            guard result == .OK, let target = panel.url else { return }
            do {
                try Data(contentsOf:file,options:.mappedIfSafe).write(to:target,options:.atomic)
                self?.send?(["event":"notice","message":L("文件已保存")])
            } catch { self?.failure(L("文本保存失败，请检查目录权限和磁盘空间。")) }
        }
    }

    func exportText(_ request:Message, in window:NSWindow) {
        guard let text = request["text"] as? String, !text.isEmpty, text.utf8.count <= 5*1024*1024,
              let ext = request["format"] as? String, ["srt","md"].contains(ext) else {
            failure(L("没有可保存的内容。"))
            return
        }
        destination(in:window, ext:ext) { [weak self] target in
            do {
                try text.write(to:target,atomically:true,encoding:.utf8)
                self?.send?(["event":"notice","message":L("文件已保存")])
            } catch { self?.failure(L("文本保存失败，请检查目录权限和磁盘空间。")) }
        }
    }

    func previewMovie(_ id: String) {
        guard let url = generated[id], FileManager.default.fileExists(atPath:url.path)
        else { failure(L("短片已不可用。")); return }
        preview?.close()
        let player = AVPlayerView(frame:NSRect(x:0, y:0, width:768, height:432))
        player.controlsStyle = .inline
        player.player = AVPlayer(url:url)
        let panel = NSWindow(contentRect:player.frame, styleMask:[.titled,.closable,.resizable],
                             backing:.buffered, defer:false)
        panel.title = L("MicaRun · 短片预览")
        panel.isReleasedWhenClosed = false
        panel.delegate = self
        panel.contentView = player
        panel.center()
        preview = panel
        panel.makeKeyAndOrderFront(nil)
        player.player?.play()
    }

    func windowWillClose(_ note: Notification) {
        guard let window = note.object as? NSWindow, window === preview else { return }
        (window.contentView as? AVPlayerView)?.player?.pause()
        preview = nil
    }

    func export(_ id: String, in window: NSWindow) {
        let isVideo = generated[id] != nil
        guard let url = generated[id] ?? files[id], isVideo || url.pathExtension == "wav"
        else { failure(L("没有可以保存的文件。")); return }
        let title = isVideo ? L("视频") : L("音频")
        destination(in:window, ext:isVideo ? "mp4" : "wav") { [weak self] target in
            do {
                try Data(contentsOf: url, options: .mappedIfSafe).write(to: target, options: .atomic)
                self?.send?(["event":"notice","message":title + L("已保存")])
            } catch { self?.failure(L("无法保存") + title + "。") }
        }
    }
}
