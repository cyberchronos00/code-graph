import requests
from flask import Flask, request

app = Flask(__name__)


@app.get("/proxy")
def proxy():
    url = request.args.get("url")
    return requests.get(url).text


@app.get("/plain")
def plain():
    return requests.get("http://legacy.example/status").text
