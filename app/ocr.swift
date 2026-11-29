import Foundation
import Vision
import ImageIO

let args = CommandLine.arguments
guard args.count == 3 else { exit(1) }
let source = URL(fileURLWithPath: args[1])
let paths = try FileManager.default.contentsOfDirectory(at: source, includingPropertiesForKeys: nil).filter { $0.pathExtension == "jpg" }.sorted { $0.lastPathComponent < $1.lastPathComponent }
var results: [[String: Any]] = []
for path in paths {
    autoreleasepool {
        guard let source = CGImageSourceCreateWithURL(path as CFURL, nil), let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else { return }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["zh-Hans", "en-US"]
        request.usesLanguageCorrection = true
        do {
            try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
            let observations = (request.results ?? []).compactMap { o -> [String: Any]? in
                guard let t = o.topCandidates(1).first else { return nil }
                return ["text": t.string, "confidence": t.confidence, "x": o.boundingBox.minX, "y": o.boundingBox.minY, "width": o.boundingBox.width, "height": o.boundingBox.height]
            }
            results.append(["filename": path.lastPathComponent, "observations": observations])
        } catch {
            results.append(["filename": path.lastPathComponent, "error": "OCR_FAILED"])
        }
    }
}
let data = try JSONSerialization.data(withJSONObject: results, options: [.prettyPrinted, .sortedKeys])
try data.write(to: URL(fileURLWithPath: args[2]), options: .atomic)
