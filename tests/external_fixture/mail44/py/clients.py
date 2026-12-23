"""SMTP / IMAP / POP3 clients for issue #44."""
import imaplib
import os
import poplib
import smtplib


def send_starttls(msg):
    with smtplib.SMTP("smtp.starttls.example", 587) as s:
        s.starttls()
        s.login("shop", os.environ["SMTP_PASSWORD"])
        s.send_message(msg)


def send_implicit(msg):
    with smtplib.SMTP_SSL("smtp.implicit.example", 465) as s:
        s.login("shop", os.environ["SMTP_PASSWORD"])
        s.send_message(msg)


def send_plain(msg):
    with smtplib.SMTP("smtp.plain.example", 25) as s:
        s.login("shop", "fixture-smtp-literal-pw")
        s.send_message(msg)


def fetch_inbox():
    box = imaplib.IMAP4_SSL("imap.implicit.example", 993)
    box.login("shop", os.environ["IMAP_PASSWORD"])
    box.select("INBOX")
    box.fetch("1", "(RFC822)")


def idle_inbox():
    box = imaplib.IMAP4_SSL("imap.implicit.example", 993)
    box.select("INBOX")
    box.idle()


def fetch_pop():
    box = poplib.POP3_SSL("pop.implicit.example", 995)
    box.user("shop")
    box.pass_(os.environ["POP3_PASSWORD"])
    box.retr(1)
