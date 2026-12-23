import SocketIO

class Wrap {
    let socket: SocketIOClient

    init(socket: SocketIOClient) {
        self.socket = socket
    }

    func listen(_ event: String, handler: @escaping ([Any]) -> Void) {
        socket.on(event, callback: handler)
    }

    func start() {
        listen("chat:message") { _ in }
        listen(dynamicEvent()) { _ in }
    }

    func dynamicEvent() -> String { "x" }
}
