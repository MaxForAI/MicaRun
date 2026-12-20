import AppKit
import Sparkle

/// The updater never receives prompts, inference data, API keys or file paths from the web UI.
@MainActor
final class AppUpdates: NSObject {
    typealias Offer = UpdateCatalog.Offer
    enum Phase: String {
        case idle, checking, current, ahead, incomplete, available, error
        case verifying, downloading, extracting, waiting, restarting
        var installing: Bool {
            switch self {
            case .verifying, .downloading, .extracting, .waiting, .restarting: return true
            default: return false
            }
        }
    }
    private enum Key {
        static let automatic = "MicaRunAutomaticUpdateChecks"
        static let cache = "MicaRunReleaseCheck"
    }

    var deliver: ((Message) -> Void)?
    var sendToEngine: ((Message) -> Void)?
    var mediaBusy: () -> Bool = { false }
    private let defaults: UserDefaults
    private let fetch: () async throws -> Data
    private let current: String
    private let repository: String
    private let edition: String
    private var checkTask: Task<Void, Never>?
    private var timer: Timer?
    private var manualCheck = false
    private var lastCheck: Date?
    private var lastProgress = Date.distantPast
    private var remote = ""
    private var note = ""
    private(set) var phase: Phase = .idle
    private(set) var offer: Offer?
    private var received: UInt64 = 0
    private var progress = 0
    private var cancellation: (() -> Void)?
    private var installer: ((SPUUserUpdateChoice) -> Void)?
    private var guardID: String?
    private var shouldWait = false
    private var retryTermination: (() -> Void)?
    private var automatic: Bool {
        edition != "preview" && (defaults.object(forKey: Key.automatic) as? Bool ?? (edition != "offline"))
    }
    private var started = false
    private lazy var updater = SPUUpdater(hostBundle:.main, applicationBundle:.main,
                                          userDriver:self, delegate:self)

    init(defaults: UserDefaults = .standard, bundle: Bundle = .main,
         repository: String = UpdateCatalog.repository,
         fetch: @escaping () async throws -> Data = UpdateCatalog.fetch) {
        self.defaults = defaults
        self.fetch = fetch
        self.repository = repository
        current = bundle.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String ?? ""
        edition = bundle.object(forInfoDictionaryKey:"MicaRunEdition") as? String ?? "standard"
        super.init()
    }

    func start() {
        guard edition != "preview" else { publish(); return }
        restore()
        publish()
        if automatic { schedule() }
    }

    func close() {
        timer?.invalidate()
        checkTask?.cancel()
    }

    func publish() {
        deliver?(["event":"softwareUpdate", "version":current, "edition":edition,
                  "automatic":automatic, "phase":phase.rawValue, "remote":remote,
                  "bytes":offer?.bytes ?? 0, "progress":progress, "message":note,
                  "retry":retryTermination != nil,
                  "cancellable":cancellation != nil || phase == .waiting,
                  "checked":lastCheck?.timeIntervalSince1970 ?? 0])
    }

    private func change(_ phase: Phase, _ message: String = "") {
        self.phase = phase
        note = message
        publish()
    }

    // Cache only the display version, release size and successful-check date. Never cache remote URLs.
    private func restore() {
        phase = .idle; note = ""; offer = nil; remote = ""; lastCheck = nil
        guard let cache = defaults.dictionary(forKey:Key.cache),
              cache["local"] as? String == current,
              let date = cache["when"] as? Date, date <= Date(),
              let tag = cache["remote"] as? String, let version = UpdateCatalog.Version(tag),
              let local = UpdateCatalog.Version(current) else { return }
        lastCheck = date
        remote = tag
        if local == version { phase = .current }
        else if local > version { phase = .ahead }
        else if let bytes = cache["bytes"] as? NSNumber, (1...2_147_483_648).contains(bytes.int64Value) {
            offer = Offer(version:version, bytes:bytes.uint64Value, repository:repository)
            phase = .available
        } else { phase = .incomplete }
    }

    private func schedule(retry: Bool = false) {
        timer?.invalidate()
        guard automatic else { return }
        let elapsed = lastCheck.map { Date().timeIntervalSince($0) } ?? UpdateCatalog.interval
        let interval = phase == .incomplete ? 3600 : UpdateCatalog.interval
        let delay = retry ? 3600 : max(3, interval - max(0, elapsed))
        let next = Timer(fire:Date(timeIntervalSinceNow:delay), interval:0, repeats:false) { [weak self] _ in
            Task { @MainActor in
                guard let self, self.automatic else { return }
                if self.phase.installing { self.schedule(retry:true) }
                else { self.check(manual:false) }
            }
        }
        next.tolerance = delay > 60 ? 60 : 0
        RunLoop.main.add(next,forMode:.common)
        timer = next
    }

    func setAutomatic(_ enabled: Bool) {
        guard edition != "preview" else { publish(); return }
        defaults.set(enabled, forKey:Key.automatic)
        if !enabled && !manualCheck && phase == .checking {
            checkTask?.cancel()
            checkTask = nil
            restore()
        }
        schedule()
        publish()
    }

