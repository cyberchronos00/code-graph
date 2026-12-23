import 'dart:io';
import 'package:shelf_web_socket/shelf_web_socket.dart';

class ChatRouter {
  void get(String path, Object handler) {}
}

final router = ChatRouter();

void onChat(webSocket) {}

void setup() {
  router.get('/chat', webSocketHandler(onChat));
}

Future<void> serve() async {
  final server = await HttpServer.bind('127.0.0.1', 8080);
  await for (final req in server) {
    if (req.uri.path == '/live') {
      await WebSocketTransformer.upgrade(req);
    }
  }
}
