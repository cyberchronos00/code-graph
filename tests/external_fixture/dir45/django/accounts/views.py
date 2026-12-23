import ldap3
from django.conf import settings


def login(request):
    server = ldap3.Server(settings.AUTH_LDAP_SERVER_URI)
    conn = ldap3.Connection(server, user=settings.AUTH_LDAP_BIND_DN,
                            password=settings.AUTH_LDAP_BIND_PASSWORD)
    conn.start_tls()
    conn.bind()
    return "ok"
