// Usage: swift mac/assets/mask-icon.swift <rendered.png> <out.png>  (cuts the render to the rounded square)
// Makes everything outside the icon's rounded square transparent, with an anti-aliased edge.
// Matches the shape in icon.svg: x/y 100..924, corner radius 186.
import AppKit
let src = NSBitmapImageRep(data: try! Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1])))!
let w = src.pixelsWide, h = src.pixelsHigh
// work on the source's own pixels and color profile, so colors stay exactly as rendered
precondition(src.bitsPerSample == 8 && src.samplesPerPixel == 4 && !src.isPlanar, "expected 8-bit RGBA")
let out = src
let bpr = src.bytesPerRow
let premultiplied = !src.bitmapFormat.contains(.alphaNonpremultiplied)
let (x0, y0, x1, y1, r, inset) = (100.0, 100.0, 924.0, 924.0, 186.0, 1.5)  // inset trims Quick Look's white edge blend
let p = out.bitmapData!
for y in 0..<h {
    for x in 0..<w {
        let px = Double(x) + 0.5, py = Double(y) + 0.5
        // signed distance to the rounded rectangle (negative inside)
        let cx = min(max(px, x0 + r), x1 - r), cy = min(max(py, y0 + r), y1 - r)
        let d = ((px - cx) * (px - cx) + (py - cy) * (py - cy)).squareRoot() - r + inset
        let a = min(max(0.5 - d, 0), 1)
        if a >= 1 { continue }
        let i = y * bpr + x * 4
        let alphaFirst = src.bitmapFormat.contains(.alphaFirst)
        let ai = alphaFirst ? i : i + 3, ci = alphaFirst ? i + 1 : i
        let old = Double(p[ai]) / 255
        p[ai] = UInt8(old * a * 255)
        if premultiplied { for k in 0..<3 { p[ci + k] = UInt8(Double(p[ci + k]) * a) } }
    }
}
try! out.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[2]))
