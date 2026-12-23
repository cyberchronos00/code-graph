<?php

return [
    "github" => [
        "client_id" => env("GITHUB_CLIENT_ID"),
        "client_secret" => env("GITHUB_CLIENT_SECRET"),
        "redirect" => env("GITHUB_REDIRECT_URI"),
    ],
    "oidc" => [
        "client_id" => env("OIDC_CLIENT_ID"),
        "client_secret" => env("OIDC_CLIENT_SECRET"),
        "redirect" => "https://app.example/callback",
        "issuer" => "https://idp.laravel.example",
    ],
];
