// Launch the unmodified release executable in a disposable home. Inspect only its own children.
import AppKit
import Darwin

struct ProbeError: Error {
    let message:String
    init(_ text: String) { message=text }
}

func worker(_ owner:pid_t) throws -> pid_t? {
    let children = Process()
    let pipe = Pipe()
    children.executableURL = URL(fileURLWithPath:"/usr/bin/pgrep")
    children.arguments = ["-P",String(owner),"-f","/Resources/engine/launch[.]py"]
    children.standardOutput = pipe
    children.standardError = FileHandle.nullDevice
    try children.run()
    children.waitUntilExit()
    let data=pipe.fileHandleForReading.readDataToEndOfFile()
    let lines=String(decoding:data,as:UTF8.self).split(separator:"\n")
    if lines.count>1 { throw ProbeError("Duplicate controller") }
    return lines.first.flatMap { Int32(String($0)) }
}

func run(_ app: URL) throws {
    let fileManager=FileManager.default
    let home=fileManager.temporaryDirectory.appendingPathComponent("MicaRun Launch "+UUID().uuidString)
    try fileManager.createDirectory(at:home,withIntermediateDirectories:false,
                                    attributes:[.posixPermissions:0o700])
    defer { try? fileManager.removeItem(at:home) }
    let program=app.appendingPathComponent("Contents/MacOS/MicaRun")
    let launched=Process()
    launched.executableURL=program
    launched.environment=["PATH":"/usr/bin:/bin","HOME":home.path,"CFFIXED_USER_HOME":home.path,
                          "LANG":"en_US.UTF-8","TMPDIR":home.path+"/"]
    launched.currentDirectoryURL=home
    launched.standardInput=FileHandle.nullDevice
    launched.standardOutput=FileHandle.nullDevice
    launched.standardError=FileHandle.nullDevice
    try launched.run()
    defer {
        if launched.isRunning { launched.terminate() }
    }
    let owner=launched.processIdentifier
    let end=Date().addingTimeInterval(20)
    var controller:pid_t?
    while launched.isRunning && Date()<end {
        if let id=try worker(owner) { controller=id;break }
        RunLoop.current.run(until:Date().addingTimeInterval(0.2))
    }
    guard let control=controller, launched.isRunning else { throw ProbeError("App did not start its controller") }
    RunLoop.current.run(until:Date().addingTimeInterval(1))
    guard let instance=NSRunningApplication(processIdentifier:owner), instance.isFinishedLaunching,
          instance.executableURL?.resolvingSymlinksInPath()==program.resolvingSymlinksInPath(),
          try worker(owner)==control else { throw ProbeError("Unstable application or controller") }
    print("PASS release app completed launch with one bundled controller")
    guard instance.terminate() else { throw ProbeError("Normal quit failed") }
    let timeout=Date().addingTimeInterval(12)
    while (launched.isRunning || kill(control,0)==0) && Date()<timeout {
        RunLoop.current.run(until:Date().addingTimeInterval(0.1))
    }
    guard !launched.isRunning, launched.terminationStatus==0, kill(control,0) != 0 && errno==ESRCH
    else { throw ProbeError("App or controller failed to exit normally") }
    print("PASS normal application quit reaped its controller")
}

do {
    guard CommandLine.arguments.count==2 else { throw ProbeError("Specify an application bundle") }
    try run(URL(fileURLWithPath:CommandLine.arguments[1],isDirectory:true).standardizedFileURL)
} catch {
    print("Launch check failed", error)
    exit(1)
}
