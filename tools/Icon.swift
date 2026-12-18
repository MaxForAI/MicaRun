import AppKit
let output = URL(fileURLWithPath:CommandLine.arguments[1])
try FileManager.default.createDirectory(at:output,withIntermediateDirectories:true)
func draw(_ n:Int, _ file:String) throws {
    let bitmap = NSBitmapImageRep(bitmapDataPlanes:nil, pixelsWide:n, pixelsHigh:n,
                 bitsPerSample:8, samplesPerPixel:4, hasAlpha:true, isPlanar:false,
                 colorSpaceName:.deviceRGB, bytesPerRow:0, bitsPerPixel:0)!
    NSGraphicsContext.saveGraphicsState()
    let ctx = NSGraphicsContext(bitmapImageRep:bitmap)!
    NSGraphicsContext.current = ctx
    let c = ctx.cgContext
    c.scaleBy(x:CGFloat(n)/1024,y:CGFloat(n)/1024)
    let outline = NSBezierPath(roundedRect:NSRect(x:100,y:100,width:824,height:824),
                               xRadius:190,yRadius:190)
    c.saveGState()
    c.setShadow(offset:CGSize(width:0,height:-14),blur:23,color:NSColor.black.withAlphaComponent(0.24).cgColor)
    NSColor.systemIndigo.setFill(); outline.fill()
    c.restoreGState()
    let sky = NSColor(srgbRed:0.54,green:0.46,blue:1,alpha:1)
    let iris = NSColor(srgbRed:0.275,green:0.19,blue:0.74,alpha:1)
    NSGradient(starting:sky,ending:iris)!.draw(in:outline,angle:-45)
    NSColor.white.withAlphaComponent(0.24).setStroke()
    outline.lineWidth=4; outline.stroke()
    func p(_ x:CGFloat,_ y:CGFloat)->NSPoint {NSPoint(x:100+x*12.875,y:924-y*12.875)}
    let l = NSBezierPath()
    l.move(to:p(11,47));l.line(to:p(11,20))
    l.curve(to:p(17,16), controlPoint1:p(11,15), controlPoint2:p(13,14))
    l.line(to:p(34,31));l.line(to:p(27,39));l.line(to:p(19,32));l.line(to:p(19,47));l.close()
    NSGradient(starting:.white,ending:NSColor(srgbRed:0.83,green:0.8,blue:1,alpha:1))!.draw(in:l,angle:-60)
    let r=NSBezierPath()
    r.move(to:p(22,42));r.line(to:p(45,17))
    r.curve(to:p(53,21),controlPoint1:p(50,13),controlPoint2:p(53,14))
    r.line(to:p(53,47));r.line(to:p(44,47));r.line(to:p(44,31));r.line(to:p(29,48));r.close()
    NSGradient(starting:.white,ending:NSColor(srgbRed:0.72,green:0.9,blue:1,alpha:1))!.draw(in:r,angle:-80)
    NSGraphicsContext.restoreGraphicsState()
    try bitmap.representation(using:.png,properties:[:])!.write(to:output.appendingPathComponent(file))
}
for n in [16,32,128,256,512] {
    try draw(n,"icon_\(n)x\(n).png")
    try draw(2*n,"icon_\(n)x\(n)@2x.png")
}
