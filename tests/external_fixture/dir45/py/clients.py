"""LDAP / RADIUS / Kerberos / OIDC / SAML clients for issue #45."""
import os

import ldap
import ldap3
import requests
from authlib.integrations.requests_client import OAuth2Session
from onelogin.saml2.auth import OneLogin_Saml2_Auth
from pyrad.client import Client
from pyrad.dictionary import Dictionary
from requests_kerberos import HTTPKerberosAuth


def bind_plain(user, password):
    server = ldap3.Server("ldap://dir.plain.example:389")
    conn = ldap3.Connection(server, user="cn=admin,dc=example", password="fixture-ldap-literal-pw")
    conn.bind()
    conn.search("dc=example", "(uid=%s)" % user)
    return conn


def bind_starttls(user, password):
    server = ldap3.Server("ldap://dir.starttls.example:389")
    conn = ldap3.Connection(server, user="cn=admin,dc=example", password=os.environ["LDAP_BIND_PASSWORD"])
    conn.start_tls()
    conn.bind()
    conn.search("dc=example", "(uid=%s)" % user)
    return conn


def bind_ldaps(user, password):
    server = ldap3.Server("ldaps://dir.ldaps.example:636", use_ssl=True)
    conn = ldap3.Connection(server, user="cn=admin,dc=example", password=os.environ["LDAP_BIND_PASSWORD"])
    conn.bind()
    return conn


def bind_anonymous():
    conn = ldap.initialize("ldap://dir.anon.example:389")
    conn.simple_bind_s("", "")
    return conn


def bind_cert_off():
    conn = ldap.initialize("ldaps://dir.insecure.example:636")
    conn.set_option(ldap.OPT_X_TLS_REQUIRE_CERT, ldap.OPT_X_TLS_NEVER)
    conn.simple_bind_s("cn=admin,dc=example", os.environ["LDAP_BIND_PASSWORD"])
    return conn


def search_unescaped(uid):
    conn = ldap.initialize("ldap://dir.filter.example:389")
    conn.simple_bind_s("cn=admin,dc=example", os.environ["LDAP_BIND_PASSWORD"])
    conn.search_s("dc=example", ldap.SCOPE_SUBTREE, "(uid=%s)" % uid)
    return conn


def radius_literal(user, password):
    client = Client(server="radius.literal.example", secret=b"fixture-radius-literal-secret",
                    dict=Dictionary("dictionary"))
    return client


def radius_env(user, password):
    client = Client(server="radius.env.example", secret=os.environ["RADIUS_SECRET"].encode(),
                    dict=Dictionary("dictionary"))
    return client


def kerberos_get():
    return requests.get("https://app.example/secure", auth=HTTPKerberosAuth())


def oidc_login():
    oauth = OAuth2Session("client-id", os.environ["OIDC_CLIENT_SECRET"],
                          redirect_uri="https://app.example/callback")
    return oauth.create_authorization_url("https://idp.oidc.example/authorize")


def oidc_insecure():
    oauth = OAuth2Session("client-id", os.environ["OIDC_CLIENT_SECRET"],
                          redirect_uri="https://app.example/callback")
    oauth.checks = ["none"]
    return oauth.create_authorization_url("https://idp.insecure.example/authorize")


def saml_login():
    req = {"https": "on", "http_host": "app.example", "script_name": "/login/saml",
           "get_data": {}, "post_data": {}}
    auth = OneLogin_Saml2_Auth(req, old_settings={
        "idp": {"entityId": "https://idp.saml.example/metadata",
                "singleSignOnService": {"url": "https://idp.saml.example/sso"}},
        "sp": {"entityId": "https://app.example/sp"},
    })
    return auth.login()
