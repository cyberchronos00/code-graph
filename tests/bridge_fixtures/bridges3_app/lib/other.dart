import 'package:flutter/services.dart';
import 'channels.dart';

Future<void> fromOtherFile(MethodChannel channel) {
  return channel.invokeMethod('fromOther');
}

Future<void> bootOther() {
  const ch = MethodChannel('samples.flutter.dev/passed');
  return fromOtherFile(ch);
}
