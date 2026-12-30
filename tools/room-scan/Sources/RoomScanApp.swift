import ARKit
import SceneKit
import SwiftUI

@main
struct RoomScanApp: App {
    var body: some Scene { WindowGroup { ScanView() } }
}

struct ScanView: View {
    @StateObject private var scanner = Scanner()
    @State private var showModel = false

    var body: some View {
        ZStack {
            RoomCamera(scanner: scanner, coverage: scanner.coverage, points: scanner.surfacePoints).ignoresSafeArea()
            if showModel || scanner.state == .saved {
                RoomModel(coverage: scanner.coverage, points: scanner.surfacePoints, position: scanner.position).ignoresSafeArea()
            }
            if scanner.warning {
                Rectangle().strokeBorder(scanner.state == .failed ? .red : .orange, lineWidth: 28)
                    .ignoresSafeArea().allowsHitTesting(false)
            }
            VStack(spacing: 16) {
                Text(scanner.message)
                    .font(.title.weight(.bold))
                    .multilineTextAlignment(.center)
                    .foregroundStyle(scanner.warning ? .white : .primary)
                    .padding()
                    .background(scanner.state == .failed ? AnyShapeStyle(.red)
                                : scanner.warning ? AnyShapeStyle(.orange)
                                : scanner.state == .saved ? AnyShapeStyle(.green) : AnyShapeStyle(.regularMaterial),
                                in: RoundedRectangle(cornerRadius: 16))
                Spacer()
                if [.recording, .saving, .saved, .failed].contains(scanner.state) {
                    CoverageMap(coverage: scanner.coverage, heading: scanner.state == .recording ? scanner.heading : nil,
                                photos: scanner.photos)
                }
                HStack(spacing: 16) {
                    Button { showModel.toggle() } label: {
                        Image(systemName: showModel ? "camera.fill" : "cube.transparent")
                            .font(.title).frame(width: 72, height: 72)
                    }
                    .buttonStyle(.bordered).background(.regularMaterial, in: Capsule())
                    .accessibilityLabel(showModel ? "Camera" : "Room model")
                    Button(action: scanner.toggle) {
                        Text(scanner.buttonTitle)
                            .font(.title.weight(.bold))
                            .frame(maxWidth: 420, minHeight: 72)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(scanner.state == .recording ? .red : .blue)
                    .disabled(!scanner.buttonEnabled)
                }
            }
            .padding(24)
        }
        .onAppear { scanner.preview() }
    }
}

/// The four walls side by side.
struct CoverageMap: View {
    let coverage: WallCoverage?
    let heading: Int?
    let photos: Int
    private let titles = ["Wall A", "Wall B", "Wall C", "Wall D", "Floor", "Ceiling"]

    var body: some View {
        VStack(spacing: 10) {
            HStack(spacing: 18) {
                Text("Walls \(Int((coverage?.fraction ?? 0) * 100)) %, \(photos) photos").monospacedDigit()
                Label("missing", systemImage: "square.fill").foregroundStyle(.red)
                Label("needs photos", systemImage: "square.fill").foregroundStyle(.yellow)
                Label("stand still here", systemImage: "square.fill").foregroundStyle(.blue)
                Label("finished", systemImage: "square.fill").foregroundStyle(.green)
            }
            .font(.headline)
            HStack(alignment: .top, spacing: 10) {
                ForEach(0..<6, id: \.self) { i in
                    VStack(spacing: 4) {
                        Text(titles[i] + (i < 4 ? sheet(i).map { String(format: "  %.2f m", $0.width) } ?? "" : i == 5 ? roomHeight : "")).font(.subheadline.weight(heading == i ? .bold : .regular))
                        wall(i)
                            .frame(height: 96)
                            .overlay(Rectangle().stroke(heading == i ? Color.yellow : .gray, lineWidth: heading == i ? 5 : 1))
                    }
                }
            }
        }
        .padding(12)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16))
    }

    private func sheet(_ i: Int) -> WallCoverage.Wall? {
        i < 4 ? coverage?.walls[i] : i == 4 ? coverage?.floor : coverage?.ceiling
    }

    private var roomHeight: String {
        guard let floor = coverage?.floor, let ceiling = coverage?.ceiling else { return "" }
        return String(format: "  %.2f m high", ceiling.topLeft.y - floor.topLeft.y)
    }

    @ViewBuilder private func wall(_ i: Int) -> some View {
        if let wall = sheet(i) {
            Canvas { context, size in
                let w = size.width / CGFloat(wall.columns), h = size.height / CGFloat(wall.rows)
                for r in 0..<wall.rows {
                    for c in 0..<wall.columns {
                        let cell = CGRect(x: CGFloat(c) * w, y: CGFloat(r) * h, width: w, height: h).insetBy(dx: 0.5, dy: 0.5)
                        context.fill(Path(cell), with: .color(Color(RoomGrid.color(wall.cells[r * wall.columns + c]))))
                    }
                }
            }
        } else {
            ZStack { Color.red.opacity(0.35); Text("not seen yet").font(.caption) }
        }
    }
}

/// The measured walls as 25 cm squares in world coordinates.
enum RoomGrid {
    static func color(_ cell: WallCoverage.Cell) -> UIColor {
        switch cell {
        case .missing: return .systemRed
        case .measured: return .systemYellow
        case .photographed: return .systemBlue
        case .done: return .systemGreen
        }
    }

