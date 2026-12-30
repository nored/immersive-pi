import simd

/// The room surface built from raw LiDAR distances, one patch per 5 cm cube.
final class Surface {
    private struct Cube { var point = SIMD3<Float>(repeating: 0), normal = SIMD3<Float>(repeating: 0), hits: Float = 0 }
    private var cubes: [SIMD3<Int32>: Cube] = [:]
    static let size: Float = 0.05

    func reset() { cubes = [:] }

    /// Depth in metres along the viewing axis; intrinsics in depth-map pixels.
    func add(depth: [Float], confidence: [UInt8], width: Int, height: Int,
             focal: SIMD2<Float>, center: SIMD2<Float>, cameraToWorld: simd_float4x4) {
        let step = 3, reach = 3
        func point(_ x: Int, _ y: Int) -> SIMD3<Float>? {
            let i = y * width + x, z = depth[i]
            guard confidence[i] >= 1, z.isFinite, z > 0.15, z < 5 else { return nil }
            return SIMD3((Float(x) + 0.5 - center.x) / focal.x * z, -(Float(y) + 0.5 - center.y) / focal.y * z, -z)
        }
        for y in Swift.stride(from: reach, to: height - reach, by: step) {
            for x in Swift.stride(from: reach, to: width - reach, by: step) {
                guard let p = point(x, y), let l = point(x - reach, y), let r = point(x + reach, y),
                      let u = point(x, y - reach), let d = point(x, y + reach) else { continue }
                // Skip edges between a near and a far object.
                let limit = 0.12 * -p.z
                guard abs(l.z - r.z) < limit, abs(u.z - d.z) < limit else { continue }
                var n = simd_cross(r - l, u - d)
                guard simd_length_squared(n) > 0 else { continue }
                n = simd_normalize(n)
                if simd_dot(n, p) > 0 { n = -n }          // towards the camera
                let w4 = cameraToWorld * SIMD4(p, 1), m4 = cameraToWorld * SIMD4(n, 0)
                let w = SIMD3(w4.x, w4.y, w4.z)
                let key = SIMD3<Int32>((w / Self.size).rounded(.down))
                cubes[key, default: Cube()].point += w
                cubes[key]!.normal += SIMD3(m4.x, m4.y, m4.z)
                cubes[key]!.hits += 1
            }
        }
    }

    /// Cubes hit only once are usually measurement noise.
    func patches() -> [WallCoverage.Patch] {
        cubes.values.compactMap { cube in
            guard cube.hits >= 3, simd_length(cube.normal) > 0.5 * cube.hits else { return nil }
            return .init(center: cube.point / cube.hits, normal: simd_normalize(cube.normal), area: Self.size * Self.size)
        }
    }
}
