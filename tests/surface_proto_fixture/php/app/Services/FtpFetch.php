<?php

namespace App\Services;

class FtpFetch
{
    public function list(): void
    {
        $ftp = ftp_connect('ftp.shop-php.example');
        ftp_login($ftp, 'shop', 'SURFEXT-PHP-FTP-PW');
    }
}
