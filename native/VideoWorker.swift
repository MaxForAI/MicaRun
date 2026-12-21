// Standalone Apple Vision worker. No paths ever appear in stdout or diagnostics.
import Foundation
import AVFoundation
import CoreML
import Vision
import ImageIO
import UniformTypeIdentifiers

private struct Failure: Error {
    let message: String
    init(_ message:String) { self.message = message }
}

private func emit(_ body:[String:Any]) throws {
    var data = try JSONSerialization.data(withJSONObject:body)
    data.append(10)
    try FileHandle.standardOutput.write(contentsOf:data)
}

private func preview(_ image: CGImage) throws -> String {
    let scale = min(1, 288.0 / Double(max(image.width,image.height)))
    let w = max(1, Int(Double(image.width)*scale)), h = max(1, Int(Double(image.height)*scale))
    let data = NSMutableData()
    guard let context = CGContext(data:nil, width:w, height:h, bitsPerComponent:8, bytesPerRow:0,
                                  space:CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo:CGImageAlphaInfo.noneSkipLast.rawValue),
          let dest = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil)
    else { throw Failure("无法创建画面预览。") }
    context.interpolationQuality = .medium
    context.draw(image, in:CGRect(x:0,y:0,width:w,height:h))
    guard let scaled = context.makeImage() else { throw Failure("无法缩放画面。") }
    let opts = [kCGImageDestinationLossyCompressionQuality:0.68] as CFDictionary
    CGImageDestinationAddImage(dest, scaled, opts)
    guard CGImageDestinationFinalize(dest) else { throw Failure("预览编码失败。") }
    return data.base64EncodedString()
}

private func configure(_ request: VNRequest, preferCPU: Bool) {
    request.preferBackgroundProcessing = true
    if let available = try? request.supportedComputeStageDevices[.main] {
        // Keep Metal available for the text engine whenever Vision allows.
        for device in available {
            if case .neuralEngine = device, !preferCPU {
                request.setComputeDevice(device, for:.main)
                return
            }
        }
        for device in available {
            if case .cpu = device {
                request.setComputeDevice(device, for:.main)
                return
            }
        }
    }
}

private enum AnalysisError: Error { case unavailable }

private final class Analyzer {
    private let ocr = VNRecognizeTextRequest()
    private let classifier = VNClassifyImageRequest()
    init(model: String, preferCPU: Bool = false) throws {
        let revision = model == "apple-vision-v2" ? VNRecognizeTextRequestRevision2 : VNRecognizeTextRequestRevision3
        guard VNRecognizeTextRequest.supportedRevisions.contains(revision) else {
            throw Failure("这台 Mac 不支持所选的文字识别版本。")
        }
        ocr.revision = revision
        ocr.recognitionLevel = .accurate
        ocr.recognitionLanguages = ["zh-Hans", "en-US"]
        ocr.usesLanguageCorrection = true
        ocr.minimumTextHeight = 0.018
        configure(ocr, preferCPU: preferCPU)
        configure(classifier, preferCPU: preferCPU)
    }

    func analyze(_ image:CGImage, index:Int, time:Double, total:Int) throws {
        try autoreleasepool {
            let handler = VNImageRequestHandler(cgImage:image, orientation:.up, options:[:])
            do { try handler.perform([ocr,classifier]) }
            catch { throw AnalysisError.unavailable }
            let lines = (ocr.results ?? []).prefix(40).compactMap {
                $0.topCandidates(1).first?.string
            }.joined(separator:"\n")
            let results = (classifier.results ?? []).filter { $0.confidence >= 0.10 }.prefix(4)
            let tags = results.map { $0.identifier.replacingOccurrences(of:"_", with:" ") }
            try emit(["event":"frame", "index":index, "total":total, "timeMs":Int(time*1000),
                      "text":String(lines.prefix(1600)), "tags":tags, "thumbnail":try preview(image)])
        }
    }
}

private func extract(_ asset: AVAsset, dest:URL) async -> Bool {
    guard let session = AVAssetExportSession(asset:asset, presetName:AVAssetExportPresetAppleM4A)
    else { return false }
    if #available(macOS 15, *) {
        do { try await session.export(to:dest, as:.m4a); return true }
        catch { return false }
    }
    session.outputURL = dest
    session.outputFileType = .m4a
    await session.export()
    return session.status == .completed
}

