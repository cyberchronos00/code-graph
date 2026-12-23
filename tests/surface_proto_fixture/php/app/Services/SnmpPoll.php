<?php

namespace App\Services;

class SnmpPoll
{
    public function get(): void
    {
        snmpget('snmp.shop-php.example', 'SURFEXT-PHP-SNMP-COMM', 'sysDescr.0');
    }
}
