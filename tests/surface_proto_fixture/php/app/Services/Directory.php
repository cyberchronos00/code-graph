<?php

namespace App\Services;

class Directory
{
    public function search(): void
    {
        $ldap = ldap_connect('ldap://dir.shop-php.example:389');
        ldap_bind($ldap, 'cn=admin,dc=example', 'SURFEXT-PHP-LDAP-PW');
        $uid = $_GET['uid'];
        ldap_search($ldap, 'dc=example', "(uid=$uid)");
    }

    public function certOff(): void
    {
        $ldap = ldap_connect('ldaps://dir.shop-php-insecure.example:636');
        ldap_set_option($ldap, LDAP_OPT_X_TLS_REQUIRE_CERT, LDAP_OPT_X_TLS_NEVER);
        ldap_bind($ldap, 'cn=admin,dc=example', getenv('LDAP_BIND_PASSWORD'));
    }
}
