import 'dart:isolate';

import 'package:async/async.dart';

Future<void> startInbox() async {
  final port = ReceivePort();
  await Isolate.spawn(inboxEntry, port.sendPort);
  final SendPort child = await port.first;
  child.send('job');
}

void inboxEntry(SendPort parent) {
  final rx = ReceivePort();
  parent.send(rx.sendPort);
  rx.listen(onJob);
  parent.send('ready');
}

void onJob(dynamic message) {
  print(message);
}

Future<void> startInboxQueue() async {
  final port = ReceivePort();
  await Isolate.spawn(inboxEntry, port.sendPort);
  final events = StreamQueue<dynamic>(port);
  final SendPort child = await events.next;
  child.send('queued');
}

Future<void> firstWithoutSend() async {
  final port = ReceivePort();
  await Isolate.spawn(inboxEntry, port.sendPort);
  print(await port.first);                       // first reply is read, nothing is sent on it
}

void unrelatedSend(SendPort other) {
  other.send('no isolate');                      // a SendPort that did not come from the first reply
}
