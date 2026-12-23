import '../pigeons/events.dart';

Future<int> readTicks() {
  return TickApi().ticks();
}
