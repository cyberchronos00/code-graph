<?php

function send_welcome(): void
{
    $dsn = $_ENV['MAILER_DSN'];
    $transport = Transport::fromDsn($dsn);
    $transport->send($email);
}
