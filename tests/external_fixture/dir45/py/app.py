"""Flask login routes for issue #45 directory / IdP fixtures."""
from flask import Flask, request

import ldap

from clients import (
    bind_plain,
    bind_starttls,
    bind_ldaps,
    bind_anonymous,
    radius_literal,
    radius_env,
    kerberos_get,
    oidc_login,
    oidc_insecure,
    saml_login,
)

app = Flask(__name__)


@app.post("/login")
def login():
    bind_plain(request.form.get("user"), request.form.get("password"))
    return "ok"


@app.post("/login/tls")
def login_tls():
    bind_starttls(request.form.get("user"), request.form.get("password"))
    return "ok"


@app.post("/login/ldaps")
def login_ldaps():
    bind_ldaps(request.form.get("user"), request.form.get("password"))
    return "ok"


@app.get("/login/anon")
def login_anon():
    bind_anonymous()
    return "ok"


@app.get("/search")
def search():
    conn = ldap.initialize("ldap://dir.filter.example:389")
    conn.simple_bind_s("cn=admin,dc=example", "fixture-ldap-filter-pw")
    uid = request.args.get("uid")
    conn.search_s("dc=example", ldap.SCOPE_SUBTREE, "(uid=%s)" % uid)
    return "ok"


@app.post("/login/radius")
def login_radius():
    radius_literal(request.form.get("user"), request.form.get("password"))
    radius_env(request.form.get("user"), request.form.get("password"))
    return "ok"


@app.get("/login/kerberos")
def login_kerberos():
    return kerberos_get()


@app.get("/login/oidc")
def login_oidc():
    return oidc_login()


@app.get("/login/oidc/insecure")
def login_oidc_insecure():
    return oidc_insecure()


@app.post("/login/saml")
def login_saml():
    return saml_login()
