// swiftc -O Sources/WallCoverage.swift tests/main.swift -o /tmp/coverage && /tmp/coverage
import Foundation
import simd

func room(yaw: Float, width: Float, depth: Float, include: (Int, Float, Float) -> Bool, box: Bool) -> [WallCoverage.Patch] {
    // Wall 0 is straight ahead at the start, then clockwise seen from above.
    var out: [WallCoverage.Patch] = []
    var generator = SystemRandomNumberGenerator()
    for wall in 0..<4 {
        let a = yaw + Float(wall) * .pi / 2
        let o = SIMD3<Float>(sin(a), 0, -cos(a)), r = SIMD3<Float>(cos(a), 0, sin(a))
        let far = (wall % 2 == 0 ? depth : width) / 2, half = (wall % 2 == 0 ? width : depth) / 2
        for x in stride(from: -half + 0.025, to: half, by: 0.05) {
            for y in stride(from: Float(-1.4), to: 1.6, by: 0.05) where include(wall, x, y) {
                let bulge = wall % 2 == 1 ? 0.08 * sin(x * 12) : 0    // curtain folds
                let noise = Float.random(in: -0.015...0.015, using: &generator)
                out.append(.init(center: o * (far + bulge + noise) + r * x + SIMD3(0, y, 0), normal: -o, area: 0.0025))
            }
        }
        if box && wall == 0 {     // a 2 m wide cupboard one metre before the wall
            for x in stride(from: Float(-1), to: 1, by: 0.05) {
                for y in stride(from: Float(-1.4), to: 0, by: 0.05) {
                    out.append(.init(center: o * (far - 1) + r * x + SIMD3(0, y, 0), normal: -o, area: 0.0025))
                }
            }
        }
    }
    // Floor with a table hiding part of it, ceiling with a recess 30 cm higher.
    let ahead = SIMD3<Float>(sin(yaw), 0, -cos(yaw)), side = SIMD3<Float>(cos(yaw), 0, sin(yaw))
    for x in stride(from: -width / 2 + 0.025, to: width / 2, by: 0.05) {
        for z in stride(from: -depth / 2 + 0.025, to: depth / 2, by: 0.05) where include(4, x, z) {
            let table = abs(x) < 1 && abs(z) < 1, recess = abs(x) < 1.5 && abs(z) < 1
            let p = side * x + ahead * z
            out.append(.init(center: p + SIMD3(0, table ? -0.7 : -1.45, 0), normal: SIMD3(0, 1, 0), area: 0.0025))
            out.append(.init(center: p + SIMD3(0, recess ? 1.9 : 1.6, 0), normal: SIMD3(0, -1, 0), area: 0.0025))
        }
    }
    return out
}
/// Photos from the middle of the room in every direction, three of each.
func views(_ yaw: Float, only: Range<Float> = -10..<10) -> [WallCoverage.View] {
    var out: [WallCoverage.View] = []
    for turn in stride(from: Float(0), to: 2 * .pi, by: 0.2) where only.contains(turn) {
        for tilt in [Float(-0.4), 0, 0.4] {
            let q = simd_quatf(angle: -(yaw + turn), axis: SIMD3(0, 1, 0)) * simd_quatf(angle: tilt, axis: SIMD3(1, 0, 0))
            var pose = simd_float4x4(q); pose.columns.3 = SIMD4(0, 0, 0, 1)
            for _ in 0..<3 {
                out.append(.init(worldToCamera: pose.inverse, position: .zero, focal: SIMD2(1000, 1000),
                                 center: SIMD2(960, 720), size: SIMD2(1920, 1440)))
            }
        }
    }
    return out
}
func check(_ ok: Bool, _ text: String) { print(ok ? "ok  " : "FAIL", text); if !ok { exit(1) } }

