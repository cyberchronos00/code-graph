package chat

import io.socket.client.IO
import io.socket.client.Socket

class Wrap {
    private val socket: Socket = IO.socket("http://127.0.0.1:3000")

    fun listen(event: String, handler: (Array<Any>) -> Unit) {
        socket.on(event, handler)
    }

    fun start() {
        listen("chat:message") { _ -> }
        listen(dynamicEvent()) { _ -> }
    }

    fun dynamicEvent(): String = "x"
}
