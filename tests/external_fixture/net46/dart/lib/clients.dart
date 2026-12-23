import 'package:dart_snmp/dart_snmp.dart';
import 'package:modbus_client/modbus_client.dart';

Future<void> snmpGet() async {
  final session = await Snmp.createSession('snmp.dart.example');
  await session.get(Oid.fromString('1.3.6.1.2.1.1.1.0'));
}

Future<void> modbusRead() async {
  final client = ModbusClientTcp('modbus.dart.example', port: 502);
  await client.connect();
}
