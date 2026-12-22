// Synthetic media fixture for regression testing in a private temporary directory.
import AppKit
import AVFoundation
import CoreVideo

func check(_ value:Bool) throws {
    if !value { throw CocoaError(.fileWriteUnknown) }
}

func run(_ program:String, _ args:[String]) throws {
    let command = Process()
    command.executableURL = URL(fileURLWithPath:program)
    command.arguments = args
    try command.run()
    command.waitUntilExit()
    try check(command.terminationStatus == 0)
}

let width = 1120, height = 630

func card(_ index:Int, pool:CVPixelBufferPool) throws -> CVPixelBuffer {
    var result:CVPixelBuffer?
    try check(CVPixelBufferPoolCreatePixelBuffer(nil,pool,&result) == kCVReturnSuccess)
    let pixel = result!
    CVPixelBufferLockBaseAddress(pixel,[])
    defer { CVPixelBufferUnlockBaseAddress(pixel,[]) }
    let context = CGContext(data:CVPixelBufferGetBaseAddress(pixel),width:width,height:height,
        bitsPerComponent:8, bytesPerRow:CVPixelBufferGetBytesPerRow(pixel),
        space:CGColorSpaceCreateDeviceRGB(),
        bitmapInfo:CGImageAlphaInfo.premultipliedFirst.rawValue|CGBitmapInfo.byteOrder32Little.rawValue)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(cgContext:context, flipped:false)
    let values = [("Local AI", "本地智能", 0.707), ("Speech", "语音识别", 0.49), ("Memory", "内存管理", 0.07)]
    let (title,subtitle,hue) = values[index]
    let accent = NSColor(hue:hue, saturation:0.64, brightness:0.84, alpha:1)
    NSColor.white.setFill()
    NSRect(x:0,y:0,width:width,height:height).fill()
    accent.setFill()
    NSRect(x:0,y:0,width:30,height:height).fill()
    let color = NSColor(calibratedRed:0.12,green:0.12,blue:0.17,alpha:1)
    func text(_ s:String,_ size:CGFloat,_ y:CGFloat,_ c:NSColor) {
        (s as NSString).draw(at:NSPoint(x:98,y:y),withAttributes:[
            .font:NSFont.systemFont(ofSize:size,weight:.semibold), .foregroundColor:c])
    }
    text("MicaRun",44,485,accent)
    text(title,101,295,color)
    text(subtitle,68,172,color)
    for j in 0..<3 {
        (j==index ? accent : NSColor(white:0.88,alpha:1)).setFill()
        NSBezierPath(roundedRect:NSRect(x:98+j*96,y:90,width:85,height:9),xRadius:4,yRadius:4).fill()
    }
    NSGraphicsContext.restoreGraphicsState()
    return pixel
}

@main struct MakeClip {
    static func main() async throws {
        let folder = URL(fileURLWithPath:CommandLine.arguments[1], isDirectory:true)
        let silent = folder.appendingPathComponent("silent.mov")
        let sound = folder.appendingPathComponent("voice.aiff")
        let audio = folder.appendingPathComponent("voice.m4a")
        let clip = folder.appendingPathComponent("演示 01.mov")
        let writer = try AVAssetWriter(outputURL:silent, fileType:.mov)
        let input = AVAssetWriterInput(mediaType:.video,outputSettings:[
            AVVideoCodecKey:AVVideoCodecType.h264,AVVideoWidthKey:width,AVVideoHeightKey:height])
        let frames = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput:input, sourcePixelBufferAttributes:[
            kCVPixelBufferPixelFormatTypeKey as String:kCVPixelFormatType_32BGRA,
            kCVPixelBufferWidthKey as String:width, kCVPixelBufferHeightKey as String:height])
        writer.add(input)
        try check(writer.startWriting())
        writer.startSession(atSourceTime:.zero)
        let pool = frames.pixelBufferPool!
        let repeats = CommandLine.arguments.count > 2 ? Int(CommandLine.arguments[2]) ?? 0 : 1
        try check((1...20).contains(repeats))
        for i in 0..<(3 * repeats) {
            let pixel = try card(i % 3,pool:pool)
            for j in 0..<12 {
                var wait = 0
                while !input.isReadyForMoreMediaData {
                    try await Task.sleep(nanoseconds:20_000_000)
                    wait += 1
                    try check(wait < 500)
                }
                let t = CMTime(value:Int64(i*12+j),timescale:6)
                try check(frames.append(pixel,withPresentationTime:t))
            }
        }
        input.markAsFinished()
        await writer.finishWriting()
        try check(writer.status == .completed)
        try run("/usr/bin/say", ["-v","Tingting","-o",sound.path,"你好，今天天气很好，我们一起去公园散步。"])
        try run("/usr/bin/afconvert", ["-f","m4af","-d","aac","-b","64000",sound.path,audio.path])
        let mix = AVMutableComposition()
        for (url,kind) in [(silent,AVMediaType.video), (audio,AVMediaType.audio)] {
            let asset = AVURLAsset(url:url)
            let source = try await asset.loadTracks(withMediaType:kind).first!
            let target = mix.addMutableTrack(withMediaType:kind,preferredTrackID:kCMPersistentTrackID_Invalid)!
            let range = try await source.load(.timeRange)
            try target.insertTimeRange(range,of:source,at:.zero)
        }
        let export = AVAssetExportSession(asset:mix, presetName:AVAssetExportPresetPassthrough)!
        if #available(macOS 15, *) {
            try await export.export(to:clip,as:.mov)
        } else {
            export.outputURL = clip
            export.outputFileType = .mov
            await export.export()
            try check(export.status == .completed)
        }
        print("Test movie generated")
    }
}
