#include <ares.h>
#include <net-snmp/net-snmp-config.h>
#include <net-snmp/net-snmp-includes.h>
#include <syslog.h>
#include <open62541/client.h>
#include <modbus.h>

void dns_lookup_c(void) {
    ares_channel channel;
    ares_gethostbyname(channel, "lookup.c.example", AF_INET, 0, 0);
}

void snmp_get_c(void) {
    struct snmp_session session;
    snmp_sess_init(&session);
    session.peername = "snmp.c.example";
    session.community = (unsigned char *)"fixture-c-snmp-community";
    snmp_open(&session);
}

void syslog_c(void) {
    openlog("app", LOG_PID, LOG_USER);
    syslog(LOG_INFO, "hello");
}

void opcua_c(void) {
    UA_Client *client = UA_Client_new();
    UA_Client_connect(client, "opc.tcp://opcua.c.example:4840");
}

void modbus_c(void) {
    modbus_t *ctx = modbus_new_tcp("modbus.c.example", 502);
    modbus_read_registers(ctx, 100, 1, 0);
}
