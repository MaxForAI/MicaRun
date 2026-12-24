import Foundation
import Darwin

typealias Message = [String: Any]

/// The UI speaks over private pipes. stdout is strictly UTF-8 JSON Lines.
final class Bridge {
    private let queue = DispatchQueue(label: "app.micarun.input")
    private let pipe = Pipe()
    private let output = Pipe()
    private let process = Process()
    private var closed = false
    var receive: ((Message) -> Void)?
    var exited: ((Int32) -> Void)?

    private(set) var dataDirectory = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/MicaRun", isDirectory:true)

    func start(at engine: URL, cache: URL) throws {
        signal(SIGPIPE, SIG_IGN)
        process.executableURL = engine.appendingPathComponent("python/bin/python3.13")
        process.arguments = ["-I", "-B", "-u", engine.appendingPathComponent("launch.py").path,
                             "--temp", cache.path]
        #if UI_CHECKS
        let testRoot = ["MICARUN_TEST_RECOVERY","MICARUN_TEST_1907"].contains { ProcessInfo.processInfo.environment[$0]=="1" } ?
            ProcessInfo.processInfo.environment["MICARUN_UI_CHECK"].map { URL(fileURLWithPath:$0) } : nil
        let isolated = (testRoot ?? cache).appendingPathComponent("QA-data")
        dataDirectory = isolated
        process.arguments?.append(contentsOf:["--data",isolated.path])
        if let packs = ProcessInfo.processInfo.environment["MICARUN_TEST_PACKS"] {
            let fm = FileManager.default
            for path in packs.split(separator:":") {
                let source = URL(fileURLWithPath:String(path), isDirectory:true)
                let target = isolated.appendingPathComponent("models").appendingPathComponent(source.lastPathComponent)
                try fm.createDirectory(at:target, withIntermediateDirectories:true)
                for url in try fm.contentsOfDirectory(at:source, includingPropertiesForKeys:nil, options:.skipsHiddenFiles) {
                    try fm.linkItem(at:url, to:target.appendingPathComponent(url.lastPathComponent))
                }
            }
        }
        if let path = ProcessInfo.processInfo.environment["MICARUN_TEST_MOTION"] {
            let source = URL(fileURLWithPath:path, isDirectory:true)
            let target = isolated.appendingPathComponent("models/fastmetal-1-3b-qad")
            let fm = FileManager.default
            try fm.createDirectory(at:target, withIntermediateDirectories:true)
            for url in try fm.contentsOfDirectory(at:source, includingPropertiesForKeys:nil) {
                try fm.linkItem(at:url, to:target.appendingPathComponent(url.lastPathComponent))
            }
        }
        #else
        if Bundle.main.object(forInfoDictionaryKey: "MicaRunEdition") as? String == "preview" {
            let support = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                                      appropriateFor: nil, create: true)
            guard let name = Bundle.main.object(forInfoDictionaryKey:"MicaRunPreviewDirectory") as? String,
                  name.range(of:#"^MicaRun Preview [0-9]+\.[0-9]+$"#,options:.regularExpression) != nil
            else { throw CocoaError(.fileReadCorruptFile) }
            let isolated = support.appendingPathComponent(name, isDirectory: true)
            dataDirectory = isolated
            process.arguments?.append(contentsOf: ["--data", isolated.path])
        }
        #endif
        process.currentDirectoryURL = cache
        process.environment = [
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": NSHomeDirectory(),
            "LANG": "en_US.UTF-8", "TMPDIR": cache.path + "/"
        ]
        process.standardInput = pipe
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        process.terminationHandler = { [weak self] process in
            DispatchQueue.main.async { [weak self] in
                guard let self, !self.closed else { return }
                self.close()
                self.exited?(process.terminationStatus)
            }
        }
        try process.run()
        let reader = output.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var buffer = Data()
            while true {
                let data = reader.availableData
                if data.isEmpty { break }
                buffer.append(data)
                while let index = buffer.firstIndex(of: 10) {
                    let line = buffer.prefix(upTo: index)
                    buffer.removeSubrange(...index)
                    if let msg = try? JSONSerialization.jsonObject(with: line) as? Message {
                        DispatchQueue.main.async { [weak self] in
                            // A final buffered snapshot must not revive a disconnected window.
                            guard let self, !self.closed else { return }
                            self.receive?(msg)
                        }
                    }
                }
            }
        }
    }

    func send(_ message: Message) {
        guard !closed, var payload = try? JSONSerialization.data(withJSONObject: message) else { return }
        payload.append(10)
        let data = payload
        queue.async { [weak self] in
            try? self?.pipe.fileHandleForWriting.write(contentsOf: data)
        }
    }

    func close() {
        guard !closed else { return }
        closed = true
        // Closing the window must not wait forever on a blocked pipe write.
        queue.async { [pipe] in try? pipe.fileHandleForWriting.close() }
        guard process.isRunning else { return }
        let end = Date().addingTimeInterval(6)
        while process.isRunning && Date() < end { Thread.sleep(forTimeInterval: 0.025) }
        if process.isRunning { process.terminate() }
    }
}
