import Foundation

@main
struct UpdateCatalogCheck {
    static func main() throws {
        typealias Version = UpdateCatalog.Version
        precondition(Version("0.9.99")! < Version("0.10.0")!)
        precondition(Version("1.10.1")! > Version("1.10.0")!)
        for bad in ["", ".1.0","0.0.1.2","0.0","1.000.0","0.11.3-alpha","v0.11.0",
                    "2.1.0?url=f","1.1.0\n","2.99999999999999999999.0","0.-1.2","2.１.0"] {
            precondition(Version(bad) == nil, bad)
        }

        typealias Asset = [String: Any]
        let app: Asset = ["state":"uploaded", "name":"MicaRun-0.11.1-full-arm64.dmg", "size":500_000,
                          "browser_download_url":"https://example.invalid/untrusted"]
        let xml: Asset = ["state":"uploaded","name":"appcast.xml","size":2_048]
        func parse(_ assets:[Asset], tag:String = "v0.11.1", draft:Bool = false, prerelease:Bool = false)
        -> UpdateCatalog.Result? {
            let data = try! JSONSerialization.data(withJSONObject:[
                "assets":assets,"draft":draft,"prerelease":prerelease,"tag_name":tag
            ])
            return try? UpdateCatalog.parse(data,current:"0.11.0")
        }
        precondition(parse([],tag:"v0.11.0") == .current)
        precondition(parse([],tag:"v0.10.0") == .ahead("0.10.0"))
        precondition(parse([],tag:"v0.12.0-rc.1") == nil)
        precondition(parse([app,xml],draft:true) == nil)
        precondition(parse([app,xml],prerelease:true) == nil)
        var empty = app; empty["size"] = 0
        var large = app; large["size"] = 2_147_483_649
        var wrong = app; wrong["name"] = "MicaRun-0.11.1-arm64.dmg"
        var partial = xml; partial["state"] = "starter"
        var huge = xml; huge["size"] = 1_048_577
        for missing in [[app],[xml],[app,xml,app],[app,xml,xml],[app,partial],[app,huge],[empty,xml],[large,xml],[wrong,xml]] {
            precondition(parse(missing) == .incomplete("0.11.1"))
        }
        guard case let .available(offer) = parse([app,xml]) else { fatalError() }
        precondition(UpdateCatalog.latest.absoluteString == "https://api.github.com/repos/MicaHub/MicaRun/releases/latest")
        let base = "https://github.com/MicaHub/MicaRun/releases/"
        precondition(offer.bytes == 500_000)
        precondition(offer.releaseURL.absoluteString == base+"tag/v0.11.1")
        precondition(offer.feedURL.absoluteString == base+"download/v0.11.1/appcast.xml")
        precondition(offer.archiveURL.absoluteString == base+"download/v0.11.1/MicaRun-0.11.1-full-arm64.dmg")
        print("Release discovery, stable versions, attachment selection and fixed URLs passed")
    }
}
