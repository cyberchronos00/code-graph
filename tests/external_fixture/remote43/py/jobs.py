"""Hermetic remote-access jobs for issue #43."""
import os
import subprocess
from ftplib import FTP, FTP_TLS

import paramiko
import pysftp
from smbprotocol.connection import Connection


def run_ssh():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.connect(hostname="backup.example.net", port=22, username="deploy",
                   key_filename="keys/deploy_rsa")
    client.exec_command("uptime")


def run_ssh_insecure():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(hostname="legacy.example.net", username="root", password="fixture-ssh-literal-pw")
    client.exec_command("id")


def upload_sftp():
    with pysftp.Connection(host="files.example.net", username="drop",
                           password=os.environ["SFTP_PASSWORD"]) as sftp:
        sftp.put("local.bin", "/incoming/local.bin")


def push_ftp():
    ftp = FTP()
    ftp.connect("ftp.example.net", 21)
    ftp.login("anon", password=os.environ["FTP_PASSWORD"])
    ftp.storbinary("STOR inbox/a.bin", open("a.bin", "rb"))


def push_ftps():
    ftp = FTP_TLS()
    ftp.connect("ftps.example.net", 990)
    ftp.login("xfer", password=os.environ["FTPS_PASSWORD"])
    ftp.prot_p()
    ftp.storbinary("STOR inbox/a.bin", open("a.bin", "rb"))


def list_smb():
    conn = Connection(guid="x", server_name="nas.example.net", port=445)
    conn.connect()
    return conn


def read_unc():
    with open(r"\\nas.example.net\docs\report.csv") as fh:
        return fh.read()


def read_mount():
    with open("/mnt/share/report.csv") as fh:
        return fh.read()


def copy_out():
    subprocess.run(["scp", "build.tar", "deploy@drop.example.net:/srv/in/"], check=True)
    subprocess.run(["rsync", "-e", "ssh", "-a", "dist/", "deploy@drop.example.net:/srv/www/"], check=True)
