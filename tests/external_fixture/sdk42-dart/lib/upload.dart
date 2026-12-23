import 'dart:io';
import 'package:firebase_storage/firebase_storage.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:cloud_firestore/cloud_firestore.dart';

Future<void> uploadAmbient() async {
  await FirebaseStorage.instance.ref('media');
  await FirebaseStorage.instance.bucket('media');
}

Future<void> uploadEnv() async {
  final bucket = Platform.environment['GCS_BUCKET']!;
  await FirebaseStorage.instance.bucket(bucket);
}

Future<void> notifyShipped() async {
  await FirebaseMessaging.instance.send(null);
}

Future<void> loadOrders() async {
  await FirebaseFirestore.instance.collection('orders');
}