    func check(manual: Bool = true) {
        guard edition != "preview", !phase.installing, phase != .checking, manual || automatic else { publish(); return }
        timer?.invalidate()
        manualCheck = manual
        change(.checking)
        checkTask = Task { [weak self, fetch] in
            do {
                let data = try await fetch()
                guard let self, !Task.isCancelled else { return }
                let result = try UpdateCatalog.parse(data, current:self.current, repository:self.repository)
                self.checkTask = nil
                self.offer = nil
                let checked = Date()
                self.lastCheck = checked
                switch result {
                case .current: self.remote = self.current; self.phase = .current
                case .ahead(let name): self.remote = name; self.phase = .ahead
                case .incomplete(let name): self.remote = name; self.phase = .incomplete
                case .available(let update):
                    self.remote = update.version.text; self.offer = update; self.phase = .available
                }
                self.defaults.set(["when":checked, "local":self.current,
                                   "remote":self.remote, "bytes":self.offer?.bytes ?? 0], forKey:Key.cache)
                self.publish()
                self.schedule(retry:self.phase == .incomplete)
            } catch {
                guard let self, !Task.isCancelled else { return }
                self.checkTask = nil
                let message: String
                switch error {
                case UpdateCatalog.Problem.rateLimit: message = "GitHub 暂时限制了检查次数，请稍后再试。"
                case UpdateCatalog.Problem.malformed: message = "无法确认正式版信息，请稍后重试。"
                default: message = "暂时无法连接 GitHub。可以继续离线使用。"
                }
                self.change(self.offer == nil ? .error : .available, message)
                self.schedule(retry:true)
            }
        }
    }

    func showRelease() {
        guard let offer, offer.repository == UpdateCatalog.repository else { return }
        NSWorkspace.shared.open(offer.releaseURL)
    }

    func install() {
        if let retry = retryTermination { retryTermination = nil; retry(); return }
        if phase == .waiting { requestRestart(); return }
        guard phase == .available, let offer, edition == "full" else { publish(); return }
        if let disk = try? Bundle.main.bundleURL.resourceValues(forKeys:[.volumeIsReadOnlyKey,.volumeAvailableCapacityForImportantUsageKey]) {
            if disk.volumeIsReadOnly == true {
                change(.available,"请先将 MicaRun 拖入「应用程序」，再从那里打开更新。")
                return
            }
            if let space = disk.volumeAvailableCapacityForImportantUsage, space < Int64(offer.bytes) * 3 {
                change(.available,"可用磁盘空间不足，请清理空间后重试。")
                return
            }
        }
        do {
            if !started {
                updater.userAgentString = "MicaRun-Updater"
                try updater.start()
                started = true
            }
            guard updater.canCheckForUpdates, !updater.sessionInProgress else {
                change(.available,"上一次更新正在结束，请稍后再试。")
                return
            }
            progress = 0; received = 0; shouldWait = false; lastProgress = .distantPast
            change(.verifying)
            updater.checkForUpdates()
        } catch { fail("更新服务启动失败，请重新打开 MicaRun 后重试。") }
    }

    func postpone() {
        if phase.installing && phase != .restarting { shouldWait = true }
    }

    func cancel() {
        if phase == .waiting, let reply = installer {
            installer = nil
            releaseGuard()
            change(.available,"已取消安装，当前版本未改变。")
            reply(.skip)
        } else if let stop = cancellation {
            cancellation = nil
            change(.available,"已取消下载，当前版本未改变。")
            stop()
        }
    }

    // Re-check the scheduler after the download. The engine reserves an idle instant
    // under its admission lock so an API request cannot enter just before relaunch.
    private func requestRestart() {
        guard installer != nil, guardID == nil else { return }
        if mediaBusy() { change(.waiting,"请结束录音或播放，再重新启动。"); return }
        let id = UUID().uuidString
        guardID = id
        change(.restarting)
        sendToEngine?(["op":"reserveRestart", "ticket":id])
        DispatchQueue.main.asyncAfter(deadline:.now()+5) { [weak self] in
            guard let self, self.guardID == id, self.installer != nil else { return }
            self.releaseGuard()
            self.change(.waiting,"尚未确认任务状态，请稍后重试。")
        }
    }

    func restartChecked(ticket: String, allowed: Bool) {
        guard guardID == ticket, let reply = installer else { return }
        guard allowed, !mediaBusy() else {
            releaseGuard()
            change(.waiting,"任务仍在进行，结束后可以重启更新。")
            return
        }
        installer = nil
        reply(.install)
    }

    private func releaseGuard() {
        guard let id = guardID else { return }
        guardID = nil
        sendToEngine?(["op":"releaseRestart", "ticket":id])
    }

    private func fail(_ message:String) {
        releaseGuard()
        cancellation = nil
        installer = nil
        retryTermination = nil
        change(offer == nil ? .error : .available,message)
    }

