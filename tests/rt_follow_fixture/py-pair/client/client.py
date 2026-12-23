import asyncio
import json

import aiohttp
import socketio
import websockets

sio = socketio.AsyncClient()


async def ws_client():
    async with websockets.connect("ws://127.0.0.1:8765/live") as ws:
        await ws.send(json.dumps({"type": "join"}))
        raw = await ws.recv()
        msg = json.loads(raw)
        if msg["type"] == "joined":
            return msg


async def aio_client():
    session = aiohttp.ClientSession()
    ws = await session.ws_connect("ws://127.0.0.1:8765/live")
    await ws.send_str(json.dumps({"type": "chat"}))


async def sio_client():
    await sio.connect("http://127.0.0.1:3000", namespaces=["/chat"])
    sio.on("order:created", on_order)
    await sio.emit("order:create", {"id": 1})


def on_order(data):
    return data