private func process() async throws {
    let args = CommandLine.arguments
    guard args.count == 7, ["apple-vision", "apple-vision-v2"].contains(args[6]),
          let step = Int(args[2]), [1,2,5,10,30].contains(step),
          let start = Int(args[3]), start >= 0, let parent = Int32(args[5]),
          parent > 1 && getppid() == parent else { throw Failure("视频任务参数无效。") }
    Task.detached {
        while getppid() == parent { try? await Task.sleep(nanoseconds:500_000_000) }
        _exit(0)
    }
    let url = URL(fileURLWithPath:args[1])
    let localOptions:[String:Any] = [
        AVURLAssetReferenceRestrictionsKey: AVAssetReferenceRestrictions.forbidAll.rawValue,
        AVURLAssetPreferPreciseDurationAndTimingKey:true
    ]
    let asset = AVURLAsset(url:url, options:localOptions)
    guard !(try await asset.loadTracks(withMediaType:.video)).isEmpty else {
        throw Failure("没有可解码的视频轨道。")
    }
    let duration = try await asset.load(.duration).seconds
    guard duration.isFinite && duration>0 && duration<=1800 else {
        throw Failure("请使用时长在 30 分钟以内的本地视频。")
    }
    let hasAudio = !(try await asset.loadTracks(withMediaType:.audio)).isEmpty
    let interval = max(Double(step),duration / 120)
    let total = min(120, max(1,Int(ceil(duration/interval))))
    guard start <= total else { throw Failure("视频长度已发生变化，请重新选择。") }
    try emit(["event":"videoInfo", "total":total, "duration":duration,
              "interval":interval, "hasAudio":hasAudio])
    let generator = AVAssetImageGenerator(asset:asset)
    generator.appliesPreferredTrackTransform = true
    generator.maximumSize = CGSize(width:1280,height:960)
    generator.requestedTimeToleranceBefore = CMTime(seconds:0.1, preferredTimescale:600)
    generator.requestedTimeToleranceAfter = CMTime(seconds:0.15, preferredTimescale:600)
    var analyzer = try Analyzer(model:args[6])
    var usedRetry = false
    for index in start..<total {
        let at = CMTime(seconds:Double(index)*interval, preferredTimescale:600)
        let result = try await generator.image(at:at)
        let timestamp = result.actualTime.seconds
        guard timestamp.isFinite else { throw Failure("视频时间信息缺失。") }
        // Retry only a failed Vision request, before emitting the frame.
        // Never repeat a delivered frame or mask an encoder/pipe failure.
        while true {
            do {
                #if VISION_CHECKS
                let fault = ProcessInfo.processInfo.environment["MICARUN_TEST_VISION_FAULT"]
                if index == start && (fault == "always" || (fault == "once" && !usedRetry)) {
                    throw AnalysisError.unavailable
                }
                #endif
                try analyzer.analyze(result.image, index:index, time:max(0,timestamp), total:total)
                break
            } catch AnalysisError.unavailable {
                guard !usedRetry else {
                    throw Failure("系统画面分析不可用，请检查 macOS 对图像分类与文字识别的支持。")
                }
                usedRetry = true
                try emit(["event":"analysisRetry","index":index])
                try await Task.sleep(nanoseconds:180_000_000)
                analyzer = try Analyzer(model:args[6], preferCPU:true)
            }
        }
    }
    var status = hasAudio ? "skipped" : "silent"
    if hasAudio && args[4] != "-" {
        try emit(["event":"extract"])
        let exported = await extract(asset,dest:URL(fileURLWithPath:args[4]))
        status = exported ? "ready" : "failed"
    }
    try emit(["event":"complete", "audio":status, "total":total, "duration":duration])
}

@main struct VideoWorker {
    static func main() async {
        do { try await process() }
        catch {
            let message = (error as? Failure)?.message ?? "无法读取这段视频，请检查文件、轨道或编码。"
            try? emit(["event":"error","message":message])
            _exit(1)
        }
    }
}
