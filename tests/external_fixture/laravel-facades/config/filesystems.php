<?php

return [
    'default' => env('FILESYSTEM_DISK', 'sftp'),
    'disks' => [
        'local' => [
            'driver' => 'local',
            'root' => storage_path('app'),
        ],
        'sftp' => [
            'driver' => 'sftp',
            'host' => env('SFTP_HOST'),
            'username' => env('SFTP_USERNAME'),
            'password' => env('SFTP_PASSWORD'),
            'port' => env('SFTP_PORT', 22),
        ],
        's3' => [
            'driver' => 's3',
            'bucket' => env('AWS_BUCKET'),
        ],
    ],
];
