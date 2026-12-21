import Foundation

/// This view can observe an explicitly authorized runtime. It cannot run tasks,
/// read text, open media, cancel work, or keep another app alive.
@MainActor final class Connections {
    private var observers = [String: MicaRuntime]()
    var deliver: ((Message) -> Void)?

    func refresh() {
        #if UI_CHECKS
        let folder = ProcessInfo.processInfo.environment["MICARUN_UI_CHECK"]
            .map { URL(fileURLWithPath: $0).appendingPathComponent("links") }
        #else
        let folder: URL? = nil
        #endif
        for invitation in StatusShare.available(in: folder) where observers[invitation.name] == nil {
            guard let kit = try? MicaRuntime(invitation: invitation) else { continue }
            let key = invitation.name
            observers[key] = kit
            kit.onState = { [weak self] _ in self?.publish() }
            kit.onDisconnect = { [weak self] _ in
                self?.observers.removeValue(forKey: key)
                self?.publish()
            }
        }
        publish()
    }

    func close() {
        for kit in observers.values { kit.close() }
        observers.removeAll()
        publish()
    }

    private func publish() {
        let items: [Message] = observers.values.compactMap { observer in
            guard let info = observer.info, info.capabilities == ["observe"],
                  let state = observer.state, let owner = state.clients?.first else { return nil }
            let model = info.models.first(where: { $0.id == state.warm })?.title ?? state.warm
            return ["name": owner.name, "model": model, "bits": state.bits,
                    "footprint": state.footprint ?? 0, "active": state.active ?? 0,
                    "workers": state.workers, "version": info.version]
        }
        deliver?(["event": "externalState", "items": items.sorted {
            (($0["name"] as? String) ?? "") < (($1["name"] as? String) ?? "")
        }])
    }
}
