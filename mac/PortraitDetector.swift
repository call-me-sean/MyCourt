import Foundation
import Vision

@main
struct PortraitDetector {
  static func main() {
    // Overlapping regions make distant players larger for Vision.
    let requests = (0..<3).map { column in
      let request = VNDetectHumanRectanglesRequest()
      request.upperBodyOnly = false
      request.regionOfInterest = CGRect(x: Double(column) * 0.27, y: 0, width: 0.46, height: 0.67)
      return request
    }

    do {
      let paths = try JSONDecoder().decode(
        [String].self, from: FileHandle.standardInput.readDataToEndOfFile())
      let detections = try paths.map { path in
        let handler = VNImageRequestHandler(url: URL(fileURLWithPath: path))
        try handler.perform(requests)
        return requests.flatMap { request in
          (request.results ?? []).map { observation in
            let box = observation.boundingBox
            // Convert normalized Vision coordinates to a top-left image origin.
            return [box.minX, 1 - box.maxY, box.maxX, 1 - box.minY, Double(observation.confidence)]
          }
        }
      }
      FileHandle.standardOutput.write(try JSONEncoder().encode(detections))
    } catch {
      FileHandle.standardError.write(Data("Apple Vision: \(error.localizedDescription)\n".utf8))
      exit(EXIT_FAILURE)
    }
  }
}
