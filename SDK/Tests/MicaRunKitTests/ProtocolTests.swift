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

    static func compatibility() throws {
        let legacy = Data(#"{"event":"ready","version":"0.15.0","protocol":1,"capabilities":["chat"],"models":[],"state":{"workers":0,"tasks":0,"idle":30,"cap":1073741824,"bits":0,"warm":"","pressure":"normal"}}"#.utf8)
        let hello = try JSONDecoder().decode(RuntimeInfo.self, from: legacy)
        precondition(hello.supports("chat") && !hello.supports("evaluate") && hello.shared == nil)
        let newer = try JSONDecoder().decode(Packet.self, from: Data(
            #"{"event":"failed","code":"integrity","message":"invalid data","future":1}"#.utf8))
        precondition(MicaError(newer, fallback: .runtime).code == .integrity)
        let key = JobKey()
        let saved = try JSONDecoder().decode(JobKey.self, from: JSONEncoder().encode(key))
        precondition(key.value.count == 64 && key.value == saved.value && saved.value != JobKey().value)
        precondition(!String(reflecting: key).contains(key.value) && !String(describing: key).contains(key.value))
        let defaults = ChatOptions()
        precondition(defaults.firstTextTimeout == nil)
        let legacyArgs = defaults.arguments([])
        precondition(legacyArgs["kvBits"] == nil && legacyArgs["contextWindow"] == nil && legacyArgs["overflow"] == nil)
        let windows = ChatOptions(kvBits:.q8,contextWindow:12288,overflow:.compact).arguments([])
        precondition(windows["kvBits"] as? Int == 8 && windows["contextWindow"] as? Int == 12288
                     && windows["overflow"] as? String == "compact")
        let event = try JSONDecoder().decode(Packet.self, from:Data(
            #"{"event":"done","engine":"llama.cpp","context":12288,"kvBits":8,"compacted":true,"diagnostics":{"outcome":"done","totalMs":215.2,"sampledPeakBytes":456,"longestStage":"prefill"}}"#.utf8))
        precondition(event.engine == "llama.cpp" && event.kvBits == 8 && event.compacted == true
                     && event.diagnostics?.sampledPeakBytes == 456 && event.diagnostics?.longestStage == "prefill")
        let precision = try JSONDecoder().decode(RuntimeDiagnostics.self, from: Data(
            #"{"outcome":"done","totalMs":1250,"kvBeforeBits":16,"kvBits":8,"kvChangeToken":28,"kvReservationDelta":1024,"kvChangeReason":"budget","kvResumeMs":32,"mlpAdjustedLayers":4,"mlpTotalLayers":28,"mlpBaseBits":4,"mlpLowBits":3,"mlpRestored":true}"#.utf8))
        precondition(precision.kvBeforeBits == 16 && precision.kvBits == 8 && precision.kvChangeToken == 28
                     && precision.kvReservationDelta == 1024 && precision.kvChangeReason == "budget"
                     && precision.kvResumeMs == 32 && precision.mlpAdjustedLayers == 4
                     && precision.mlpTotalLayers == 28 && precision.mlpBaseBits == 4
                     && precision.mlpLowBits == 3 && precision.mlpRestored == true)
        let options = ChatOptions(firstTextTimeout: 1.5)
        precondition(options.firstTextTimeout == 1.5 && options.arguments([])["firstTextTimeout"] == nil)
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
        try ProtocolChecks.compatibility()
        print("PASS segmentation, PCM, precision, grant redaction, v1 compatibility, errors, job keys")
    }
}
#else
final class ProtocolTests: XCTestCase {
    func testSentencesAcrossTokens() { ProtocolChecks.sentences() }
    func testCompatibility() throws { try ProtocolChecks.compatibility() }
    func testPCM() throws { try ProtocolChecks.pcm() }
    func testModelAndPrecisionStayTogether() { ProtocolChecks.precision() }
    func testNeverLogsGrantInDescription() { ProtocolChecks.invitation() }
}
#endif
