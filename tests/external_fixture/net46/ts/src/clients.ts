import dns from "dns";
import snmp from "net-snmp";
import winston from "winston";
import "winston-syslog";
import StatsD from "hot-shots";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-grpc";
import { OPCUAClient } from "node-opcua";
import ModbusRTU from "modbus-serial";
import JsSIP from "jssip";
import { client as xmppClient } from "@xmpp/client";
import ntpClient from "ntp-client";
import bacnet from "node-bacnet";
import fluent from "fluent-logger";

export async function dnsLookup() {
  const resolver = new dns.promises.Resolver();
  resolver.setServers(["ns.ts.example"]);
  return resolver.resolve("lookup.ts.example", "A");
}

export function snmpGet() {
  const session = snmp.createSession("snmp.ts.example", "fixture-ts-snmp-community");
  session.get(["1.3.6.1.2.1.1.1.0"], () => undefined);
  return session;
}

export function syslogEmit() {
  return new winston.transports.Syslog({ host: "syslog.ts.example", port: 514, protocol: "udp4" });
}

export function statsdMetric() {
  const client = new StatsD({ host: "statsd.ts.example", port: 8125 });
  client.increment("orders.created");
  return client;
}

export function otlpExport() {
  return new OTLPTraceExporter({ url: "http://otel.ts.example:4317" });
}

export async function opcuaRead() {
  const client = OPCUAClient.create({ endpointMustExist: false });
  await client.connect("opc.tcp://opcua.ts.example:4840");
  return client;
}

export function modbusRead() {
  const client = new ModbusRTU();
  client.connectTCP("modbus.ts.example", { port: 502 });
  return client.readHoldingRegisters(100, 1);
}

export function sipRegister() {
  return new JsSIP.UA({ uri: "sip:alice@sip.ts.example", sockets: [] });
}

export function xmppConnect() {
  return xmppClient({ service: "xmpp://xmpp.ts.example:5222", domain: "xmpp.ts.example" });
}

export function ntpSync() {
  return ntpClient.getNetworkTime("ntp.ts.example", 123);
}

export function bacnetRead() {
  return bacnet({ host: "bacnet.ts.example" });
}

export function fluentdEmit() {
  return fluent.createFluentSender("app", { host: "fluentd.ts.example", port: 24224 });
}

export function ircConnect() {
  const irc = require("irc");
  return new irc.Client("irc.ts.example", "bot");
}
