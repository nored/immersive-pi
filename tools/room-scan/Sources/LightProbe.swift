import ARKit
import AVFoundation

/// Photographs the light the projectors cannot switch off, from one standing place.
///
/// The room shows black, then even grey from the odd projectors, then from the even
/// ones. Camera frames of each picture are averaged, because one frame of the
/// tracking camera is too short for light this weak. ARKit keeps running, so every
/// average has a position in the same coordinates as the surface.
/// Owned by the scanner's `events` queue.
final class LightProbe {
    struct Picture: Codable {
        let name: String                          // <name>.y.u16 and <name>.c.u16: average code value x 128
        let spot: Int
        let show: String
        let iso: Float
        let exposure: Double
        let frames: Int
        let time: Double
        let tracking: String
        let intrinsics: [Float]
        let imageSize: [Int]                      // of the camera; the luma file is half of it, the colour file too
        let captureCameraToWorld: [Float]
        var cameraToWorld: [Float]?
        let anchor: UUID
        let travel: Float                         // metres the camera moved while averaging
    }

    private struct Step { let show: RoomLink.Show; let gain: Float; let frames: Int }
    /// The first places also measure at half sensitivity: this gives the camera's tone curve.
    private static let short = [Step(show: .black, gain: 1, frames: 16), Step(show: .odd, gain: 1, frames: 8), Step(show: .even, gain: 1, frames: 8)]
    private static let long = short.flatMap { [$0, Step(show: $0.show, gain: 0.5, frames: $0.frames)] }

    private let link: RoomLink
    private let save: (Data, Data, String) -> Void
    private let device = ARWorldTrackingConfiguration.configurableCaptureDeviceForPrimaryCamera
    private var steps: [Step] = []
    private var at = 0
    private var settledAt = 0.0
    private var sumY: [UInt32] = [], sumC: [UInt32] = []
    private var count = 0
    private var firstPose = simd_float4x4()
    private var spot = 0
    private(set) var active = false
    private(set) var pictures: [Picture] = []

    init(link: RoomLink, save: @escaping (Data, Data, String) -> Void) { self.link = link; self.save = save }

    var available: Bool { device != nil && link.connected }

    func reset() { cancel(); pictures = []; spot = 0 }

    func begin(at time: Double) {
        steps = spot < 3 ? Self.long : Self.short
        at = 0; active = true
        enter(time, pictureChanged: true)
    }

    func cancel() {
        guard active else { return }
        end()
    }

    /// Returns true when this place is finished.
    func add(_ frame: ARFrame, session: ARSession) -> Bool {
        guard active, frame.timestamp >= settledAt else { return false }
        if count == 0 { firstPose = frame.camera.transform }
        guard accumulate(frame.capturedImage) else { return false }
        count += 1
        guard count >= steps[at].frames else { return false }
        finish(frame, session: session)
        at += 1
        if at == steps.count { spot += 1; end(); return true }
        enter(frame.timestamp, pictureChanged: steps[at].show != steps[at - 1].show)
        return false
    }

    private func enter(_ time: Double, pictureChanged: Bool) {
        count = 0; sumY = []; sumC = []
        if pictureChanged { link.show(steps[at].show) }
        // Network, picture change on twelve Pis and the projectors' own delay; sensitivity alone is faster.
        settledAt = time + (pictureChanged ? 0.7 : 0.25)
        guard let device, (try? device.lockForConfiguration()) != nil else { return }
        defer { device.unlockForConfiguration() }
        let format = device.activeFormat
        let longest = CMTimeMinimum(format.maxExposureDuration, device.activeVideoMinFrameDuration)
        let iso = max(format.minISO, format.maxISO * steps[at].gain)
        if device.isExposureModeSupported(.custom) { device.setExposureModeCustom(duration: longest, iso: iso) }
        if device.isWhiteBalanceModeSupported(.locked) {
            var gains = device.deviceWhiteBalanceGains(for: .init(temperature: 5500, tint: 0))
            let limit = device.maxWhiteBalanceGain
            gains.redGain = min(max(gains.redGain, 1), limit); gains.greenGain = min(max(gains.greenGain, 1), limit)
            gains.blueGain = min(max(gains.blueGain, 1), limit)
            device.setWhiteBalanceModeLocked(with: gains)
        }
    }

