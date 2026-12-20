import Foundation

/// One preference for AppKit, SwiftUI and the local content view. No system language changes.
enum AppLanguage {
    static let supported = ["zh-Hans", "en", "ja", "ko"]
    private static let preference = "MicaRunInterfaceLanguage"
    private static let rows: [String: [String]] = {
        guard let url = Bundle.main.url(forResource: "Messages", withExtension: "json"),
              let data = try? Data(contentsOf: url),
              let messages = try? JSONDecoder().decode([String: [String]].self, from: data)
        else { return [:] }
        return messages
    }()

    static func resolve(_ languages: [String]) -> String {
        for id in languages {
            let code = id.lowercased().split(whereSeparator: { $0 == "-" || $0 == "_" }).first.map(String.init)
            if code == "zh" { return "zh-Hans" }
            if let code, supported.contains(code) { return code }
        }
        return "en"
    }

    #if UI_CHECKS
    // UI checks should never inherit or write the user's language.
    private(set) static var choice = "zh-Hans"
    #else
    private(set) static var choice: String = {
        guard let id = UserDefaults.standard.string(forKey: preference), supported.contains(id)
        else { return "system" }
        return id
    }()
    #endif

    static var active: String { choice == "system" ? resolve(Locale.preferredLanguages) : choice }

    @discardableResult
    static func select(_ id: String) -> Bool {
        guard id == "system" || supported.contains(id) else { return false }
        choice = id
        #if !UI_CHECKS
        if id == "system" { UserDefaults.standard.removeObject(forKey: preference) }
        else { UserDefaults.standard.set(id, forKey: preference) }
        #endif
        return true
    }

    private static var index: Int { (supported.firstIndex(of: active) ?? 0) - 1 }

    static func text(_ source: String) -> String {
        let i = index
        guard i >= 0, let values = rows[source], values.indices.contains(i) else { return source }
        return values[i]
    }

    static var payload: [String: Any] {
        let i = index
        let dictionary = i < 0 ? [:] : rows.compactMapValues { $0.indices.contains(i) ? $0[i] : nil }
        return ["event":"language", "choice":choice, "active":active, "words":dictionary,
                "edition":Bundle.main.object(forInfoDictionaryKey:"MicaRunEdition") as? String ?? "full"]
    }

    static var initialScript: String {
        guard let json = try? JSONSerialization.data(withJSONObject:payload),
              let source = String(data:json,encoding:.utf8) else { return "" }
        return "window.micaLanguage = " + source + ";"
    }
}

/// Localize fixed interface strings only, never a transcript, file name or user draft.
func L(_ source: String) -> String { AppLanguage.text(source) }
