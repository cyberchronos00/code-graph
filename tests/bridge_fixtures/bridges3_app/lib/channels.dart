import 'package:flutter/services.dart';

const messages = BasicMessageChannel<String>('samples.flutter.dev/messages', StringCodec());

Future<void> sendPing() async {
  await messages.send('ping');
}

class ChannelHolder {
  ChannelHolder(this.channel);
  final MethodChannel channel;

  Future<void> ping() => channel.invokeMethod('passedPing');
}

Future<void> boot() async {
  const ch = MethodChannel('samples.flutter.dev/passed');
  await ChannelHolder(ch).ping();
}
