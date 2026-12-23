<?php

use Illuminate\Support\Facades\Http;

function pingStripe() {
    return Http::get('https://api.stripe.com/v1/charges');
}

function pingPlain() {
    return Http::get('http://legacy.example/status');
}

function pingEnv() {
    return Http::get(env('PARTNER_URL') . '/v1/ping');
}

function pingOwnApi() {
    return Http::get(env('API_URL') . '/books');
}