    private func progressChanged(_ amount: Double) {
        guard amount.isFinite else { return }
        let newValue = Int(max(0,min(1,amount))*100)
        guard progress != newValue, newValue == 100 || Date().timeIntervalSince(lastProgress) > 0.15 else { return }
        lastProgress = Date()
        progress = newValue
        publish()
    }
}

extension AppUpdates: SPUUpdaterDelegate {
    func feedURLString(for updater: SPUUpdater) -> String? { offer?.feedURL.absoluteString }

    func updater(_ updater: SPUUpdater, shouldProceedWithUpdate item: SUAppcastItem,
                 updateCheck: SPUUpdateCheck) throws {
        guard valid(item) else { throw UpdateCatalog.Problem.malformed }
    }

    private func valid(_ item:SUAppcastItem) -> Bool {
        guard let offer, phase == .verifying, item.signingValidationStatus == .succeeded,
              item.displayVersionString == offer.version.text,
              item.fileURL == offer.archiveURL, item.contentLength == offer.bytes,
              !item.isInformationOnlyUpdate, item.installationType == "application",
              let build = Int(item.versionString),
              let currentBuild = Bundle.main.object(forInfoDictionaryKey:"CFBundleVersion") as? String,
              let currentNumber = Int(currentBuild) else { return false }
        return build > currentNumber
    }

    func updater(_ updater:SPUUpdater, shouldDownloadReleaseNotesForUpdate item:SUAppcastItem) -> Bool { false }

    func updater(_ updater:SPUUpdater, didFinishUpdateCycleFor updateCheck:SPUUpdateCheck, error:Error?) {
        if phase.installing && (error != nil || (phase != .restarting && phase != .waiting)) {
            fail("更新未完成。请检查网络和安装包后重试。")
        }
    }
}

extension AppUpdates: SPUUserDriver {
    func show(_ request:SPUUpdatePermissionRequest, reply:@escaping (SUUpdatePermissionResponse)->Void) {
        reply(SUUpdatePermissionResponse(automaticUpdateChecks:false, sendSystemProfile:false))
    }

    func showUserInitiatedUpdateCheck(cancellation:@escaping ()->Void) {
        self.cancellation = cancellation
        publish()
    }

    func showUpdateFound(with item:SUAppcastItem, state:SPUUserUpdateState,
                         reply:@escaping (SPUUserUpdateChoice)->Void) {
        cancellation = nil
        guard valid(item) else {
            fail("更新签名、版本或安装包信息不一致，已停止安装。")
            reply(.dismiss)
            return
        }
        // Resumed installations can quit immediately. Reserve an idle runtime here too.
        if state.stage == .installing { showReady(toInstallAndRelaunch:reply) }
        else { reply(.install) }
    }

    func showUpdateReleaseNotes(with downloadData:SPUDownloadData) {}
    func showUpdateReleaseNotesFailedToDownloadWithError(_ error:Error) {}

    func showUpdateNotFoundWithError(_ error:Error, acknowledgement:@escaping ()->Void) {
        fail("没有适用于这台 Mac 的新版安装包。请重新检查更新。")
        acknowledgement()
    }

    func showUpdaterError(_ error:Error, acknowledgement:@escaping ()->Void) {
        #if UPDATE_TESTS
        print("Sparkle:", error)
        #endif
        fail("下载或验证未通过，当前版本仍可使用。请检查网络后重试。")
        acknowledgement()
    }

    func showDownloadInitiated(cancellation:@escaping ()->Void) {
        self.cancellation = cancellation
        received = 0
        progress = 0
        change(.downloading)
    }

    func showDownloadDidReceiveExpectedContentLength(_ expectedContentLength:UInt64) {}
    func showDownloadDidReceiveData(ofLength length:UInt64) {
        guard let offer, phase == .downloading else { return }
        received = min(offer.bytes,received &+ length)
        progressChanged(Double(received)/Double(offer.bytes))
    }
    func showDownloadDidStartExtractingUpdate() {
        cancellation = nil
        progress = 0
        change(.extracting)
    }
    func showExtractionReceivedProgress(_ progress:Double) { progressChanged(progress) }

    func showReady(toInstallAndRelaunch reply:@escaping (SPUUserUpdateChoice)->Void) {
        installer = reply
        if shouldWait { change(.waiting,"更新已准备好，保存工作后再重启。") }
        else { requestRestart() }
    }

    func showInstallingUpdate(withApplicationTerminated terminated:Bool,
                              retryTerminatingApplication retry:@escaping ()->Void) {
        if !terminated {
            retryTermination = retry
            change(.restarting,"请先关闭弹窗，再重试重启。")
        }
    }
    func showUpdateInstalledAndRelaunched(_ relaunched:Bool, acknowledgement:@escaping ()->Void) {
        acknowledgement()
    }
    func dismissUpdateInstallation() { cancellation = nil }
}
