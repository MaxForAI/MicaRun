// One local, silent H.264 output. All paths come from the controller's private job folder.
import AVFoundation
import AppKit
import CoreVideo
import Darwin

private enum ExportError: Error { case missing, malformed, encoding }

private func frame(_ bytes: Data, _ width: Int, _ height: Int, _ pool: CVPixelBufferPool) throws -> CVPixelBuffer {
    guard bytes.count == width * height * 3 else { throw ExportError.malformed }
    var buffer: CVPixelBuffer?
    guard CVPixelBufferPoolCreatePixelBuffer(nil, pool, &buffer) == kCVReturnSuccess,
          let pixel = buffer, CVPixelBufferLockBaseAddress(pixel, []) == kCVReturnSuccess
    else { throw ExportError.encoding }
    defer { CVPixelBufferUnlockBaseAddress(pixel, []) }
    guard let base = CVPixelBufferGetBaseAddress(pixel) else { throw ExportError.encoding }
    let stride = CVPixelBufferGetBytesPerRow(pixel)
    bytes.withUnsafeBytes { raw in
        let source = raw.bindMemory(to: UInt8.self)
        for row in 0..<height {
            let target = base.advanced(by: row * stride).assumingMemoryBound(to: UInt8.self)
            var i = row * width * 3
            for x in 0..<width {
                target[4*x] = source[i+2]
                target[4*x+1] = source[i+1]
                target[4*x+2] = source[i]
                target[4*x+3] = 255
                i += 3
            }
        }
    }
    return pixel
}

@main private struct MovieWriter {
    static func main() async throws {
        let args = CommandLine.arguments
        guard args.count == 7, let width = Int(args[2]), let height = Int(args[3]),
              let count = Int(args[4]), let fps = Int32(args[5]), let parent = Int32(args[6]),
              (16...832).contains(width), (16...480).contains(height),
              (1...81).contains(count), (1...30).contains(fps), getppid() == parent
        else { throw ExportError.malformed }
        let dir = URL(fileURLWithPath: args[1], isDirectory: true)
        let raw = dir.appendingPathComponent("frames.rgb")
        let movie = dir.appendingPathComponent("clip.mp4")
        let reader = try FileHandle(forReadingFrom: raw)
        defer { try? reader.close() }
        let expected = width * height * 3
        guard try reader.seekToEnd() == UInt64(expected * count) else { throw ExportError.malformed }
        try reader.seek(toOffset: 0)
        let writer = try AVAssetWriter(outputURL: movie, fileType: .mp4)
        let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264,
            AVVideoWidthKey: width, AVVideoHeightKey: height,
            AVVideoCompressionPropertiesKey: [
                AVVideoAverageBitRateKey: max(900_000, width * height * 14),
                AVVideoAllowFrameReorderingKey: false, AVVideoExpectedSourceFrameRateKey: fps
            ]
        ])
        // Multiples of the frame rate keep timestamps exact. The default
        // 600-tick clock would alternate lengths for 16 fps.
        writer.movieTimeScale = fps * 100
        input.mediaTimeScale = fps * 100
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input,
            sourcePixelBufferAttributes: [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
                kCVPixelBufferWidthKey as String: width, kCVPixelBufferHeightKey as String: height
            ])
        guard writer.canAdd(input) else { throw ExportError.encoding }
        writer.add(input)
        guard writer.startWriting() else { throw ExportError.encoding }
        writer.startSession(atSourceTime: .zero)
        guard let pool = adaptor.pixelBufferPool else { throw ExportError.encoding }
        for index in 0..<count {
            var attempts = 0
            while !input.isReadyForMoreMediaData {
                attempts += 1
                guard attempts < 1000, writer.status == .writing, getppid() == parent
                else { throw ExportError.encoding }
                try await Task.sleep(nanoseconds: 10_000_000)
            }
            guard getppid() == parent, let data = try reader.read(upToCount: expected)
            else { throw ExportError.missing }
            let buffer = try frame(data, width, height, pool)
            let time = CMTime(value: Int64(index), timescale: fps)
            guard adaptor.append(buffer, withPresentationTime: time) else { throw ExportError.encoding }
        }
        writer.endSession(atSourceTime: CMTime(value: Int64(count), timescale: fps))
        input.markAsFinished()
        await writer.finishWriting()
        guard writer.status == .completed else { throw ExportError.encoding }
        let asset = AVURLAsset(url: movie)
        let duration = try await asset.load(.duration).seconds
        guard duration.isFinite, abs(duration * Double(fps) - Double(count)) < 0.25
        else { throw ExportError.encoding }
        let generator = AVAssetImageGenerator(asset: asset)
        generator.maximumSize = CGSize(width: 640, height: 480)
        let image = try await generator.image(at: CMTime(value: Int64(count / 2), timescale: fps)).image
        guard let jpg = NSBitmapImageRep(cgImage: image).representation(using: .jpeg, properties: [.compressionFactor:0.87])
        else { throw ExportError.encoding }
        try jpg.write(to: dir.appendingPathComponent("preview.jpg"), options: .atomic)
    }
}
