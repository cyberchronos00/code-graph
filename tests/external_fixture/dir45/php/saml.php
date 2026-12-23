<?php

use OneLogin\Saml2\Auth;

function saml_login() {
    $settings = [
        "idp" => [
            "entityId" => "https://idp.php.saml.example/metadata",
            "singleSignOnService" => ["url" => "https://idp.php.saml.example/sso"],
        ],
        "sp" => ["entityId" => "https://app.example/sp"],
    ];
    $auth = new Auth($settings);
    return $auth->login();
}
