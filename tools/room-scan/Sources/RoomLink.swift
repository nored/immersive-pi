import Foundation

/// Switches the pictures on the walls through the control Pi. Reconnects by itself;
/// a picture asked for during an interruption is sent as soon as the connection is back.
final class RoomLink {
    enum Show: String { case pattern, black, odd, even }

    private let address = URL(string: "ws://" + (UserDefaults.standard.string(forKey: "room") ?? Bundle.main.object(forInfoDictionaryKey: "RoomControl") as? String ?? "room-control.local:8080") + "/ws")!
    private let queue: DispatchQueue
    private var socket: URLSessionWebSocketTask?
    private var wanted: Show?
    private var open = false
    private(set) var connected = false            // read and changed on `queue`

    /// All calls must come from this queue.
    init(queue: DispatchQueue) { self.queue = queue }

    func start() {
        guard !open else { return }
        open = true
        connect()
    }

    func stop() {
        open = false; connected = false
        socket?.cancel(with: .normalClosure, reason: nil)
        socket = nil
    }

    func show(_ show: Show) {
        wanted = show
        guard connected, let socket else { return }
        send(show, on: socket)
    }

    private func connect() {
        guard open else { return }
        let socket = URLSession.shared.webSocketTask(with: address)
        socket.maximumMessageSize = 32 << 20
        self.socket = socket
        socket.resume()
        socket.send(.string(#"{"role":"web","hello":"web"}"#)) { _ in }
        listen(socket)
    }

    private func listen(_ socket: URLSessionWebSocketTask) {
        socket.receive { result in
            self.queue.async {
                guard socket === self.socket else { return }
                switch result {
                case .success:
                    if !self.connected {
                        self.connected = true
                        if let wanted = self.wanted { self.send(wanted, on: socket) }
                    }
                    self.listen(socket)
                case .failure:
                    self.connected = false
                    self.socket = nil
                    self.queue.asyncAfter(deadline: .now() + 1) { self.connect() }
                }
            }
        }
    }

    private func send(_ show: Show, on socket: URLSessionWebSocketTask) {
        socket.send(.string(#"{"cmd":"scan_light","show":"\#(show.rawValue)"}"#)) { _ in }
    }
}