    private func end() {
        active = false; sumY = []; sumC = []; count = 0
        link.show(.pattern)
        guard let device, (try? device.lockForConfiguration()) != nil else { return }
        defer { device.unlockForConfiguration() }
        if device.isExposureModeSupported(.continuousAutoExposure) { device.exposureMode = .continuousAutoExposure }
        if device.isWhiteBalanceModeSupported(.continuousAutoWhiteBalance) { device.whiteBalanceMode = .continuousAutoWhiteBalance }
    }

    private func finish(_ frame: ARFrame, session: ARSession) {
        let name = String(format: "light%03d-%d-%@", spot, at, steps[at].show.rawValue)
        func packed(_ sum: [UInt32], _ samples: Int) -> Data {
            let scale = 128 / Float(count * samples)
            return sum.map { UInt16(min(65535, Float($0) * scale + 0.5)).littleEndian }.withUnsafeBytes { Data($0) }
        }
        save(packed(sumY, 4), packed(sumC, 1), name)
        let pose = frame.camera.transform, k = frame.camera.intrinsics, size = frame.camera.imageResolution
        let anchor = ARAnchor(name: "light", transform: pose)
        session.add(anchor: anchor)
        let tracking: String
        switch frame.camera.trackingState {
        case .normal: tracking = "normal"
        case .limited(let reason): tracking = "limited \(reason)"
        case .notAvailable: tracking = "none"
        }
        pictures.append(Picture(
            name: name, spot: spot, show: steps[at].show.rawValue, iso: device?.iso ?? 0,
            exposure: frame.camera.exposureDuration, frames: count, time: frame.timestamp, tracking: tracking,
            intrinsics: (0..<3).flatMap { r in (0..<3).map { c in k[c][r] } }, imageSize: [Int(size.width), Int(size.height)],
            captureCameraToWorld: Scanner.rows(pose), cameraToWorld: nil, anchor: anchor.identifier,
            travel: simd_distance(firstPose.columns.3, pose.columns.3)))
    }

    /// Adds 2 x 2 luma pixels into one, and the colour plane as it is.
    private func accumulate(_ image: CVPixelBuffer) -> Bool {
        guard CVPixelBufferGetPlaneCount(image) == 2,
              CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess else { return false }
        defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
        guard let y = CVPixelBufferGetBaseAddressOfPlane(image, 0)?.assumingMemoryBound(to: UInt8.self),
              let c = CVPixelBufferGetBaseAddressOfPlane(image, 1)?.assumingMemoryBound(to: UInt8.self) else { return false }
        let w = CVPixelBufferGetWidthOfPlane(image, 1), h = CVPixelBufferGetHeightOfPlane(image, 1)
        let rowY = CVPixelBufferGetBytesPerRowOfPlane(image, 0), rowC = CVPixelBufferGetBytesPerRowOfPlane(image, 1)
        if sumY.count != w * h { sumY = .init(repeating: 0, count: w * h); sumC = .init(repeating: 0, count: 2 * w * h) }
        sumY.withUnsafeMutableBufferPointer { out in
            for r in 0..<h {
                let a = y + 2 * r * rowY, b = a + rowY, o = out.baseAddress! + r * w
                for x in 0..<w { o[x] &+= UInt32(a[2 * x]) + UInt32(a[2 * x + 1]) + UInt32(b[2 * x]) + UInt32(b[2 * x + 1]) }
            }
        }
        sumC.withUnsafeMutableBufferPointer { out in
            for r in 0..<h {
                let a = c + r * rowC, o = out.baseAddress! + 2 * r * w
                for x in 0..<2 * w { o[x] &+= UInt32(a[x]) }
            }
        }
        return true
    }
}
