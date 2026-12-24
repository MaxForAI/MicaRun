import AppKit
import WebKit
import UniformTypeIdentifiers

// Keep filesystem access in the native shell. Never take a path from page JS.
final class ModelDropView: WKWebView {
    var handleModel: ((URL) -> Void)?
    var acceptsModelDrop = false

    static func model(in board: NSPasteboard) -> URL? {
        guard let items = board.readObjects(forClasses: [NSURL.self],
                    options: [.urlReadingFileURLsOnly: true]) as? [URL],
              items.count == 1, let url = items.first, url.isFileURL,
              url.host == nil || url.host == "" || url.host == "localhost" else { return nil }
        if url.pathExtension.lowercased() == "gguf" { return url }
        if url.hasDirectoryPath && !url.pathExtension.lowercased().hasSuffix("app") { return url }
        return nil
    }

    override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
        if Self.model(in: sender.draggingPasteboard) != nil { return acceptsModelDrop ? .copy : [] }
        return super.draggingEntered(sender)
    }

    override func draggingUpdated(_ sender: NSDraggingInfo) -> NSDragOperation {
        if Self.model(in: sender.draggingPasteboard) != nil { return acceptsModelDrop ? .copy : [] }
        return super.draggingUpdated(sender)
    }

    override func prepareForDragOperation(_ sender: NSDraggingInfo) -> Bool {
        if Self.model(in: sender.draggingPasteboard) != nil { return acceptsModelDrop }
        return super.prepareForDragOperation(sender)
    }

    override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
        guard let url = Self.model(in: sender.draggingPasteboard) else {
            return super.performDragOperation(sender)
        }
        guard acceptsModelDrop, let handleModel else { return false }
        DispatchQueue.main.async { handleModel(url) }
        return true
    }
}

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler, NSMenuItemValidation {
    private var window: NSWindow!
    private var web: WKWebView!
    let chrome = WindowChrome()
    private var bridge = Bridge()
    private var canRetryLibrary = false
    private var pendingScenes = false
    private let connections = Connections()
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
        connections.deliver = { [weak self] in self?.deliver($0) }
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
            // EX_TEMPFAIL below reports this once, even if the pipe drains after process exit.
            if item["code"] as? String == "libraryBusy" { return }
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
            if item["event"] as? String == "noteAudio" {
                self.media.playCitation(item, archive:self.bridge.dataDirectory)
                return
            }
            if item["event"] as? String == "jobOutput" {
                if let path = item["path"] as? String {
                    self.media.exportJob(URL(fileURLWithPath:path), in:self.window)
                }
                return
            }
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
        bridge.exited = { [weak self] status in
            guard let self, !self.closing else { return }
            self.apiKey = nil
            self.media.stopPlaying()
            self.canRetryLibrary = status == EX_TEMPFAIL
            self.deliver(["event":"fatal","libraryBusy":self.canRetryLibrary,
                          "message":L("本地引擎意外退出。请重新打开 MicaRun。")])
        }
        let config = WKWebViewConfiguration()
        config.userContentController.addUserScript(WKUserScript(source:AppLanguage.initialScript,
                                                               injectionTime:.atDocumentStart, forMainFrameOnly:true))
        config.websiteDataStore = .nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.userContentController.add(self, name: "native")
        let editor = ModelDropView(frame: .zero, configuration: config)
        editor.handleModel = { [weak self] url in self?.confirmModel(url) }
        editor.registerForDraggedTypes(editor.registeredDraggedTypes + [.fileURL])
        web = editor
        web.navigationDelegate = self
        web.allowsBackForwardNavigationGestures = false
        web.allowsMagnification = false
        chrome.deliver = { [weak self] message in
            guard let self else { return }
            if !self.booted, message["action"] as? String == "scenes" {
                self.pendingScenes = true
                return
            }
            self.deliver(message)
        }
        let visible = NSScreen.main?.visibleFrame.size ?? NSSize(width:1240,height:860)
        let start = NSRect(x:0, y:0, width:min(1160, visible.width-36), height:min(770,visible.height-32))
        window = NSWindow(contentRect:start, styleMask:[.titled,.closable,.miniaturizable,.resizable,.fullSizeContentView],
                          backing:.buffered, defer:false)
        chrome.attach(window:window,editor:web)
        #if UI_CHECKS
        if let dir = ProcessInfo.processInfo.environment["MICARUN_UI_CHECK"] {
            check = UICheck(view:web, output:URL(fileURLWithPath:dir))
        }
        // Keep long checks behind other windows. Input tests address the
        // QA web view directly and never send keyboard events to the desktop.
        let tests=["MICARUN_TEST_1907","MICARUN_TEST_ENGINES","MICARUN_TEST_OBSERVE","MICARUN_TEST_KIT","MICARUN_TEST_NOTES","MICARUN_TEST_RECOVERY","MICARUN_TEST_CATALOG","MICARUN_TEST_LOCALE","MICARUN_TEST_STREAM","MICARUN_TEST_INPUT","MICARUN_TEST_LAYOUT","MICARUN_TEST_WORKSPACE","MICARUN_TEST_UPDATES"]
        if check != nil && tests.contains(where:{ ProcessInfo.processInfo.environment[$0] == "1" }) {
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

    private func startEngine() {
        do { try bridge.start(at:resources.appendingPathComponent("engine"), cache:cache) }
        catch { deliver(["event":"fatal","message":L("内置运行时启动失败，请检查应用是否完整。")]) }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard !booted else { bridge.send(["op":"status"]); updates.publish(); return }
        booted = true
        startEngine()
        if pendingScenes {
            pendingScenes = false
            deliver(["event":"command","action":"scenes"])
        }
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
        bridge.send(["op":"suspend"])
        let alert = NSAlert()
        alert.messageText = L("界面意外关闭，任务已暂停。请重新打开 MicaRun。")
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
        case "language":
            guard let code = msg["choice"] as? String, AppLanguage.select(code) else { return }
            setupMenu()
            chrome.sidebar.interfaceLanguage = AppLanguage.active
            deliver(AppLanguage.payload)
        case "observe": connections.refresh()
        case "disconnect": connections.close()
        case "window":
            chrome.update(msg)
            if let live = msg["live"] as? Bool {
                (web as? ModelDropView)?.acceptsModelDrop = live && msg["locked"] as? Bool != true
            }
        case "retryLibrary":
            // Only a failed directory lease can be retried. Never replace a running engine.
            guard canRetryLibrary, !closing else { return }
            canRetryLibrary = false
            let previous = bridge
            bridge = Bridge()
            bridge.receive = previous.receive
            bridge.exited = previous.exited
            previous.close()
            startEngine()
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
        case "suspend","background","releaseIdle","restoreTask","discardTask":
            bridge.send(msg)
        case "pickDocument":
            LocalDocument.choose(in:window, deliver:{ [weak self] in self?.deliver($0) },
                                 send:{ [weak self] in self?.bridge.send($0) })
        case "notes":
            guard let action = msg["action"] as? String,
                  ["find","list","chat","open","toggle","listen","delete","save","revise","select"].contains(action)
                else { return }
            bridge.send(msg)
        case "storageStatus","storageBudget","storageClean","apiJob","checkQuality","autoCandidate","stopQuality","status","resume","settings","profile","refreshProfile","greeted","download","stopDownload","pauseDownload","discardDownload","removeModel","setPrecision","removePrecision","api","rotateKey","voices","cacheStatus","clearCache":
            bridge.send(msg)
        case "pause":
            media.stopRecording(discard:true)
            media.stopPlaying()
            bridge.send(msg)
        case "pick": media.filePanel(in:window, id:id)
        case "importBank":
            selectBankSource(tokenizer: false, precision: msg["precision"] as? Message)
        case "importLegacy":
            let picker = NSOpenPanel()
            picker.allowedContentTypes = [.applicationBundle]
            picker.canChooseDirectories = false
            picker.canChooseFiles = true
            picker.allowsMultipleSelection = false
            picker.message = L("选择旧版 MicaRun.app，也可从已打开的旧 DMG 中选择。只复制并校验兼容的对话和转写模型，保留现有文件。")
            picker.prompt = L("验证并导入")
            picker.beginSheetModal(for:window) { [weak self] result in
                if result == .OK, let url = picker.url {
                    self?.bridge.send(["op":"importLegacy","folder":url.path])
                }
            }
        case "importMLX":
            selectModelSource(model: "", precision: nil)
        case "importModel":
            if let model = msg["model"] as? String {
                selectModelSource(model: model, precision: msg["precision"] as? Message)
            }
        case "pickVideo": media.filePanel(in:window, id:id, movie:true)
        case "saveText": media.exportText(msg, in:window)
        #if UI_CHECKS
        case "checkNoteAudio":
            if let file = ProcessInfo.processInfo.environment["MICARUN_TEST_NOTE_AUDIO"] {
                media.choose(URL(fileURLWithPath:file), id:id, movie:false)
            }
        case "checkDocument":
            if let dir = ProcessInfo.processInfo.environment["MICARUN_UI_CHECK"] {
                let url=URL(fileURLWithPath:dir).appendingPathComponent("Sample.pdf")
                if let pages=try? LocalDocument.extract(url) {
                    bridge.send(["op":"notes","action":"document","title":url.lastPathComponent,"pages":pages])
                }
            }
        case "checkInput":
            media.syntheticInput = id
            deliver(["event":"notice","message":"QA input ready"])
        case "checkEngineExit":
            bridge.send(["op":"shutdown"])
        case "checkWarning":
            bridge.send(["op":"pressure","level":"warning"])
        case "checkVideo":
            if let file = ProcessInfo.processInfo.environment["MICARUN_TEST_CLIP"] {
                media.choose(URL(fileURLWithPath:file), id:id, movie:true)
            }
        #endif
        case "record": media.startRecording(id, meeting:msg["meeting"] as? Bool == true)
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
                deliver(["event":"notice","message":L("已复制访问密钥，请妥善保管")])
            }
        case "copy":
            if let text = msg["text"] as? String, !text.isEmpty {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(text, forType:.string)
                deliver(["event":"notice","message":L("已复制")])
            }
        case "modelFolder":
            let folder = bridge.dataDirectory.appendingPathComponent("models", isDirectory:true)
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

    private func confirmModel(_ url: URL) {
        guard booted, !closing, window.attachedSheet == nil,
              (web as? ModelDropView)?.acceptsModelDrop == true else { return }
        let alert = NSAlert()
        alert.messageText = L("导入本机模型？")
        alert.informativeText = url.lastPathComponent + "\n\n" +
            L("只导入可信的 MLX 文件夹或 GGUF 模型。分片会一起复制，原文件保留。")
        alert.addButton(withTitle: L("验证并导入"))
        alert.addButton(withTitle: L("取消"))
        alert.beginSheetModal(for: window) { [weak self] response in
            guard response == .alertFirstButtonReturn, let self, !self.closing,
                  (self.web as? ModelDropView)?.acceptsModelDrop == true else { return }
            self.deliver(["event":"showModels"])
            self.bridge.send(["op":"importMLX","folder":url.path])
        }
    }

    private func selectModelSource(model: String, precision: Message?) {
        #if UI_CHECKS
        let env = ProcessInfo.processInfo.environment
        if model.isEmpty, let folder = env["MICARUN_TEST_MLX_FOLDER"] {
            bridge.send(["op":"importMLX","folder":folder])
            return
        }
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
        panel.canChooseFiles = model.isEmpty
        if model.isEmpty { panel.allowedContentTypes = [.folder, UTType(filenameExtension: "gguf") ?? .data] }
        panel.allowsMultipleSelection = false
        panel.showsHiddenFiles = true
        panel.message = model.isEmpty ? L("选择可信的 MLX 模型文件夹或 GGUF 文件。分片请放在同一文件夹。") : L("选择与模型库版本一致的文件夹。应用只复制并校验清单中的模型文件。")
        panel.prompt = L("验证并导入")
        panel.beginSheetModal(for: window) { [weak self] result in
            guard result == .OK, let self, let folder = panel.url else {
                self?.deliver(["event":"modelPickerCancelled"])
                return
            }
            if model.isEmpty {
                self.bridge.send(["op":"importMLX", "folder":folder.path])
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
        panel.message = tokenizer ? L("选择 Qwen3.6 35B 原始模型目录，仅读取分词器和模板。")
                                  : L("选择 P14 分片目录，须包含 order.json 和 40 层专家分片。")
        panel.prompt = tokenizer ? L("验证并导入") : L("下一步")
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
        connections.close()
        pressure?.cancel()
        media?.stopPlaying()
        media?.stopRecording(discard: true)
        bridge.close()
        try? FileManager.default.removeItem(at:cache)
    }

    func validateMenuItem(_ item:NSMenuItem) -> Bool {
        switch item.action {
        case #selector(selectSection(_:)):
            if let key=item.representedObject as? String {
                let selected=chrome.sidebar.selection
                let inChat=key=="chat" && chrome.sidebar.threads.contains(where:{ $0.id==selected })
                item.state = selected==key || inChat ? .on : .off
            }
        case #selector(findInPage):
            item.title = chrome.sidebar.selection=="video" ? L("查找视频结果或模型…") : L("查找模型…")
        case #selector(newChat), #selector(preferences), #selector(checkUpdates):
            break
        default: return true
        }
        return booted && !closing && !chrome.sidebar.locked
    }

    @objc func newChat() { deliver(["event":"newChat"]) }
    @objc func selectSection(_ item: NSMenuItem) {
        if let id=item.representedObject as? String { chrome.sidebar.select(id) }
    }
    @objc func findInPage() { deliver(["event":"find"]) }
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
        app.addItem(withTitle:L("关于 MicaRun"), action:#selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent:"")
        if Bundle.main.object(forInfoDictionaryKey: "MicaRunEdition") as? String != "preview" {
            app.addItem(withTitle:L("检查更新…"), action:#selector(checkUpdates), keyEquivalent:"").target = self
        }
        app.addItem(withTitle:L("设置…"), action:#selector(preferences), keyEquivalent:",").target = self
        app.addItem(.separator())
        app.addItem(withTitle:L("隐藏 MicaRun"), action:#selector(NSApplication.hide(_:)), keyEquivalent:"h")
        app.addItem(withTitle:L("退出 MicaRun"), action:#selector(NSApplication.terminate(_:)), keyEquivalent:"q")
        let file = submenu(L("文件"))
        file.addItem(withTitle:L("新对话"), action:#selector(newChat), keyEquivalent:"n").target = self
        file.addItem(withTitle:L("关闭窗口"), action:#selector(NSWindow.performClose(_:)), keyEquivalent:"w")
        let edit = submenu(L("编辑"))
        for (name, action, key) in [(L("撤销"),"undo:","z"),(L("重做"),"redo:","Z"),(L("剪切"),"cut:","x"),
                                    (L("复制"),"copy:","c"),(L("粘贴"),"paste:","v"),(L("全选"),"selectAll:","a")] {
            edit.addItem(withTitle:name,action:NSSelectorFromString(action),keyEquivalent:key)
        }
        edit.addItem(.separator())
        edit.addItem(withTitle:L("查找模型…"), action:#selector(findInPage), keyEquivalent:"f").target = self
        let view = submenu(L("显示"))
        let sidebar = view.addItem(withTitle:L("切换侧栏"), action:#selector(NSSplitViewController.toggleSidebar(_:)), keyEquivalent:"s")
        sidebar.keyEquivalentModifierMask = [.command,.control]
        sidebar.target = chrome.split
        view.addItem(.separator())
        for (i,page) in SidebarState.pages.enumerated() {
            let item=view.addItem(withTitle:L(page.title),action:#selector(selectSection(_:)),keyEquivalent:String(i+1))
            item.representedObject=page.id
            item.target=self
        }
        view.addItem(.separator())
        let fullscreen=view.addItem(withTitle:L("进入全屏幕"),action:#selector(NSWindow.toggleFullScreen(_:)),keyEquivalent:"f")
        fullscreen.keyEquivalentModifierMask = [.command,.control]
        let win = submenu(L("窗口"))
        win.addItem(withTitle:L("最小化"), action:#selector(NSWindow.performMiniaturize(_:)), keyEquivalent:"m")
        win.addItem(withTitle:L("缩放"), action:#selector(NSWindow.performZoom(_:)), keyEquivalent:"")
        NSApp.windowsMenu = win
        NSApp.mainMenu = bar
    }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