for degrees in stride(from: Float(-170), through: 180, by: 35) {
    let yaw = degrees * .pi / 180, look = yaw + 0.3
    let start = SIMD3<Float>(sin(look), 0, -cos(look))
    let full = WallCoverage(patches: room(yaw: yaw, width: 7, depth: 6, include: { _, _, _ in true }, box: true), views: views(yaw), startDirection: start)
    check(full.fraction > 0.97, "yaw \(degrees): complete room \(full.fraction)")
    check(abs(full.walls[0]!.columns - 28) <= 1 && abs(full.walls[1]!.columns - 24) <= 1, "wall sizes")
    let front = full.walls[0]!
    check(abs(front.width - 7) < 0.1 && abs(front.height - 3.05) < 0.1, "lengths in metres \(front.width) x \(front.height)")
    let ahead = SIMD3<Float>(sin(yaw), 0, -cos(yaw))
    check(abs(simd_dot(front.corner(0, 0), ahead) - 3) < 0.05, "grid lies on the wall")
    let floor = full.floor!, ceiling = full.ceiling!
    check(abs(floor.topLeft.y + 1.45) < 0.002 && abs(ceiling.topLeft.y - 1.6) < 0.002, "floor \(floor.topLeft.y), ceiling \(ceiling.topLeft.y)")
    check(floor.cells[floor.columns * 12 + 14] == .missing && floor.cells[floor.columns * 2 + 3] == .done, "table hides the floor")
    check(ceiling.cells.allSatisfy { $0 == .done }, "recessed ceiling is captured")
    check(simd_distance(simd_make_float2(floor.topLeft.x, floor.topLeft.z), simd_make_float2(front.topLeft.x, front.topLeft.z)) < 0.05
          && simd_dot(floor.corner(0, floor.rows) - floor.topLeft, ahead) < -5.9, "floor joins the walls")
    let next = full.walls[1]!
    check(simd_distance(front.corner(front.columns, 0), next.corner(0, 0)) < 0.05, "walls meet in the corner")

    // Measured everywhere, but photos only straight ahead.
    let few = WallCoverage(patches: room(yaw: yaw, width: 7, depth: 6, include: { _, _, _ in true }, box: false),
                           views: views(yaw, only: -0.1..<0.1), startDirection: start)
    check(few.walls[0]!.cells[few.walls[0]!.columns * 6 + 14] == .done, "photographed square is done")
    check(few.walls[2]!.cells.allSatisfy { $0 == .measured }, "wall behind is measured but not done")

    // The left half of the wall to the right was not scanned.
    let gap = WallCoverage(patches: room(yaw: yaw, width: 7, depth: 6, include: { w, x, _ in w != 1 || x > 0 }, box: false), views: views(yaw), startDirection: start)
    let wall = gap.walls[1]!
    let left = (0..<wall.columns / 2 - 1).allSatisfy { c in !(0..<wall.rows).contains { wall.cells[$0 * wall.columns + c] != .missing } }
    let right = (wall.columns / 2 + 1..<wall.columns - 1).allSatisfy { c in wall.cells[wall.columns * 5 + c] == .done }
    check(left && right, "gap is on the left side of the second wall")

    // Curtain gathered in the corners of the second wall: 30 cm bulge, slanted.
    var bunched = room(yaw: yaw, width: 7, depth: 6, include: { w, x, _ in w != 1 || abs(x) < 2.5 }, box: false)
    let o = SIMD3<Float>(cos(yaw), 0, sin(yaw)), along = SIMD3<Float>(-sin(yaw), 0, cos(yaw))
    for x in stride(from: Float(2.5), to: 3, by: 0.025) {
        for y in stride(from: Float(-1.4), to: 1.6, by: 0.05) {
            for end in [Float(-1), 1] {
                let lean: Float = sin(x * 40) > 0 ? 1 : -1
                bunched.append(.init(center: o * (3.5 - 0.3 * abs(sin(x * 12))) + along * x * end + SIMD3(0, y, 0),
                                     normal: simd_normalize(-o + along * 1.5 * lean), area: 0.0025))
            }
        }
    }
    let curtain = WallCoverage(patches: bunched, views: views(yaw), startDirection: start)
    let second = curtain.walls[1]!
    check(abs(second.width - 6) < 0.03 && abs(curtain.walls[0]!.width - 7) < 0.06
          && abs(simd_dot(second.right, curtain.walls[2]!.right)) < 1e-4, "gathered curtain keeps square corners")
    check(second.cells.filter { $0 == .missing }.count <= second.rows, "gathered curtain counts as captured")

    let one = WallCoverage(patches: room(yaw: yaw, width: 7, depth: 6, include: { w, _, y in w == 0 && y > 0 }, box: false), views: views(yaw), startDirection: start)
    check(one.walls[0] != nil && one.walls[2] == nil && one.fraction == 0, "single wall is never complete")
}
check(WallCoverage(patches: [], views: [], startDirection: SIMD3(0, 0, -1)).fraction == 0, "empty")

// Photographed squares wait for the light measurement; one good view of the light finishes them.
do {
    let start = SIMD3<Float>(0, 0, -1), patches = room(yaw: 0, width: 7, depth: 6, include: { _, _, _ in true }, box: false)
    let waiting = WallCoverage(patches: patches, views: views(0), lights: [], startDirection: start)
    check(waiting.fraction == 0 && waiting.walls[0]!.cells[waiting.walls[0]!.columns * 6 + 14] == .photographed, "photos alone are not enough")
    let front = WallCoverage(patches: patches, views: views(0), lights: views(0, only: -0.1..<0.1), startDirection: start)
    check(front.walls[0]!.cells[front.walls[0]!.columns * 6 + 14] == .done && front.walls[2]!.cells.allSatisfy { $0 == .photographed }, "light counts only where it was seen")
}

// A 15 degree tilt brings unmeasured squares into view; the same view again does not.
do {
    let start = SIMD3<Float>(0, 0, -1), patches = room(yaw: 0, width: 7, depth: 6, include: { _, _, _ in true }, box: false)
    func tilted(_ degrees: Float) -> WallCoverage.View {
        var pose = simd_float4x4(simd_quatf(angle: degrees * .pi / 180, axis: SIMD3(1, 0, 0)))
        pose.columns.3 = SIMD4(0, 0, -1, 1)
        // The iPad upright: 48 degrees wide, 61 degrees high.
        return .init(worldToCamera: pose.inverse, position: SIMD3(0, 0, -1), focal: SIMD2(1615, 1615),
                     center: SIMD2(720, 960), size: SIMD2(1440, 1920))
    }
    let low = tilted(-20), grid = WallCoverage(patches: patches, views: views(0), lights: [low], startDirection: start)
    check(grid.unlit(in: low, lights: []) > 20, "the first view needs a measurement")
    check(grid.unlit(in: low, lights: [low]) == 0 && grid.unlit(in: tilted(-19), lights: [low]) < 10, "the same view is not measured twice")
    check(grid.unlit(in: tilted(-5), lights: [low]) >= 2, "a 15 degree tilt is measured")
    // Tilted views are narrower at the middle height, so a few squares at the sides may remain.
    let rest = grid.unlit(in: tilted(-5), lights: [low, tilted(10)]), all = grid.unlit(in: tilted(-5), lights: [])
    check(rest * 10 <= all, "hardly anything is left between two measured views: \(rest) of \(all)")
}
