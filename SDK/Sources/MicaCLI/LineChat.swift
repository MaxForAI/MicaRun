import Foundation
import MicaRunKit

/// Each line is an independent prompt. Reuse the owner and its prefix cache,
/// without appending previous messages or writing a conversation log.
enum LineChat {
    struct Input: Decodable {
        let text: String
        let maxTokens: Int?
        let temperature: Double?
    }

    @MainActor static func run(_ kit: MicaRuntime, model: String, precision: Precision, cache: PrefixCache,
                               kv: KVPrecision, window: Int, overflow: ContextOverflow) async throws {
        let decoder = JSONDecoder()
        var index = 0
        for try await line in FileHandle.standardInput.bytes.lines {
            index += 1
            guard line.utf8.count <= 512*1024,
                  let item = try? decoder.decode(Input.self, from:Data(line.utf8)) else {
                throw MicaError("第 \(index) 条输入格式不正确，请每行提供一个含 text 的 JSON 对象。",
                                code:.invalidRequest)
            }
            let options = ChatOptions(model:model, precision:precision, maxTokens:item.maxTokens ?? 256,
                                      temperature:item.temperature ?? 0.4, cache:cache, kvBits:kv,
                                      contextWindow:window, overflow:overflow)
            var result: Packet?
            for try await packet in try await kit.chat([ChatMessage(.user,item.text)],options:options) {
                if packet.event == .done { result = packet }
            }
            guard let result, let text = result.text else { throw MicaError("第 \(index) 条回答没有正常结束。") }
            var row: [String:Any] = ["index":index, "text":text]
            row["model"] = result.model
            row["bits"] = result.bits
            row["engine"] = result.engine
            row["context"] = result.context
            row["kvBits"] = result.kvBits
            if let metrics = result.diagnostics {
                row["diagnostics"] = try JSONSerialization.jsonObject(with:JSONEncoder().encode(metrics))
            }
            row["tokens"] = result.tokens
            row["cold"] = result.cold
            row["prefixTokens"] = result.prefixTokens
            row["cacheSource"] = result.cacheSource
            row["diskSaved"] = result.diskSaved
            row["diskDecision"] = result.diskDecision
            var data = try JSONSerialization.data(withJSONObject:row,options:.sortedKeys)
            data.append(10)
            try FileHandle.standardOutput.write(contentsOf:data)
        }
    }
}
