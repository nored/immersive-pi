import Foundation
import simd

/// Finds the four walls in the scanned surface and says which parts are captured.
/// The room is an ideal box: flat walls, corners where two walls intersect.
/// Curtain folds count as captured wall but never bend it.
/// No UI and no ARKit here, so it can be tested on the Mac.
struct WallCoverage: Equatable {
    enum Cell: Equatable { case missing, measured, photographed, done }

    /// One flat wall, the floor or the ceiling in world coordinates, metres.
    struct Wall: Equatable {
        let columns: Int
        let rows: Int
        let cells: [Cell]         // row 0 is the top, column 0 the left end seen from inside
        let topLeft: SIMD3<Float>
        let right: SIMD3<Float>
        var down = SIMD3<Float>(0, -1, 0)
        let inward: SIMD3<Float>
        let width: Float
        let height: Float

        func corner(_ column: Int, _ row: Int) -> SIMD3<Float> {
            topLeft + right * (width * Float(column) / Float(columns))
                + down * (height * Float(row) / Float(rows))
        }
    }

    /// A saved sharp photo: which wall squares does it show well enough?
    struct View {
        let worldToCamera: simd_float4x4   // ARKit axes: x right, y up, looking along -z
        let position: SIMD3<Float>
        let focal: SIMD2<Float>
        let center: SIMD2<Float>
        let size: SIMD2<Float>

        func shows(_ p: SIMD3<Float>, wallNormal: SIMD3<Float>) -> Bool {
            let ray = position - p, distance = simd_length(ray)
            guard distance > 0.15, distance < 5, simd_dot(ray, wallNormal) > 0.35 * distance else { return false }
            let c = worldToCamera * SIMD4(p, 1)
            guard c.z < -0.1 else { return false }
            let u = center.x - focal.x * c.x / c.z, v = center.y + focal.y * c.y / c.z
            return u > 0 && v > 0 && u < size.x && v < size.y
        }
    }

    static let cell: Float = 0.25
    static let photosNeeded = 2
    let walls: [Wall?]            // starting wall first, then to the right; nil until seen
    private(set) var floor: Wall?
    private(set) var ceiling: Wall?   // drawn at its main height; recesses count as captured

    var fraction: Double {
        let known = walls.compactMap { $0 }
        guard known.count == 4 else { return 0 }
        let cells = known.reduce(0) { $0 + $1.cells.count }
        return cells == 0 ? 0 : Double(known.reduce(0) { $0 + $1.cells.filter { $0 == .done }.count }) / Double(cells)
    }

    /// Scanned wall squares in this view whose leftover light no measurement has seen yet.
    func unlit(in view: View, lights: [View]) -> Int {
        walls.compactMap { $0 }.reduce(0) { total, wall in
            total + wall.cells.indices.filter { index in
                guard wall.cells[index] != .missing else { return false }
                let c = index % wall.columns, r = index / wall.columns
                let middle = (wall.corner(c, r) + wall.corner(c + 1, r + 1)) / 2
                return view.shows(middle, wallNormal: wall.inward)
                    && !lights.contains { $0.shows(middle, wallNormal: wall.inward) }
            }.count
        }
    }

    struct Patch {                // one surface triangle
        let center: SIMD3<Float>
        let normal: SIMD3<Float>  // unit length, pointing into the room
        let area: Float
    }

