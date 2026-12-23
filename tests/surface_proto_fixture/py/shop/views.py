import smtplib
from ftplib import FTP

import dns.resolver
import ldap
import ldap3
import paramiko
import requests
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from pysnmp.hlapi import CommunityData, SnmpEngine, UdpTransportTarget, getCmd


@csrf_exempt
def purge(request):
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute("DELETE FROM shop_item")
    return JsonResponse({"purged": True})


@csrf_exempt
def github_open(request):
    kind = request.headers.get("X-GitHub-Event")
    return JsonResponse({"seen": kind})


def ldap_search(request):
    server = ldap3.Server("ldap://dir.shop.example:389")
    conn = ldap3.Connection(server, user="cn=admin,dc=example", password="SURFEXT-PY-LDAP-PW")
    conn.bind()
    uid = request.GET["uid"]
    conn.search("dc=example", "(uid=%s)" % uid)
    return JsonResponse({"ok": True})


def ldap_cert_off(request):
    conn = ldap.initialize("ldaps://dir.shop-insecure.example:636")
    conn.set_option(ldap.OPT_X_TLS_REQUIRE_CERT, ldap.OPT_X_TLS_NEVER)
    conn.simple_bind_s("cn=admin,dc=example", "SURFEXT-PY-LDAP-CERT-PW")
    return JsonResponse({"ok": True})


def send_mail(request):
    smtp = smtplib.SMTP("smtp.shop.example", 25)
    smtp.login("shop", "SURFEXT-PY-SMTP-PW")
    smtp.sendmail("a@shop.example", ["b@shop.example"], "hi")
    return JsonResponse({"ok": True})


def snmp_get(request):
    return JsonResponse({"ok": bool(getCmd(
        SnmpEngine(),
        CommunityData("SURFEXT-PY-SNMP-COMM", mpModel=1),
        UdpTransportTarget(("snmp.shop.example", 161)),
        "1.3.6.1.2.1.1.1.0",
    ))})


def dns_lookup(request):
    name = request.GET["host"]
    resolver = dns.resolver.Resolver()
    resolver.nameservers = ["ns.shop.example"]
    resolver.resolve(name, "A")
    return JsonResponse({"ok": True})


def fetch_url(request):
    target = request.GET["url"]
    requests.get(target, timeout=5)
    return JsonResponse({"ok": True})


def ftp_get(request):
    ftp = FTP("ftp.shop.example")
    ftp.login("shop", "SURFEXT-PY-FTP-PW")
    ftp.retrlines("LIST")
    return JsonResponse({"ok": True})


def ssh_loose(request):
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(hostname="ssh.shop.example", username="root", password="SURFEXT-PY-SSH-PW")
    client.exec_command("id")
    return JsonResponse({"ok": True})
