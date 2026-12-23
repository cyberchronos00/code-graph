import 'package:socket_io_client/socket_io_client.dart' as IO;

class Wrap {
  IO.Socket? socket;

  void listen(String event, void Function(dynamic) handler) {
    socket?.on(event, handler);
  }

  void start() {
    listen('chat:message', (_) {});
    listen(dynamicEvent(), (_) {});
  }

  String dynamicEvent() => 'x';
}
