<?php

use Webklex\PHPIMAP\ClientManager;

function fetch_webklex(): void
{
    $cm = new ClientManager();
    $client = $cm->make([
        'host' => 'imap.webklex.example',
        'port' => 993,
        'encryption' => 'ssl',
        'password' => getenv('IMAP_PASSWORD'),
    ]);
    $client->connect();
    $folder = $client->getFolder('INBOX');
    $folder->query()->all();
}

function fetch_horde(): void
{
    $client = new Horde_Imap_Client_Socket([
        'username' => 'shop',
        'password' => getenv('IMAP_PASSWORD'),
        'hostspec' => 'imap.horde.example',
        'port' => 993,
        'secure' => 'ssl',
    ]);
    $client->login();
    $client->openMailbox('INBOX');
}
