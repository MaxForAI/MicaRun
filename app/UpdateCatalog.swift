import Foundation

/// GitHub is used for discovery only. All download URLs are derived from local constants.
struct UpdateCatalog {
    private static let slug = "MicaHub/MicaRun"
    static let repository = "https://github.com/\(slug)"
    static let latest = URL(string:"https://api.github.com/repos/\(slug)/releases/latest")!
    static let interval: TimeInterval = 24 * 60 * 60
    private static let maxMetadataBytes = 1_048_576

    struct Version: Comparable {
        let text: String
        private let components: [Int]

        init?(_ text: String) {
            let fields = text.split(separator: ".", omittingEmptySubsequences: false)
            guard fields.count == 3, fields.allSatisfy({ field in
                (1...8).contains(field.count) && (field.count == 1 || field.first != "0") &&
                field.utf8.allSatisfy { (48...57).contains($0) }
            }) else { return nil }
            components = fields.compactMap { Int($0) }
            self.text = text
        }

        static func < (lhs: Version, rhs: Version) -> Bool {
            lhs.components.lexicographicallyPrecedes(rhs.components)
        }
    }

    struct Release: Decodable {
        struct Asset: Decodable {
            let name: String
            let size: UInt64
            let state: String
        }
        let tag_name: String
        let draft: Bool
        let prerelease: Bool
        let assets: [Asset]
    }

    struct Offer: Equatable {
        let version: Version
        let bytes: UInt64
        let repository: String

        var releaseURL: URL { URL(string: "\(repository)/releases/tag/v\(version.text)")! }
        var feedURL: URL { file("appcast.xml") }
        var archiveURL: URL { file(UpdateCatalog.archive(version)) }
        private func file(_ name: String) -> URL {
            URL(string:"\(repository)/releases/download/v\(version.text)/\(name)")!
        }
    }

    enum Problem: Error { case response, rateLimit, malformed }
    enum Result: Equatable {
        case current, ahead(String), incomplete(String), available(Offer)
    }

    static func archive(_ version: Version) -> String {
        "MicaRun-\(version.text)-full-arm64.dmg"
    }

    static func parse(_ data: Data, current: String, repository: String = repository) throws -> Result {
        guard data.count <= maxMetadataBytes,
              let release = try? JSONDecoder().decode(Release.self, from: data),
              !release.draft, !release.prerelease,
              release.tag_name.first == "v",
              let remote = Version(String(release.tag_name.dropFirst())),
              let local = Version(current) else { throw Problem.malformed }
        if remote == local { return .current }
        if remote < local { return .ahead(remote.text) }
        func uploaded(_ name: String, limit: UInt64) -> UInt64? {
            let matches = release.assets.filter { $0.name == name }
            guard matches.count == 1, let asset = matches.first, asset.state == "uploaded",
                  asset.size > 0, asset.size <= limit else { return nil }
            return asset.size
        }
        guard uploaded("appcast.xml", limit: 1_048_576) != nil,
              let size = uploaded(archive(remote), limit: 2_147_483_648) else { return .incomplete(remote.text) }
        return .available(Offer(version: remote, bytes: size, repository:repository))
    }

    static func fetch() async throws -> Data {
        let config = URLSessionConfiguration.ephemeral
        config.urlCredentialStorage = nil
        config.httpCookieStorage = nil
        config.urlCache = nil
        config.timeoutIntervalForResource = 25
        let session = URLSession(configuration:config)
        defer { session.finishTasksAndInvalidate() }
        var request = URLRequest(url:latest, cachePolicy:.reloadIgnoringLocalCacheData, timeoutInterval:15)
        request.setValue("application/vnd.github+json", forHTTPHeaderField:"Accept")
        request.setValue("MicaRun-Updater", forHTTPHeaderField:"User-Agent")
        let (bytes, response) = try await session.bytes(for:request)
        guard let http = response as? HTTPURLResponse, http.url == latest else { throw Problem.response }
        switch http.statusCode {
        case 200:
            guard response.expectedContentLength <= maxMetadataBytes else { throw Problem.malformed }
            var data = Data()
            for try await byte in bytes {
                guard data.count < maxMetadataBytes else { throw Problem.malformed }
                data.append(byte)
            }
            return data
        case 403,429: throw Problem.rateLimit
        default: throw Problem.response
        }
    }
}