    static func node(_ coverage: WallCoverage, opacity: CGFloat) -> SCNNode {
        let root = SCNNode()
        for wall in (coverage.walls + [coverage.floor, coverage.ceiling]).compactMap({ $0 }) {
            for kind in [WallCoverage.Cell.missing, .measured, .photographed, .done] {
                var fill: [SCNVector3] = [], lines: [SCNVector3] = []
                for index in wall.cells.indices where wall.cells[index] == kind {
                    let c = index % wall.columns, r = index / wall.columns
                    let corners = [wall.corner(c, r), wall.corner(c + 1, r), wall.corner(c + 1, r + 1), wall.corner(c, r + 1)]
                    let middle = (corners[0] + corners[2]) / 2
                    let q = corners.map { SCNVector3($0 + (middle - $0) * 0.06 + wall.inward * 0.02) }
                    fill += [q[0], q[1], q[2], q[0], q[2], q[3]]
                    lines += [q[0], q[1], q[1], q[2], q[2], q[3], q[3], q[0]]
                }
                guard !fill.isEmpty else { continue }
                root.addChildNode(shape(fill, .triangles, 3, color(kind).withAlphaComponent(opacity)))
                root.addChildNode(shape(lines, .line, 2, color(kind)))
            }
        }
        return root
    }

    /// Everything LiDAR has measured so far, furniture included.
    static func surface(_ points: [SIMD3<Float>], size: CGFloat, color: UIColor) -> SCNNode {
        guard !points.isEmpty else { return SCNNode() }
        let element = SCNGeometryElement(indices: Array(0..<Int32(points.count)), primitiveType: .point)
        element.pointSize = size
        element.minimumPointScreenSpaceRadius = size / 3
        element.maximumPointScreenSpaceRadius = size
        let geometry = SCNGeometry(sources: [SCNGeometrySource(vertices: points.map { SCNVector3($0) })], elements: [element])
        let material = SCNMaterial()
        material.lightingModel = .constant
        material.diffuse.contents = color
        geometry.materials = [material]
        return SCNNode(geometry: geometry)
    }

    private static func shape(_ points: [SCNVector3], _ type: SCNGeometryPrimitiveType, _ corners: Int, _ color: UIColor) -> SCNNode {
        let geometry = SCNGeometry(sources: [SCNGeometrySource(vertices: points)],
                                   elements: [SCNGeometryElement(indices: Array(0..<Int32(points.count)), primitiveType: type)])
        let material = SCNMaterial()
        material.lightingModel = .constant
        material.diffuse.contents = color
        material.isDoubleSided = true
        material.writesToDepthBuffer = false
        geometry.materials = [material]
        return SCNNode(geometry: geometry)
    }
}

/// Rotatable model of the measured room with the person's position.
struct RoomModel: UIViewRepresentable {
    let coverage: WallCoverage?
    let points: [SIMD3<Float>]
    let position: SIMD3<Float>?

    func makeCoordinator() -> Content { Content() }
    final class Content {
        var grid: SCNNode?
        var shown: WallCoverage?
        let person = SCNNode(geometry: SCNSphere(radius: 0.15))
        let eye = SCNNode()
        var placed = false
    }

    func makeUIView(context: Context) -> SCNView {
        let view = SCNView()
        view.scene = SCNScene()
        view.backgroundColor = .black
        view.allowsCameraControl = true
        context.coordinator.person.geometry?.firstMaterial?.diffuse.contents = UIColor.systemBlue
        context.coordinator.person.geometry?.firstMaterial?.lightingModel = .constant
        context.coordinator.eye.camera = SCNCamera()
        context.coordinator.eye.camera?.zFar = 200
        view.scene?.rootNode.addChildNode(context.coordinator.person)
        view.scene?.rootNode.addChildNode(context.coordinator.eye)
        view.pointOfView = context.coordinator.eye
        return view
    }

    func updateUIView(_ view: SCNView, context: Context) {
        let content = context.coordinator
        if let position { content.person.simdPosition = position }
        content.person.isHidden = position == nil
        guard let coverage, coverage != content.shown else { return }
        content.shown = coverage
        content.grid?.removeFromParentNode()
        let grid = RoomGrid.node(coverage, opacity: 0.35)
        grid.addChildNode(RoomGrid.surface(points, size: 5, color: .white))
        view.scene?.rootNode.addChildNode(grid)
        content.grid = grid
        let walls = coverage.walls.compactMap { $0 }
        if !content.placed, walls.count == 4 {
            let middle = walls.map { $0.topLeft }.reduce(.zero, +) / 4
            content.eye.simdPosition = middle + SIMD3(0, 9, 0) - walls[0].inward * -9
            content.eye.simdLook(at: middle - SIMD3(0, 1.5, 0))
            view.defaultCameraController.target = SCNVector3(middle)
            content.placed = true
        } else if !content.placed, let wall = walls.first {
            let middle = wall.corner(wall.columns / 2, wall.rows / 2)
            content.eye.simdPosition = middle + wall.inward * 8 + SIMD3(0, 3, 0)
            content.eye.simdLook(at: middle)
        }
    }
}

/// Camera image with the measured wall grid at its real position.
struct RoomCamera: UIViewRepresentable {
    let scanner: Scanner
    let coverage: WallCoverage?
    let points: [SIMD3<Float>]

    func makeCoordinator() -> Overlay { Overlay() }
    final class Overlay {
        var grid: SCNNode?
        var shown: WallCoverage?
    }

    func makeUIView(context: Context) -> ARSCNView {
        let view = ARSCNView()
        view.session = scanner.session
        view.automaticallyUpdatesLighting = false
        return view
    }

    func updateUIView(_ view: ARSCNView, context: Context) {
        guard coverage != context.coordinator.shown else { return }
        context.coordinator.shown = coverage
        context.coordinator.grid?.removeFromParentNode()
        context.coordinator.grid = nil
        guard let coverage else { return }
        let grid = RoomGrid.node(coverage, opacity: 0.25)
        grid.addChildNode(RoomGrid.surface(points, size: 4, color: .cyan))
        view.scene.rootNode.addChildNode(grid)
        context.coordinator.grid = grid
    }
}
