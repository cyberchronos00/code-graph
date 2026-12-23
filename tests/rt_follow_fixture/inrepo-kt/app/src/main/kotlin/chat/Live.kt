package chat

import io.ktor.client.HttpClient
import io.ktor.client.plugins.websocket.webSocket
import io.ktor.server.application.Application
import io.ktor.server.routing.routing
import io.ktor.server.websocket.webSocket

fun Application.liveModule() {
    routing {
        webSocket("/chat") {
            send("hello")
        }
    }
}

class LiveClient(private val client: HttpClient) {
    suspend fun chat() {
        client.webSocket("ws://127.0.0.1:8080/chat") {
            send("hi")
        }
    }
}
