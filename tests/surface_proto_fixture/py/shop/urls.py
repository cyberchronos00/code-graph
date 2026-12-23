from django.urls import path

from . import views

urlpatterns = [
    path("admin/purge/", views.purge),
    path("hooks/github-open/", views.github_open),
    path("ldap/", views.ldap_search),
    path("ldap-cert/", views.ldap_cert_off),
    path("mail/", views.send_mail),
    path("snmp/", views.snmp_get),
    path("dns/", views.dns_lookup),
    path("fetch/", views.fetch_url),
    path("ftp/", views.ftp_get),
    path("ssh/", views.ssh_loose),
]
