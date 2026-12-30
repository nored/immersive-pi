import ARKit
import AudioToolbox
import AVFoundation
import Combine
import CoreImage
import UIKit

/// Records one walk around the room. All geometry is computed on the Mac.
///
/// The wall grid is computed from raw LiDAR distances. ARKit's own mesh is not
/// used: it was empty at the end of the first real scan.
///
/// Every photo gets its own ARAnchor. ARKit moves anchors when it recognises a
/// place again and corrects accumulated drift, so the poses written at the end
/// are the corrected ones. Poses at capture time are stored too, for comparison.
final class Scanner: NSObject, ObservableObject, ARSessionDelegate {
    enum State { case unavailable, ready, recording, saving, saved, failed }

    @Published private(set) var state = State.ready
    @Published private(set) var message = "Starting camera…"
    @Published private(set) var warning = false
    @Published private(set) var photos = 0
    @Published private(set) var coverage: WallCoverage?
    @Published private(set) var surfacePoints: [SIMD3<Float>] = []
    @Published private(set) var position: SIMD3<Float>?
    @Published private(set) var heading: Int?      // wall in view, 0 is the starting wall

    let session = ARSession()
    private let events = DispatchQueue(label: "roomscan.events")
    private let disk = DispatchQueue(label: "roomscan.disk")
    private let geometry = DispatchQueue(label: "roomscan.geometry", qos: .userInitiated)
    private let surface = Surface()   // owned by `geometry`
    private let images = CIContext()

    // Owned by `events`.
    private var folder: URL?
    private var records: [Photo] = []
    private var lastPose: simd_float4x4?
    private var lastTime = 0.0
    private var startDirection: SIMD3<Float>?
    private var views: [WallCoverage.View] = []
    private var lastCoverage = 0.0
    private var lastRedraw = 0.0
    private var measuring = false
    private var fraction = 0.0
    private var known: WallCoverage?              // the latest grid, for deciding where light is missing
    private var pendingWrites = 0
    private var motionPose: simd_float4x4?
    private var motionTime = 0.0
    private var blurred = true
    private var lostSince: Double?
    private lazy var link = RoomLink(queue: events)
    private lazy var probe = LightProbe(link: link) { [weak self] luma, colour, name in self?.keep(luma, colour, name) }
    private var stillSince: Double?
    private var lights: [WallCoverage.View] = []
    private var lightPoses: [simd_float4x4] = []
    private var photoWanted = false               // one photo with the pattern right before and after each light measurement
    private var probeAfterPhoto = false
    private var probeStarted = 0.0
    private var probePose = simd_float4x4()
    private var stillPose: simd_float4x4?

    struct Photo: Codable {
        let name: String
        let time: Double
        let tracking: String
        let intrinsics: [Float]           // row-major, pixels of the JPEG
        let imageSize: [Int]
        let depthSize: [Int]
        let captureCameraToWorld: [Float] // row-major, ARKit camera axes, metres
        var cameraToWorld: [Float]?       // the same pose after drift correction
        let anchor: UUID
        let exposure: Double
    }

    struct Plane: Codable {
        let alignment: String
        let classification: String
        let toWorld: [Float]
        let center: [Float]
        let width: Float
        let height: Float
        let rotationOnYAxis: Float
    }

    struct Summary: Codable {
        let format: String
        let created: String
        let device: String
        let system: String
        let complete: Bool
        let problem: String?
        let coverage: Double
        let photos: [Photo]
        let planes: [Plane]
        let lights: [LightProbe.Picture]
    }

    override init() {
        super.init()
        session.delegate = self
        session.delegateQueue = events
    }

    var buttonTitle: String {
        switch state {
        case .recording: return "Finish"
        case .saving: return "Saving…"
        case .saved, .failed: return "New scan"
        default: return "Start scan"
        }
    }
    var buttonEnabled: Bool { state != .unavailable && state != .saving }

    func toggle() { state == .recording ? finish(problem: nil) : start() }

