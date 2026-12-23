<?php

use Monolog\Handler\SyslogUdpHandler;
use Monolog\Handler\GelfHandler;
use Monolog\Handler\Gelf\UdpTransport;

return [
    'default' => 'stack',
    'channels' => [
        'syslog' => [
            'driver' => 'monolog',
            'handler' => SyslogUdpHandler::class,
            'with' => [
                'host' => 'syslog.laravel.example',
                'port' => 514,
            ],
        ],
        'gelf' => [
            'driver' => 'monolog',
            'handler' => GelfHandler::class,
            'with' => [
                'publisher' => new UdpTransport('gelf.laravel.example', 12201),
            ],
        ],
    ],
];
