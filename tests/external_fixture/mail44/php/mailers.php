<?php

use PHPMailer\PHPMailer\PHPMailer;

function send_phpmailer(): void
{
    $mail = new PHPMailer(true);
    $mail->isSMTP();
    $mail->Host = 'smtp.phpmailer.example';
    $mail->Port = 465;
    $mail->SMTPSecure = 'ssl';
    $mail->Username = 'shop';
    $mail->Password = getenv('SMTP_PASSWORD');
    $mail->send();
}

function send_plain_phpmailer(): void
{
    $mail = new PHPMailer(true);
    $mail->isSMTP();
    $mail->Host = 'smtp.plain.phpmailer.example';
    $mail->Port = 25;
    $mail->SMTPSecure = false;
    $mail->Password = 'fixture-php-literal-pw';
    $mail->send();
}

function send_pear(): void
{
    $smtp = new Net_SMTP('smtp.pear.example', 587);
    $smtp->connect();
    $smtp->auth('shop', getenv('SMTP_PASSWORD'));
}

function fetch_imap(): void
{
    $mbox = imap_open('{imap.php.example:993/imap/ssl}INBOX', 'shop', getenv('IMAP_PASSWORD'));
    imap_fetchbody($mbox, 1, '');
}

function fetch_socket(): void
{
    $fp = stream_socket_client('ssl://imap.socket.example:993');
    fwrite($fp, "a1 SELECT INBOX\r\n");
}
