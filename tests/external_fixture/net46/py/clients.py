"""DNS / SNMP / syslog / StatsD / OTLP / GELF / Fluentd / NTP / Modbus / OPC UA / BACnet / XMPP / IRC."""
import logging.handlers
import os
import socket

import dns.resolver
import graypy
import ntplib
import statsd
from asyncua import Client as OpcClient
from fluent import sender as fluent_sender
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from pymodbus.client import ModbusTcpClient
from pysnmp.hlapi import CommunityData, SnmpEngine, UdpTransportTarget, getCmd
import BAC0
import slixmpp
import irc.client


def dns_lookup():
    resolver = dns.resolver.Resolver()
    resolver.nameservers = ["ns.py.example"]
    return dns.resolver.resolve("lookup.py.example", "A")


def dns_from_request(request):
    name = request.args["host"]
    resolver = dns.resolver.Resolver()
    resolver.nameservers = ["ns.input.example"]
    return resolver.resolve(name, "A")


def snmp_v2c_literal():
    return getCmd(
        SnmpEngine(),
        CommunityData("fixture-snmp-community-public", mpModel=1),
        UdpTransportTarget(("snmp.py.example", 161)),
        "1.3.6.1.2.1.1.1.0",
    )


def snmp_env_community():
    return getCmd(
        SnmpEngine(),
        CommunityData(os.environ["SNMP_COMMUNITY"], mpModel=1),
        UdpTransportTarget(("snmp.env.example", 161)),
        "1.3.6.1.2.1.1.1.0",
    )


def syslog_udp_audit():
    handler = logging.handlers.SysLogHandler(address=("syslog.py.example", 514))
    log = logging.getLogger("audit")
    log.addHandler(handler)
    log.info("audit login")
    return handler


def statsd_literal():
    client = statsd.StatsClient("statsd.py.example", 8125)
    client.incr("orders.created")
    return client


def statsd_template(status):
    client = statsd.StatsClient("statsd.py.example", 8125)
    client.incr(f"orders.{status}")
    return client


def otlp_export():
    return OTLPSpanExporter(endpoint="http://otel.py.example:4317")


def gelf_emit():
    return graypy.GELFUDPHandler("gelf.py.example", 12201)


def fluentd_emit():
    return fluent_sender.FluentSender("app", host="fluentd.py.example", port=24224)


def ntp_sync():
    return ntplib.NTPClient().request("ntp.py.example")


def modbus_read():
    client = ModbusTcpClient("modbus.py.example", port=502)
    return client.read_holding_registers(100)


def write_coil(request):
    addr = request.args["addr"]
    client = ModbusTcpClient("modbus.handler.example", port=502)
    return client.write_coil(int(addr), True)


def opcua_read():
    return OpcClient("opc.tcp://opcua.py.example:4840")


def bacnet_read():
    return BAC0.connect(ip="bacnet.py.example")


def xmpp_connect():
    return slixmpp.ClientXMPP("bot@xmpp.py.example", "unused")


def irc_connect():
    client = irc.client.Reactor()
    return client.server().connect("irc.py.example", 6667, "bot")


def env_otlp():
    return OTLPSpanExporter(endpoint=os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"])


def env_statsd_missing():
    host = os.environ["STATSD_UNKNOWN_HOST"]
    return statsd.StatsClient(host, 8125)
