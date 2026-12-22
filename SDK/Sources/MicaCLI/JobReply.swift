import Foundation
import MicaRunKit

/// One URLSession per command. Its default serial delegate queue owns all
/// mutable state. Only the small diagnostic body is buffered in memory.
final class JobReply: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private let completion: CheckedContinuation<Void, Error>
    private let destination: URL?
    private var file: LeaseFile?
    private var failure: Error?
    private var errorStatus: Int?
    private var diagnostic = Data()
    private var received: Int64 = 0

    private init(_ output: String?, completion: CheckedContinuation<Void, Error>) {
        destination = output.map { URL(fileURLWithPath:$0) }
        self.completion = completion
    }

    static func receive(_ request: URLRequest, configuration: URLSessionConfiguration,
                        output: String?) async throws {
        try Task.checkCancellation()
        try await withCheckedThrowingContinuation { continuation in
            let receiver = JobReply(output, completion:continuation)
            let queue = OperationQueue()
            queue.maxConcurrentOperationCount = 1
            queue.qualityOfService = .userInitiated
            let session = URLSession(configuration:configuration, delegate:receiver, delegateQueue:queue)
            session.dataTask(with:request).resume()
            session.finishTasksAndInvalidate()
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping @Sendable (URLRequest?) -> Void) { completionHandler(nil) }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping @Sendable (URLSession.ResponseDisposition) -> Void) {
        do {
            guard let http = response as? HTTPURLResponse else { throw MicaError("本机服务没有响应。") }
            if ![200,202].contains(http.statusCode) {
                errorStatus = http.statusCode
            } else if let destination {
                guard http.expectedContentLength > 0,
                      ["application/json","audio/wav","video/mp4"].contains(http.mimeType ?? "") else {
                    throw MicaError("作业结果的格式或长度无效。")
                }
                file = try LeaseFile.stage(for:destination)
            } else if http.mimeType != "application/json" {
                throw MicaError("二进制结果请用 --output 指定新文件，作业已保留。")
            }
            completionHandler(.allow)
        } catch {
            failure = error
            completionHandler(.cancel)
        }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard failure == nil else { return }
        do {
            if errorStatus != nil { diagnostic.append(data.prefix(8192 - diagnostic.count)) }
            else if let file { try file.write(data) }
            else { try FileHandle.standardOutput.write(contentsOf:data) }
            received += Int64(data.count)
        } catch {
            failure = error
            dataTask.cancel()
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        do {
            if let error = failure ?? error { throw error }
            if let status = errorStatus {
                let json = try? JSONSerialization.jsonObject(with:diagnostic) as? [String:Any]
                let message = (json?["error"] as? [String:Any])?["message"] as? String
                throw MicaError("HTTP \(status) · \(message ?? "请检查本机授权和任务状态。")")
            }
            guard let response = task.response, received > 0,
                  response.expectedContentLength < 0 || received == response.expectedContentLength else {
                throw MicaError("作业结果不完整，请重新导出。")
            }
            if let destination {
                guard let file else { throw MicaError("未收到作业结果。") }
                try file.publish(to:destination)
                print("OK")
            } else {
                try FileHandle.standardOutput.write(contentsOf:Data([10]))
            }
            completion.resume()
        } catch {
            file?.remove()
            completion.resume(throwing:error)
        }
    }
}
