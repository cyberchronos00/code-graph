import Foundation
import Vapor

func routes(_ app: Application) throws {
    app.webSocket("echo") { req, ws in
        ws.send("hi")
    }
}

final class LiveClient {
    func connect() {
        let url = URL(string: "wss://127.0.0.1/echo")!
        let task = URLSession.shared.webSocketTask(with: url)
        task.resume()
    }
}
