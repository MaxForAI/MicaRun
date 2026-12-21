import Foundation
#if !CLT_CHECKS
import XCTest
@testable import MicaRunKit
#endif

enum ProtocolChecks {
    static func sentences() {
        var splitter = Sentences()
        precondition(splitter.push("今天有 1.").isEmpty)
        precondition(splitter.push("5 小时。Hi") == ["今天有 1.5 小时。"])
        precondition(splitter.push(" Mika. Good") == ["Hi Mika."])
        precondition(splitter.push(" night", final: true) == ["Good night"])
        precondition(splitter.push("", final: true).isEmpty)
    }

    static func pcm() throws {
        let sample = Data(#"{"event":"audio","pcm":"AQACAAMA","offset":0,"rate":24000}"#.utf8)
        let p = try JSONDecoder().decode(Packet.self, from: sample)
        precondition(p.pcm == Data([1,0,2,0,3,0]) && p.rate == 24000)
    }

    static func precision() {
        let opts = ChatOptions(model: "example", precision: .bits(4))
        let req = opts.arguments([ChatMessage(.user, "hi")])
        precondition(req["precision"] as? Int == 4 && req["model"] as? String == "example")
    }

    static func invitation() {
        let value = Invitation(path: "/tmp/wrong", token: "sensitive", name: "example")
        precondition(!String(reflecting: value).contains("sensitive"))
        precondition((try? Transport(invitation: value)) == nil)
    }
}

#if CLT_CHECKS
@main enum Check {
    static func main() throws {
        ProtocolChecks.sentences()
        try ProtocolChecks.pcm()
        ProtocolChecks.precision()
        ProtocolChecks.invitation()
        print("PASS segmentation, PCM, precision, grant redaction")
    }
}
#else
final class ProtocolTests: XCTestCase {
    func testSentencesAcrossTokens() { ProtocolChecks.sentences() }
    func testPCM() throws { try ProtocolChecks.pcm() }
    func testModelAndPrecisionStayTogether() { ProtocolChecks.precision() }
    func testNeverLogsGrantInDescription() { ProtocolChecks.invitation() }
}
#endif
