<?php

namespace App\Services;

class SshRun
{
    public function exec(): void
    {
        $ssh = ssh2_connect('ssh.shop-php.example', 22);
        ssh2_auth_password($ssh, 'root', 'SURFEXT-PHP-SSH-PW');
    }
}
