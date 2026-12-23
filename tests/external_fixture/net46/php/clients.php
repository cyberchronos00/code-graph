<?php

use Monolog\Handler\SyslogUdpHandler;
use Monolog\Handler\GelfHandler;
use Monolog\Handler\Gelf\UdpTransport;
use League\StatsD\Client as StatsDClient;
use Symfony\Component\Process\Process;

function dns_lookup_php(): array
{
    checkdnsrr('lookup.php.example', 'MX');
    return dns_get_record('lookup.php.example', DNS_A);
}

function snmp_get_php()
{
    return snmpget('snmp.php.example', 'fixture-php-snmp-community', 'sysDescr.0');
}

function snmp_cli_poll()
{
    $process = new Process(['snmpwalk', '-v2c', '-c', 'fixture-php-snmp-community', 'snmp.cli.example', 'IF-MIB::ifDescr']);
    $process->run();
    return $process;
}

function syslog_udp_php()
{
    return new SyslogUdpHandler('syslog.php.example', 514);
}

function gelf_php()
{
    return new GelfHandler(new UdpTransport('gelf.php.example', 12201));
}

function statsd_php()
{
    $client = new StatsDClient();
    $client->configure(['host' => 'statsd.php.example', 'port' => 8125]);
    $client->increment('orders.created');
    return $client;
}
