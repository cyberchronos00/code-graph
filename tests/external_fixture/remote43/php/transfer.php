<?php
use phpseclib3\Net\SFTP;
use phpseclib3\Net\SSH2;

function ssh_exec() {
    $ssh = new SSH2('backup.example.net');
    $ssh->login('deploy', getenv('SSH_PASSWORD'));
    return $ssh->exec('uptime');
}

function sftp_put() {
    $sftp = new SFTP('files.example.net');
    $sftp->login('drop', getenv('SFTP_PASSWORD'));
    $sftp->put('/incoming/local.bin', 'local.bin');
}

function ftp_push() {
    $c = ftp_connect('ftp.example.net', 21);
    ftp_login($c, 'anon', getenv('FTP_PASSWORD'));
    ftp_put($c, 'inbox/a.bin', 'a.bin');
}

function ftps_push() {
    $c = ftp_ssl_connect('ftps.example.net', 990);
    ftp_login($c, 'xfer', getenv('FTPS_PASSWORD'));
}