    /// `lights` are the views from which the projectors' leftover light was measured; nil when that is not wanted.
    init(patches: [Patch], views: [View], lights: [View]? = nil, startDirection: SIMD3<Float>) {
        let upright = patches.filter { abs($0.normal.y) < 0.25 }
        guard let yaw = Self.dominantYaw(upright) else { walls = [nil, nil, nil, nil]; return }

        // The room axis closest to where the person looked at the start.
        let start = atan2(startDirection.x, -startDirection.z)
        let quarter = Float.pi / 2
        let front = yaw + ((start - yaw) / quarter).rounded() * quarter
        let outward = (0..<4).map { i -> SIMD3<Float> in
            let a = front + Float(i) * quarter
            return SIMD3(sin(a), 0, -cos(a))
        }
        let facing = outward.map { direction in upright.filter { simd_dot($0.normal, -direction) > 0.8 } }
        let distance = (0..<4).map { Self.outermost(facing[$0], along: outward[$0]) }
        let onWall = (0..<4).map { i -> [Patch] in
            guard let d = distance[i] else { return [] }
            return facing[i].filter { abs(simd_dot($0.center, outward[i]) - d) < 0.3 }
        }
        let heights = onWall.joined().map(\.center.y).sorted()
        guard heights.count > 20 else { walls = [nil, nil, nil, nil]; return }
        let ground = Self.level(patches.filter { $0.normal.y > 0.9 }, lowest: true)
        var bottom = heights[heights.count / 100]
        if let ground, abs(ground - bottom) < 0.6 { bottom = ground }
        let top = heights[heights.count - 1 - heights.count / 100]
        // Cells stretch slightly so that no sliver remains at the edges.
        let rows = max(1, Int(((top - bottom) / Self.cell).rounded()))
        let cellHeight = (top - bottom) / Float(rows)

        walls = (0..<4).map { i -> Wall? in
            guard distance[i] != nil else { return nil }
            let right = outward[(i + 1) % 4]
            let along = onWall[i].map { simd_dot($0.center, right) }
            guard let low = along.min(), let high = along.max() else { return nil }
            // Neighbouring walls give the true ends; until then use what was seen.
            let left = distance[(i + 3) % 4].map { -$0 } ?? low
            let end = distance[(i + 1) % 4] ?? high
            guard end - left > 0.5, end - left < 40 else { return nil }
            let columns = max(1, Int(((end - left) / Self.cell).rounded()))
            let cellWidth = (end - left) / Float(columns)
            var area = [Float](repeating: 0, count: rows * columns)
            // Gathered curtains in a corner bulge and face sideways; the
            // neighbouring wall itself (at a right angle) must not count.
            for patch in upright where simd_dot(patch.normal, -outward[i]) > 0.3
                && abs(simd_dot(patch.center, outward[i]) - distance[i]!) < 0.45 {
                let x = simd_dot(patch.center, right)
                let c = Int(((x - left) / cellWidth).rounded(.down)), r = Int(((top - patch.center.y) / cellHeight).rounded(.down))
                if c >= 0, c < columns, r >= 0, r < rows { area[r * columns + c] += patch.area }
            }
            let topLeft = outward[i] * distance[i]! + right * left + SIMD3(0, top, 0)
            let wall = Wall(columns: columns, rows: rows, cells: [], topLeft: topLeft, right: right,
                            inward: -outward[i], width: end - left, height: top - bottom)
            let cells = area.enumerated().map { index, a -> Cell in
                guard a > 0.35 * cellWidth * cellHeight else { return .missing }
                let middle = (wall.corner(index % columns, index / columns)
                              + wall.corner(index % columns + 1, index / columns + 1)) / 2
                var photos = 0
                for view in views where view.shows(middle, wallNormal: wall.inward) {
                    photos += 1
                    if photos == Self.photosNeeded { break }
                }
                guard photos == Self.photosNeeded else { return .measured }
                if let lights, !lights.contains(where: { $0.shows(middle, wallNormal: wall.inward) }) { return .photographed }
                return .done
            }
            return Wall(columns: columns, rows: rows, cells: cells, topLeft: topLeft, right: right,
                        inward: -outward[i], width: end - left, height: top - bottom)
        }
        addFloorAndCeiling(patches, outward: outward, distance: distance, ground: ground)
    }

