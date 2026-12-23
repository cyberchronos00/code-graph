#!/bin/sh
# LibreNMS-style polling through the net-snmp CLI, plus explicit DNS lookups.
snmpwalk -v2c -c fixture-sh-snmp-community snmp.sh.example IF-MIB::ifDescr
snmpget -v2c -c fixture-sh-snmp-community snmp.sh.example sysDescr.0
dig @ns.sh.example lookup.sh.example A
nslookup lookup.sh.example ns.sh.example
