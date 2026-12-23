<?php

use Dapphp\Radius\Radius;

function radius_literal($user, $password) {
    $client = new Radius();
    $client->setServer("radius.php.literal.example")->setSecret("fixture-php-radius-literal-secret");
    return $client->accessRequest($user, $password);
}

function radius_env($user, $password) {
    $client = new Radius();
    $client->setServer("radius.php.env.example")->setSecret(getenv("RADIUS_SECRET"));
    return $client->accessRequest($user, $password);
}