    private mutating func addFloorAndCeiling(_ patches: [Patch], outward: [SIMD3<Float>], distance: [Float?], ground: Float?) {
        let d = distance.compactMap { $0 }
        guard d.count == 4 else { return }
        let width = d[1] + d[3], depth = d[0] + d[2]
        guard width > 0.5, depth > 0.5, width < 40, depth < 40 else { return }
        let columns = max(1, Int((width / Self.cell).rounded())), rows = max(1, Int((depth / Self.cell).rounded()))
        func sheet(_ found: [Patch], at y: Float, inward: Float) -> Wall {
            // Seen from above, with the starting wall at the top.
            var area = [Float](repeating: 0, count: rows * columns)
            for patch in found {
                let c = Int(((simd_dot(patch.center, outward[1]) + d[3]) / width * Float(columns)).rounded(.down))
                let r = Int(((d[0] - simd_dot(patch.center, outward[0])) / depth * Float(rows)).rounded(.down))
                if c >= 0, c < columns, r >= 0, r < rows { area[r * columns + c] += patch.area }
            }
            let need = 0.35 * width / Float(columns) * depth / Float(rows)
            return Wall(columns: columns, rows: rows, cells: area.map { $0 > need ? .done : .missing },
                        topLeft: outward[0] * d[0] - outward[1] * d[3] + SIMD3(0, y, 0), right: outward[1],
                        down: -outward[0], inward: SIMD3(0, inward, 0), width: width, height: depth)
        }
        if let ground {
            floor = sheet(patches.filter { $0.normal.y > 0.9 && abs($0.center.y - ground) < 0.1 }, at: ground, inward: 1)
        }
        let above = patches.filter { $0.normal.y < -0.9 && $0.center.y > (ground ?? -.infinity) + 1.8 }
        if let height = Self.level(above, lowest: false) { ceiling = sheet(above, at: height, inward: -1) }
    }

    /// Height of the floor (lowest large level) or of the largest ceiling level.
    private static func level(_ patches: [Patch], lowest: Bool) -> Float? {
        var bins: [Int: Float] = [:]
        for patch in patches { bins[Int((patch.center.y * 20).rounded(.down)), default: 0] += patch.area }
        let joined = bins.keys.map { k in (k, (-1...1).reduce(Float(0)) { $0 + (bins[k + $1] ?? 0) }) }
        guard let strongest = joined.map(\.1).max(), strongest > 0.5 else { return nil }
        let large = joined.filter { $0.1 > (lowest ? max(0.5, 0.15 * strongest) : 0.999 * strongest) }
        guard let k = large.map(\.0).min() else { return nil }
        var sum: Float = 0, weight: Float = 0
        // Average the measured heights themselves, not the coarse bins.
        let range = Float(k - 1) / 20..<Float(k + (lowest ? 3 : 2)) / 20
        for patch in patches where range.contains(patch.center.y) { sum += patch.center.y * patch.area; weight += patch.area }
        return weight > 0 ? sum / weight : nil
    }

    private static func dominantYaw(_ patches: [Patch]) -> Float? {
        var bins = [Float](repeating: 0, count: 90)
        let degrees = patches.map { patch -> Float in
            let d = atan2(patch.normal.x, -patch.normal.z) * 180 / .pi
            return (d + 360).truncatingRemainder(dividingBy: 90)
        }
        for (d, patch) in zip(degrees, patches) { bins[min(89, Int(d))] += patch.area }
        let smooth = (0..<90).map { i in (-2...2).reduce(Float(0)) { $0 + bins[(i + $1 + 90) % 90] } }
        guard let peak = smooth.indices.max(by: { smooth[$0] < smooth[$1] }), smooth[peak] > 1 else { return nil }
        var sum: Float = 0, weight: Float = 0
        for (d, patch) in zip(degrees, patches) {
            let off = (d - Float(peak) - 0.5 + 135).truncatingRemainder(dividingBy: 90) - 45
            if abs(off) < 6 { sum += off * patch.area; weight += patch.area }
        }
        return (Float(peak) + 0.5 + (weight > 0 ? sum / weight : 0)) * .pi / 180
    }

    /// Furniture stands in front of the wall, so the farthest large surface wins.
    private static func outermost(_ patches: [Patch], along direction: SIMD3<Float>) -> Float? {
        var bins: [Int: Float] = [:]
        for patch in patches { bins[Int((simd_dot(patch.center, direction) * 10).rounded(.down)), default: 0] += patch.area }
        let joined = bins.keys.map { k in (k, (-1...1).reduce(Float(0)) { $0 + (bins[k + $1] ?? 0) }) }
        guard let strongest = joined.map(\.1).max(), strongest > 1 else { return nil }
        guard let far = joined.filter({ $0.1 > max(1, 0.2 * strongest) }).map(\.0).max() else { return nil }
        var sum: Float = 0, weight: Float = 0
        for patch in patches {
            let d = simd_dot(patch.center, direction)
            if d >= Float(far - 2) / 10, d < Float(far + 1) / 10 { sum += d * patch.area; weight += patch.area }
        }
        return weight > 0 ? sum / weight : nil
    }
}
