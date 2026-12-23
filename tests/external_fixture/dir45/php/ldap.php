<?php

function login_plain($user, $password) {
    $ldap = ldap_connect("ldap://dir.php.example:389");
    ldap_bind($ldap, "cn=admin,dc=example", "fixture-php-ldap-literal-pw");
    ldap_search($ldap, "dc=example", "(uid=$user)");
}

function login_starttls($user) {
    $ldap = ldap_connect("ldap://dir.php.starttls.example:389");
    ldap_start_tls($ldap);
    ldap_bind($ldap, "cn=admin,dc=example", getenv("LDAP_BIND_PASSWORD"));
    ldap_search($ldap, "dc=example", "(uid=" . ldap_escape($user, "", LDAP_ESCAPE_FILTER) . ")");
}

function login_ldaps() {
    $ldap = ldap_connect("ldaps://dir.php.ldaps.example:636");
    ldap_bind($ldap, "cn=admin,dc=example", getenv("LDAP_BIND_PASSWORD"));
}

function login_anonymous() {
    $ldap = ldap_connect("ldap://dir.php.anon.example:389");
    ldap_bind($ldap);
}

function login_cert_off() {
    $ldap = ldap_connect("ldaps://dir.php.insecure.example:636");
    ldap_set_option($ldap, LDAP_OPT_X_TLS_REQUIRE_CERT, LDAP_OPT_X_TLS_NEVER);
    ldap_bind($ldap, "cn=admin,dc=example", getenv("LDAP_BIND_PASSWORD"));
}

function search_unescaped() {
    $ldap = ldap_connect("ldap://dir.php.filter.example:389");
    ldap_bind($ldap, "cn=admin,dc=example", getenv("LDAP_BIND_PASSWORD"));
    $uid = $_GET["uid"];
    ldap_search($ldap, "dc=example", "(uid=$uid)");
}
