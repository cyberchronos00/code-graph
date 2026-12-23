package chat;

import com.corundumstudio.socketio.SocketIOServer;
import com.corundumstudio.socketio.listener.DataListener;
import com.corundumstudio.socketio.annotation.OnEvent;

public class ChatServer {
    public void start(SocketIOServer server) {
        server.addEventListener("chat:send", String.class, new DataListener<String>() {
            @Override
            public void onData(Object client, String data, Object ack) {
                server.getBroadcastOperations().sendEvent("chat:message", data);
            }
        });
    }

    @OnEvent("chat:typing")
    public void onTyping(String data) {
    }
}
