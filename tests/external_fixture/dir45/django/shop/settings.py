import os

AUTH_LDAP_SERVER_URI = "ldap://dir.django.example:389"
AUTH_LDAP_BIND_DN = "cn=admin,dc=example"
AUTH_LDAP_BIND_PASSWORD = os.environ["AUTH_LDAP_BIND_PASSWORD"]
AUTH_LDAP_START_TLS = True
AUTHENTICATION_BACKENDS = ["django_auth_ldap.backend.LDAPBackend"]
