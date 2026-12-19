import AppKit

// Run only inside the throwaway bundles made by update_test.py.
@main
@MainActor
final class UpdateCheck: NSObject, NSApplicationDelegate {
    let root = Bundle.main.bundleURL.deletingLastPathComponent()
    let defaults = UserDefaults.standard
    var updates: AppUpdates!
    var previous = ""
    var tried = false
    var reservations = 0
    var checks = 0

    static func main() {
        let session = UpdateCheck()
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        app.delegate = session
        withExtendedLifetime(session) { app.run() }
    }

    func record(_ phase:String) {
        let file = root.appendingPathComponent("events")
        let log = (try? String(contentsOf:file,encoding:.utf8)) ?? ""
        try! (log+phase+"\n").write(to:file,atomically:true,encoding:.utf8)
    }

    func done(_ reason:String) {
        record(reason)
        updates?.close()
        if let id = Bundle.main.bundleIdentifier {
            defaults.removePersistentDomain(forName:id)
        }
        DispatchQueue.main.async { NSApp.terminate(nil) }
    }

    func applicationDidFinishLaunching(_ notification:Notification) {
        guard let id = Bundle.main.bundleIdentifier, id.hasPrefix("app.micarun.updatetest."),
              let repo = Bundle.main.infoDictionary?["TestRepository"] as? String,
              repo.hasPrefix("http://127.0.0.1:") else { exit(2) }
        if Bundle.main.infoDictionary?["CFBundleVersion"] as? String == "1101" {
            done(defaults.string(forKey:"existing") == "preserved" ? "relaunched" : "lost-defaults")
            return
        }
        defaults.set("preserved",forKey:"existing")
        let scenario = try! String(contentsOf:root.appendingPathComponent("scenario"),encoding:.utf8)
        let data = try! Data(contentsOf:root.appendingPathComponent("latest.json"))
        updates = AppUpdates(defaults:defaults,repository:repo) { [weak self] in
            self?.checks += 1
            return data
        }
        updates.sendToEngine = { [weak self] msg in
            guard let self, msg["op"] as? String == "reserveRestart", let ticket = msg["ticket"] as? String else { return }
            self.reservations += 1
            DispatchQueue.main.async {
                self.updates.restartChecked(ticket:ticket,allowed:self.reservations > 1)
            }
        }
        updates.deliver = { [weak self] msg in
            guard let self, let phase = msg["phase"] as? String, phase != self.previous else { return }
            self.previous = phase
            self.record(phase)
            DispatchQueue.main.async {
                switch phase {
                case "available":
                    if self.tried {
                        self.done(scenario.hasPrefix("cancel") ? "cancelled" : "rejected")
                        return
                    }
                    self.tried = true
                    // An automatic discovery must be cached. Reopening must not poll again.
                    let cached = AppUpdates(defaults:self.defaults,repository:repo) { fatalError("unexpected poll") }
                    cached.start()
                    precondition(cached.offer == self.updates.offer && self.checks == 1)
                    cached.close()
                    self.updates.install()
                case "waiting":
                    precondition(self.reservations == 1)
                    if scenario == "cancel-ready" { self.updates.cancel() }
                    else { self.updates.install() }
                case "downloading":
                    if scenario == "cancel" { self.updates.cancel() }
                case "error", "incomplete":
                    self.done("unexpected-\(phase)")
                default: break
                }
            }
        }
        updates.start()
        if scenario != "upgrade" {
            updates.setAutomatic(false)
            updates.check()
        }
        DispatchQueue.main.asyncAfter(deadline:.now()+60) { self.done("timeout") }
    }
}
