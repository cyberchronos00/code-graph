import 'package:pigeon/pigeon.dart';

@EventChannelApi()
abstract class TickApi {
  int ticks();
}
