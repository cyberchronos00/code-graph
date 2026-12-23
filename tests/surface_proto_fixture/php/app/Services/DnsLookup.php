<?php

namespace App\Services;

class DnsLookup
{
    public function resolve(): void
    {
        $host = $_GET['host'];
        gethostbyname($host);
    }
}
