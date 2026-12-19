import AppKit
import WebKit

final class DragStrip: NSView {
    override var mouseDownCanMoveWindow: Bool { true }
    override func mouseDown(with event: NSEvent) {
        if event.clickCount == 2 { window?.performZoom(nil) }
        else { window?.performDrag(with: event) }
    }
}

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    private var window: NSWindow!
    private var web: WKWebView!
    private let bridge = Bridge()
    #if UI_CHECKS
    private let updates = AppUpdates(defaults:UserDefaults(suiteName:"app.micarun.uitest.updates")!, fetch:{
        guard ProcessInfo.processInfo.environment["MICARUN_TEST_GITHUB"] == "1" else {
            throw URLError(.notConnectedToInternet)
        }
        return try await UpdateCatalog.fetch()
    })
    #else
    private let updates = AppUpdates()
    #endif
    private var media: Media!
    private let resources = Bundle.main.resourceURL!
    private let cache = FileManager.default.temporaryDirectory
        .appendingPathComponent("MicaRun-" + UUID().uuidString, isDirectory: true)
    private var pressure: DispatchSourceMemoryPressure?
    private var booted = false
    private var closing = false
    private var apiKey: String?
    #if UI_CHECKS
    var check: UICheck?
    #endif

    func applicationDidFinishLaunching(_ notification: Notification) {
        do {
            try FileManager.default.createDirectory(at: cache, withIntermediateDirectories: true,
                attributes: [.posixPermissions: 0o700])
        } catch { NSApp.presentError(error); NSApp.terminate(nil); return }
        setupMenu()
        media = Media(cache: cache)
        updates.deliver = { [weak self] in self?.deliver($0) }
        updates.sendToEngine = { [weak self] in self?.bridge.send($0) }
        updates.mediaBusy = { [weak self] in
            guard let self else { return true }
            return self.media.busyForRestart || self.window.attachedSheet != nil
        }
        media.send = { [weak self] msg in self?.deliver(msg) }
        media.push = { [weak self] msg in self?.bridge.send(msg) }
        bridge.receive = { [weak self] item in
            guard let self else { return }
            if item["event"] as? String == "restartChecked", let ticket = item["ticket"] as? String {
                self.updates.restartChecked(ticket:ticket, allowed:item["allowed"] as? Bool == true)
                return
            }
            if item["event"] as? String == "state", let held = item["suspended"] as? Bool {
                self.media.setSpeechSuspended(held)
            }
            if item["kind"] as? String == "tts" || item["event"] as? String == "failed" {
                self.media.live?.receive(item)
            }
            if item["event"] as? String == "audio" { return }
            var safe = item
            if let kind = item["kind"] as? String, ["tts","video","generate"].contains(kind),
               item["event"] as? String == "done" {
                self.media.register(item)
                safe.removeValue(forKey:"path")
            }
            if item["event"] as? String == "api" {
                if let key = safe.removeValue(forKey:"key") as? String { self.apiKey = key }
                if item["enabled"] as? Bool == false { self.apiKey = nil }
            }
            self.deliver(safe)
        }
        bridge.exited = { [weak self] _ in
            self?.apiKey = nil
            self?.media.stopPlaying()
            self?.deliver(["event":"fatal","message":"本地引擎意外退出。请重新打开 MicaRun。"])
        }
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.userContentController.add(self, name: "native")
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.allowsBackForwardNavigationGestures = false
        web.allowsMagnification = false
        web.autoresizingMask = [.width, .height]
        let visible = NSScreen.main?.visibleFrame.size ?? NSSize(width:1240,height:860)
        let start = NSRect(x:0, y:0, width:min(1160, visible.width-36), height:min(770,visible.height-32))
        window = NSWindow(contentRect:start, styleMask:[.titled,.closable,.miniaturizable,.resizable,.fullSizeContentView],
                          backing:.buffered, defer:false)
        window.title = "MicaRun"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.backgroundColor = .windowBackgroundColor
        window.minSize = NSSize(width:900, height:600)
        window.isReleasedWhenClosed = false
        let host = NSView(frame: NSRect(origin:.zero,size:start.size))
        web.frame = host.bounds
        host.addSubview(web)
        window.contentView = host
        let strip = DragStrip(frame:NSRect(x:0,y:start.height-31,width:start.width,height:31))
        strip.autoresizingMask = [.width,.minYMargin]
        host.addSubview(strip)
        window.center()
        #if UI_CHECKS
        if let dir = ProcessInfo.processInfo.environment["MICARUN_UI_CHECK"] {
            check = UICheck(view:web, output:URL(fileURLWithPath:dir))
        }
        // Long neural speech checks run muted and should not take focus
        // from a real desktop session.
        if check != nil && (ProcessInfo.processInfo.environment["MICARUN_TEST_STREAM"] == "1" ||
                            ProcessInfo.processInfo.environment["MICARUN_TEST_INPUT"] == "1") {
            window.orderBack(nil)
        } else {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
        #else
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        #endif
        let folder = resources.appendingPathComponent("web", isDirectory:true)
        web.loadFileURL(folder.appendingPathComponent("index.html"), allowingReadAccessTo: folder)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let index = resources.appendingPathComponent("web/index.html").standardizedFileURL
        if action.targetFrame?.isMainFrame == true,
           action.request.url?.standardizedFileURL == index {
            decisionHandler(.allow)
        } else { decisionHandler(.cancel) }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard !booted else { bridge.send(["op":"status"]); updates.publish(); return }
        booted = true
        do { try bridge.start(at:resources.appendingPathComponent("engine"), cache:cache) }
        catch { deliver(["event":"fatal","message":"内置运行时启动失败，请检查应用是否完整。"]); return }
        pressure = DispatchSource.makeMemoryPressureSource(eventMask: [.normal,.warning,.critical], queue: .main)
        pressure?.setEventHandler { [weak self] in
            guard let self, let flags = self.pressure?.data else { return }
            let level = flags.contains(.critical) ? "critical" : flags.contains(.warning) ? "warning" : "normal"
            self.bridge.send(["op":"pressure", "level":level])
        }
        pressure?.resume()
        if CommandLine.arguments.contains("--models") { deliver(["event":"showModels"]) }
        if CommandLine.arguments.contains("--tts") { deliver(["event":"showSpeech"]) }
        if CommandLine.arguments.contains("--updates") { deliver(["event":"showUpdates"]) }
        #if UI_CHECKS
        updates.publish()
        check?.start()
        #else
        updates.start()
        #endif
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        media.stopPlaying()
        bridge.send(["op":"pause"])
        let alert = NSAlert()
        alert.messageText = "界面意外关闭，任务已暂停。请重新打开 MicaRun。"
        alert.runModal()
        NSApp.terminate(nil)
    }

    func deliver(_ message: Message) {
        guard !closing, web != nil else { return }
        web.callAsyncJavaScript("window.mica.receive(item)", arguments:["item":message],
                                in:nil, in:.page, completionHandler:nil)
    }

    func userContentController(_ controller: WKUserContentController, didReceive event: WKScriptMessage) {
        guard event.frameInfo.isMainFrame, let msg = event.body as? Message,
              let op = msg["op"] as? String else { return }
        let id = msg["id"] as? String ?? ""
        switch op {
        case "checkUpdate": updates.check()
        case "setAutomaticUpdates":
            if let value = msg["enabled"] as? Bool { updates.setAutomatic(value) }
        case "viewRelease": updates.showRelease()
        case "installUpdate":
            if let version = msg["version"] as? String, updates.offer?.version.text == version {
                updates.install()
            }
        case "postponeUpdate": updates.postpone()
        case "cancelUpdate": updates.cancel()
        case "submit":
            if msg["kind"] as? String == "tts", let args = msg["args"] as? Message,
               args["stream"] as? Bool == true, let text = args["text"] as? String {
                media.beginSpeech(id, text:text, smooth:msg["smooth"] as? Bool == true,
                                  speed:Double(args["rate"] as? Int ?? 190)/190)
            }
            if let kind = msg["kind"] as? String, ["asr","video"].contains(kind) { media.submit(msg) }
            else { bridge.send(msg) }
        case "cancel":
            media.live?.cancel(id)
            bridge.send(msg)
        case "suspend","background","releaseIdle":
            bridge.send(msg)
        case "status","resume","settings","profile","refreshProfile","greeted","download","stopDownload","pauseDownload","discardDownload","removeModel","setPrecision","removePrecision","api","rotateKey","voices":
            bridge.send(msg)
        case "pause":
            media.stopRecording(discard:true)
            media.stopPlaying()
            bridge.send(msg)
        case "pick": media.filePanel(in:window, id:id)
        case "importBank":
            selectBankSource(tokenizer: false, precision: msg["precision"] as? Message)
        case "importModel":
            if let model = msg["model"] as? String {
                selectModelSource(model: model, precision: msg["precision"] as? Message)
            }
        case "pickVideo": media.filePanel(in:window, id:id, movie:true)
        case "saveText": media.exportText(msg, in:window)
        #if UI_CHECKS
        case "checkInput":
            media.syntheticInput = id
            deliver(["event":"notice","message":"QA input ready"])
        case "checkWarning":
            bridge.send(["op":"pressure","level":"warning"])
        case "checkVideo":
            if let file = ProcessInfo.processInfo.environment["MICARUN_TEST_CLIP"] {
                media.choose(URL(fileURLWithPath:file), id:id, movie:true)
            }
        #endif
        case "record": media.startRecording(id)
        case "discardRecord": media.stopRecording(discard:true)
        case "stopRecord": media.stopRecording()
        case "play": media.play(id)
        case "previewMovie": media.previewMovie(id)
        case "stop": media.stopPlaying()
        case "export": media.export(id, in:window)
        case "copyKey":
            guard let key = apiKey else { return }
            let pasteboard = NSPasteboard.general
            pasteboard.clearContents()
            let item = NSPasteboardItem()
            item.setString(key, forType:.string)
            item.setData(Data(), forType:NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
            if pasteboard.writeObjects([item]) {
                deliver(["event":"notice","message":"已复制访问密钥，请妥善保管"])
            }
        case "copy":
            if let text = msg["text"] as? String {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(text, forType:.string)
                deliver(["event":"notice","message":"已复制"])
            }
        case "modelFolder":
            let folder = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Application Support/MicaRun/models")
            NSWorkspace.shared.activateFileViewerSelecting([folder])
        case "openModelLink":
            // Only repository pages and pinned file views. No custom schemes,
            // redirects supplied in query strings, user info, or local paths.
            if let ref = msg["ref"] as? String, ref.utf8.count < 512,
               ref.range(of:#"\A[A-Za-z0-9_-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/tree/[a-f0-9]{40}|/blob/[a-f0-9]{40}(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)+)?\z"#, options:.regularExpression) != nil,
               let url = URL(string:"https://huggingface.co/" + ref) {
                NSWorkspace.shared.open(url)
            }
        case "fishLicense":
            if let url = URL(string:"https://huggingface.co/fishaudio/s2-pro/blob/main/LICENSE.md") {
                NSWorkspace.shared.open(url)
            }
        case "licenses":
            NSWorkspace.shared.open(resources.appendingPathComponent("ThirdParty"))
        default: break
        }
    }

    private func selectModelSource(model: String, precision: Message?) {
        #if UI_CHECKS
        let env = ProcessInfo.processInfo.environment
        let folder = model == "qwen35-9b-8bit" ? env["MICARUN_TEST_NINE"] : env["MICARUN_TEST_IMPORT"]
        if let folder, URL(fileURLWithPath:folder).lastPathComponent == model {
            var request: Message = ["op":"importModel","model":model,"folder":folder]
            request["precision"] = precision
            bridge.send(request)
            return
        }
        #endif
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.showsHiddenFiles = true
        panel.message = "选择与模型库版本一致的文件夹。应用只复制并校验清单中的模型文件。"
        panel.prompt = "验证并导入"
        panel.beginSheetModal(for: window) { [weak self] result in
            guard result == .OK, let self, let folder = panel.url else {
                self?.deliver(["event":"modelPickerCancelled"])
                return
            }
            var request: Message = ["op":"importModel","model":model,"folder":folder.path]
            request["precision"] = precision
            self.bridge.send(request)
        }
    }

    private func selectBankSource(tokenizer: Bool, bank: String = "", precision: Message?) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.showsHiddenFiles = true
        panel.message = tokenizer ? "选择 Qwen3.6 35B 原始模型目录，仅读取分词器和模板。"
                                  : "选择 P14 分片目录，须包含 order.json 和 40 层专家分片。"
        panel.prompt = tokenizer ? "验证并导入" : "下一步"
        panel.beginSheetModal(for: window) { [weak self] result in
            guard result == .OK, let self, let url = panel.url else {
                self?.deliver(["event":"modelPickerCancelled"])
                return
            }
            if tokenizer {
                var request: Message = ["op":"importBank","folders":["bank":bank,"tokenizer":url.path]]
                request["precision"] = precision
                self.bridge.send(request)
            } else {
                DispatchQueue.main.async { self.selectBankSource(tokenizer:true, bank:url.path, precision:precision) }
            }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        closing = true
        updates.close()
        pressure?.cancel()
        media?.stopPlaying()
        media?.stopRecording(discard: true)
        bridge.close()
        try? FileManager.default.removeItem(at:cache)
    }

    @objc func newChat() { deliver(["event":"newChat"]) }
    @objc func preferences() { deliver(["event":"settings"]) }
    @objc func checkUpdates() {
        window.makeKeyAndOrderFront(nil)
        deliver(["event":"showUpdates"])
        updates.check()
    }

    private func setupMenu() {
        let bar = NSMenu()
        func submenu(_ title:String) -> NSMenu {
            let holder = NSMenuItem()
            let sub = NSMenu(title:title)
            holder.submenu = sub
            bar.addItem(holder)
            return sub
        }
        let app = submenu("MicaRun")
        app.addItem(withTitle:"关于 MicaRun", action:#selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent:"")
        app.addItem(withTitle:"检查更新…", action:#selector(checkUpdates), keyEquivalent:"").target = self
        app.addItem(withTitle:"设置…", action:#selector(preferences), keyEquivalent:",").target = self
        app.addItem(.separator())
        app.addItem(withTitle:"隐藏 MicaRun", action:#selector(NSApplication.hide(_:)), keyEquivalent:"h")
        app.addItem(withTitle:"退出 MicaRun", action:#selector(NSApplication.terminate(_:)), keyEquivalent:"q")
        let file = submenu("文件")
        file.addItem(withTitle:"新对话", action:#selector(newChat), keyEquivalent:"n").target = self
        file.addItem(withTitle:"关闭窗口", action:#selector(NSWindow.performClose(_:)), keyEquivalent:"w")
        let edit = submenu("编辑")
        for (name, action, key) in [("撤销","undo:","z"),("重做","redo:","Z"),("剪切","cut:","x"),
                                    ("复制","copy:","c"),("粘贴","paste:","v"),("全选","selectAll:","a")] {
            edit.addItem(withTitle:name,action:NSSelectorFromString(action),keyEquivalent:key)
        }
        let win = submenu("窗口")
        win.addItem(withTitle:"最小化", action:#selector(NSWindow.performMiniaturize(_:)), keyEquivalent:"m")
        win.addItem(withTitle:"缩放", action:#selector(NSWindow.performZoom(_:)), keyEquivalent:"")
        NSApp.windowsMenu = win
        NSApp.mainMenu = bar
    }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