    private func configuration() -> ARWorldTrackingConfiguration? {
        guard ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) else { return nil }
        let configuration = ARWorldTrackingConfiguration()
        configuration.worldAlignment = .gravity
        configuration.frameSemantics = .sceneDepth
        configuration.planeDetection = [.vertical, .horizontal]
        // Fewer frames per second allow a longer exposure in the dark.
        let usual = configuration.videoFormat.imageResolution
        if let slow = ARWorldTrackingConfiguration.supportedVideoFormats
            .filter({ $0.imageResolution == usual && $0.captureDeviceType == configuration.videoFormat.captureDeviceType })
            .min(by: { $0.framesPerSecond < $1.framesPerSecond }) { configuration.videoFormat = slow }
        return configuration
    }

    func preview() {
        UIApplication.shared.isIdleTimerDisabled = true
        guard let configuration = configuration() else {
            state = .unavailable
            message = "This device has no LiDAR scanner."
            return
        }
        session.run(configuration)
        events.async { self.link.start(); self.link.show(.pattern) }
        message = "Start anywhere. Point at a wall and tap Start scan."
    }

    private func start() {
        guard let configuration = configuration() else { return }
        let stamp = ISO8601DateFormatter().string(from: Date()).replacingOccurrences(of: ":", with: "-")
        let target = URL.documentsDirectory.appending(path: "Scans/\(stamp)")
        do {
            try FileManager.default.createDirectory(at: target, withIntermediateDirectories: true)
        } catch {
            state = .failed; warning = true
            message = "Cannot create the scan folder: \(error.localizedDescription)"
            return
        }
        events.sync {
            records = []; lastPose = nil; lastTime = 0; startDirection = nil; views = []; lastCoverage = 0; lastRedraw = 0; fraction = 0; known = nil
            pendingWrites = 0; motionPose = nil; blurred = true; lostSince = nil
            probe.reset(); stillSince = nil; lights = []; lightPoses = []; photoWanted = false; probeAfterPhoto = false
            link.start(); link.show(.pattern)
            folder = target
        }
        geometry.sync { surface.reset() }
        photos = 0; coverage = nil; surfacePoints = []; heading = nil; warning = false; state = .recording
        message = "Go to the red and yellow squares, in any order."
        session.run(configuration, options: [.resetTracking, .removeExistingAnchors])
    }

    // MARK: Recording (events queue)

    func session(_ session: ARSession, didUpdate frame: ARFrame) {
        guard let folder else { return }
        let pose = frame.camera.transform
        if probe.active {
            // Walking away spoils the average: stop and try again at the next quiet moment.
            if frame.timestamp - probeStarted > 15 || Self.angle(probePose, pose) > 12
                || simd_distance(probePose.columns.3, pose.columns.3) > 0.25 {
                probe.cancel(); stillSince = nil
                publish("You moved during the measurement. Stand still again.", warning: true)
            } else if probe.add(frame, session: session) {
                lights.append(view(frame, pose: pose)); lightPoses.append(pose)
                stillSince = nil; photoWanted = true
                AudioServicesPlaySystemSound(1057)
            }
            return
        }
        let hint = guidance(frame)
        if let hint { publish(hint, warning: true) }
        guard case .normal = frame.camera.trackingState else {
            // A short sound once per loss; the iPad has no vibration motor.
            if lostSince == nil { lostSince = frame.timestamp }
            if let since = lostSince, since > 0, frame.timestamp - since > 1.5, !records.isEmpty {
                AudioServicesPlaySystemSound(1073)
                lostSince = -1
            }
            return
        }
        lostSince = nil
        if startDirection == nil {
            let forward = -pose.columns.2
            startDirection = simd_normalize(SIMD3(forward.x, 0, forward.z))
        }
        measure(frame)
        if let lastPose {
            let moved = simd_distance(lastPose.columns.3, pose.columns.3)
            let angle = Self.angle(lastPose, pose)
            if !photoWanted {
                waitForProbe(frame, pose)
                guard frame.timestamp - lastTime >= 0.15, moved > 0.06 || angle > 5 else { return }
            }
        }
        guard hint == nil, !blurred, let depth = frame.sceneDepth, let confidence = depth.confidenceMap,
              pendingWrites < 3 else { return }

        let anchor = ARAnchor(name: "photo", transform: pose)
        session.add(anchor: anchor)
        let name = String(format: "%05d", records.count)
        let size = frame.camera.imageResolution
        records.append(Photo(
            name: name, time: frame.timestamp, tracking: "normal",
            intrinsics: (0..<3).flatMap { r in (0..<3).map { c in frame.camera.intrinsics[c][r] } },
            imageSize: [Int(size.width), Int(size.height)],
            depthSize: [CVPixelBufferGetWidth(depth.depthMap), CVPixelBufferGetHeight(depth.depthMap)],
            captureCameraToWorld: Self.rows(pose), cameraToWorld: nil,
            anchor: anchor.identifier, exposure: frame.camera.exposureDuration))
        lastPose = pose; lastTime = frame.timestamp; photoWanted = false
        views.append(view(frame, pose: pose))
        if probeAfterPhoto {
            probeAfterPhoto = false; probePose = pose; probeStarted = frame.timestamp
            publish("Stand still. Measuring the leftover light…", warning: false)
            probe.begin(at: frame.timestamp)
        }
        pendingWrites += 1
        let image = frame.capturedImage, depthMap = depth.depthMap
        disk.async {
            do {
                try self.write(image: image, depth: depthMap, confidence: confidence, name: name, to: folder)
                self.events.async { self.pendingWrites -= 1 }
            } catch {
                self.events.async { self.pendingWrites -= 1 }
                DispatchQueue.main.async { self.finish(problem: "Writing failed: \(error.localizedDescription)") }
            }
        }
        let count = records.count, done = fraction, measuringLight = probe.active, reachable = link.connected
        DispatchQueue.main.async {
            guard self.state == .recording else { return }
            self.photos = count; self.warning = false
            guard !measuringLight else { return }
            self.message = !reachable ? "No connection to the room. The walls are scanned, the leftover light is not."
                : done < 0.9 ? "Red and yellow: walk there. Blue: stand still there until the sound."
                : "Walls are done. Add floor and ceiling where you can, then tap Finish."
        }
    }

    private func view(_ frame: ARFrame, pose: simd_float4x4) -> WallCoverage.View {
        let k = frame.camera.intrinsics, size = frame.camera.imageResolution
        return .init(worldToCamera: pose.inverse, position: SIMD3(pose.columns.3.x, pose.columns.3.y, pose.columns.3.z),
                     focal: SIMD2(k[0][0], k[1][1]), center: SIMD2(k[2][0], k[2][1]),
                     size: SIMD2(Float(size.width), Float(size.height)))
    }

    /// Standing still for a second with unmeasured light in view starts a measurement.
    private func waitForProbe(_ frame: ARFrame, _ pose: simd_float4x4) {
        guard probe.available, !probeAfterPhoto, frame.timestamp - lastTime > 0.15 else { return }
        if let start = stillPose, stillSince != nil, simd_distance(start.columns.3, pose.columns.3) < 0.04, Self.angle(start, pose) < 3 {
            guard frame.timestamp - stillSince! > 1 else { return }
            let far = lightPoses.allSatisfy { simd_distance($0.columns.3, pose.columns.3) > 0.7 || Self.angle($0, pose) > 25 }
            // Any small tilt counts when it brings blue squares into view; the lower limit
            // keeps a shaking hand from repeating the same place.
            let moved = lightPoses.allSatisfy { simd_distance($0.columns.3, pose.columns.3) > 0.1 || Self.angle($0, pose) > 5 }
            if far || (moved && (known?.unlit(in: view(frame, pose: pose), lights: lights) ?? 0) >= 2) {
                stillSince = nil; photoWanted = true; probeAfterPhoto = true
            }
        } else {
            stillPose = pose; stillSince = frame.timestamp
        }
    }

    private func keep(_ luma: Data, _ colour: Data, _ name: String) {
        guard let folder else { return }
        disk.async {
            do {
                try luma.write(to: folder.appending(path: name + ".y.u16"))
                try colour.write(to: folder.appending(path: name + ".c.u16"))
            } catch {
                DispatchQueue.main.async { self.finish(problem: "Writing failed: \(error.localizedDescription)") }
            }
        }
    }

    private func guidance(_ frame: ARFrame) -> String? {
        switch frame.camera.trackingState {
        case .notAvailable: return "Waiting for tracking…"
        case .limited(.initializing): return "Hold the iPad towards the wall and move it a little…"
        case .limited(.excessiveMotion): return "Too fast to follow. Stop for a moment."
        case .limited(.insufficientFeatures): return "Position lost: too dark or too plain. Point at a bright part of the wall."
        case .limited(.relocalizing): return "Position lost. Point at a place that is already green."
        case .limited: return "Position unsure. Hold still for a moment."
        case .normal: break
        }
        if let motionPose, frame.timestamp - motionTime > 0.1 {
            let seconds = Float(frame.timestamp - motionTime)
            let turning = Self.angle(motionPose, frame.camera.transform) / seconds
            let walking = simd_distance(motionPose.columns.3, frame.camera.transform.columns.3) / seconds
            // Blur in pixels: how far the picture moves while the shutter is open.
            let focal = frame.camera.intrinsics[0][0], exposure = Float(frame.camera.exposureDuration)
            let near = max(0.5, distanceAhead(frame) ?? 1.5)
            blurred = (turning * .pi / 180 + walking / near) * focal * exposure > 10
            self.motionPose = frame.camera.transform; motionTime = frame.timestamp
        } else if motionPose == nil {
            motionPose = frame.camera.transform; motionTime = frame.timestamp
        }
        return nil
    }

    private func distanceAhead(_ frame: ARFrame) -> Float? {
        guard let map = frame.sceneDepth?.depthMap,
              CVPixelBufferLockBaseAddress(map, .readOnly) == kCVReturnSuccess else { return nil }
        defer { CVPixelBufferUnlockBaseAddress(map, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(map) else { return nil }
        let y = CVPixelBufferGetHeight(map) / 2, x = CVPixelBufferGetWidth(map) / 2
        let value = base.load(fromByteOffset: y * CVPixelBufferGetBytesPerRow(map) + x * 4, as: Float.self)
        return value.isFinite && value > 0 ? value : nil
    }

    private func measure(_ frame: ARFrame) {
        guard let startDirection, !measuring, frame.timestamp - lastCoverage > 0.15 else { return }
        measuring = true; lastCoverage = frame.timestamp
        guard let scene = frame.sceneDepth, let confidenceMap = scene.confidenceMap,
              let depth = try? Self.packed(scene.depthMap, bytesPerPixel: 4),
              let confidence = try? Self.packed(confidenceMap, bytesPerPixel: 1) else { measuring = false; return }
        let width = CVPixelBufferGetWidth(scene.depthMap), height = CVPixelBufferGetHeight(scene.depthMap)
        let scale = Float(frame.camera.imageResolution.width) / Float(width), k = frame.camera.intrinsics
        let camera = frame.camera.transform
        let forward = -camera.columns.2, views = self.views, lights = self.lights
        let redraw = frame.timestamp - lastRedraw > 0.8
        if redraw { lastRedraw = frame.timestamp }
        geometry.async {
            self.surface.add(depth: depth.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) },
                             confidence: [UInt8](confidence), width: width, height: height,
                             focal: SIMD2(k[0][0], k[1][1]) / scale, center: SIMD2(k[2][0], k[2][1]) / scale,
                             cameraToWorld: camera)
            let patches = redraw ? self.surface.patches() : []
            let result = redraw ? WallCoverage(patches: patches, views: views, lights: lights, startDirection: startDirection) : nil
            let turn = atan2(forward.x, -forward.z) - atan2(startDirection.x, -startDirection.z)
            let wall = ((Int((turn / (.pi / 2)).rounded()) % 4) + 4) % 4
            self.events.async { self.measuring = false; if let result { self.fraction = result.fraction; self.known = result } }
            DispatchQueue.main.async {
                guard self.state == .recording else { return }
                if let result { self.coverage = result; self.surfacePoints = patches.map(\.center) }
                self.heading = wall
                self.position = SIMD3(camera.columns.3.x, camera.columns.3.y, camera.columns.3.z)
            }
        }
    }

    private func publish(_ text: String, warning: Bool) {
        DispatchQueue.main.async {
            guard self.state == .recording, self.message != text || self.warning != warning else { return }
            self.message = text; self.warning = warning
        }
    }

    func session(_ session: ARSession, didFailWithError error: Error) {
        DispatchQueue.main.async {
            if self.state == .recording { self.finish(problem: error.localizedDescription) }
            else { self.warning = true; self.message = error.localizedDescription }
        }
    }

    func sessionWasInterrupted(_ session: ARSession) {
        DispatchQueue.main.async {
            if self.state == .recording {
                self.warning = true
                self.message = "Paused. Point at a place that is already green to continue."
            }
        }
    }

    /// Continue after a pause as soon as ARKit recognises the room again.
    func sessionShouldAttemptRelocalization(_ session: ARSession) -> Bool { true }

    // MARK: Saving

    private func finish(problem: String?) {
        guard state == .recording else { return }
        state = .saving; warning = false; message = "Saving…"
        let device = UIDevice.current.model, system = UIDevice.current.systemVersion
        session.getCurrentWorldMap { map, _ in
            self.events.async {
                guard let folder = self.folder else { return }
                self.probe.cancel(); self.link.show(.pattern)
                self.folder = nil
                let anchors = self.session.currentFrame?.anchors ?? map?.anchors ?? []
                self.session.pause()
                let photos = self.records, total = self.fraction, lights = self.probe.pictures
                let mesh = self.geometry.sync { self.surface.patches() }
                self.disk.async {
                    do {
                        try self.writeSurface(mesh, to: folder.appending(path: "surface.ply"))
                        try self.save(anchors: anchors, photos: photos, lights: lights, covered: total, problem: problem,
                                      device: device, system: system, to: folder)
                        DispatchQueue.main.async {
                            self.state = problem == nil ? .saved : .failed
                            self.warning = problem != nil
                            self.message = problem.map { "\($0) Please scan again." }
                                ?? "Saved. Wall coverage \(Int(total * 100)) %, \(photos.count) photos, light measured at \(Set(lights.map(\.spot)).count) places."
                        }
                    } catch {
                        DispatchQueue.main.async {
                            self.state = .failed; self.warning = true
                            self.message = "Saving failed: \(error.localizedDescription)"
                        }
                    }
                }
            }
        }
    }

    private func save(anchors: [ARAnchor], photos: [Photo], lights: [LightProbe.Picture], covered: Double, problem: String?,
                      device: String, system: String, to folder: URL) throws {
        let poses = Dictionary(anchors.map { ($0.identifier, $0.transform) }, uniquingKeysWith: { $1 })
        let corrected = photos.map { photo in
            var photo = photo
            photo.cameraToWorld = poses[photo.anchor].map(Self.rows)
            return photo
        }
        let measured = lights.map { light in
            var light = light
            light.cameraToWorld = poses[light.anchor].map(Self.rows)
            return light
        }
        let planes = anchors.compactMap { $0 as? ARPlaneAnchor }.map { plane in
            Plane(alignment: plane.alignment == .vertical ? "vertical" : "horizontal",
                  classification: String(describing: plane.classification),
                  toWorld: Self.rows(plane.transform), center: [plane.center.x, plane.center.y, plane.center.z],
                  width: plane.planeExtent.width, height: plane.planeExtent.height,
                  rotationOnYAxis: plane.planeExtent.rotationOnYAxis)
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        // Written last: its presence means the scan folder is finished.
        try encoder.encode(Summary(
            format: "immersive-room-scan-v2", created: ISO8601DateFormatter().string(from: Date()),
            device: device, system: system, complete: problem == nil, problem: problem,
            coverage: covered, photos: corrected, planes: planes, lights: measured))
            .write(to: folder.appending(path: "scan.json"), options: .atomic)
    }

    /// Measured surface, furniture included: points with normals in metres.
    private func writeSurface(_ patches: [WallCoverage.Patch], to url: URL) throws {
        var text = "ply\nformat ascii 1.0\nelement vertex \(patches.count)\n"
        for name in ["x", "y", "z", "nx", "ny", "nz"] { text += "property float \(name)\n" }
        text += "end_header\n"
        for p in patches { text += "\(p.center.x) \(p.center.y) \(p.center.z) \(p.normal.x) \(p.normal.y) \(p.normal.z)\n" }
        try Data(text.utf8).write(to: url, options: .atomic)
    }

    private func write(image: CVPixelBuffer, depth: CVPixelBuffer, confidence: CVPixelBuffer,
                       name: String, to folder: URL) throws {
        let picture = CIImage(cvPixelBuffer: image)
        let quality = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
        try images.writeJPEGRepresentation(of: picture, to: folder.appending(path: name + ".jpg"),
                                           colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!, options: [quality: 0.92])
        try Self.packed(depth, bytesPerPixel: 4).write(to: folder.appending(path: name + ".depth.f32"))
        try Self.packed(confidence, bytesPerPixel: 1).write(to: folder.appending(path: name + ".conf.u8"))
    }

    private static func packed(_ buffer: CVPixelBuffer, bytesPerPixel: Int) throws -> Data {
        guard CVPixelBufferLockBaseAddress(buffer, .readOnly) == kCVReturnSuccess else { throw CocoaError(.fileReadUnknown) }
        defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(buffer) else { throw CocoaError(.fileReadUnknown) }
        let row = CVPixelBufferGetWidth(buffer) * bytesPerPixel, stride = CVPixelBufferGetBytesPerRow(buffer)
        var data = Data(capacity: row * CVPixelBufferGetHeight(buffer))
        for y in 0..<CVPixelBufferGetHeight(buffer) {
            data.append(base.advanced(by: y * stride).assumingMemoryBound(to: UInt8.self), count: row)
        }
        return data
    }

    static func rows(_ m: simd_float4x4) -> [Float] {
        (0..<4).flatMap { r in (0..<4).map { c in m[c][r] } }
    }

    private static func angle(_ a: simd_float4x4, _ b: simd_float4x4) -> Float {
        abs((simd_quatf(a).inverse * simd_quatf(b)).angle).truncatingRemainder(dividingBy: 2 * .pi) * 180 / .pi
    }
}
