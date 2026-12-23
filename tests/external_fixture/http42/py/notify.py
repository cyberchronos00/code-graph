import os

import requests


def ping_stripe():
    return requests.get("https://api.stripe.com/v1/charges")


def ping_plain():
    return requests.get("http://legacy.example/status")


def ping_env():
    return requests.get(os.environ["PARTNER_URL"] + "/v1/ping")


def ping_own_api():
    return requests.get(os.environ["API_URL"] + "/books")


def ping_keyed():
    return requests.get(
        "https://api.stripe.com/v1/customers",
        headers={"Authorization": "Bearer " + os.environ["STRIPE_SECRET_KEY"]},
    )


def ping_hardcoded():
    return requests.get(
        "https://hooks.example.net/x",
        headers={"Authorization": "Bearer fixtureHardcodedKey99"},
    )
