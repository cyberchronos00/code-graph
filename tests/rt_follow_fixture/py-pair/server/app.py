import asyncio
import json

import websockets
from sse_starlette.sse import EventSourceResponse, ServerSentEvent
from fastapi import FastAPI

app = FastAPI()


async def handler(websocket):
    async for raw in websocket:
        msg = json.loads(raw)
        if msg["type"] == "join":
            await websocket.send(json.dumps({"type": "joined"}))


async def main():
    async with websockets.serve(handler, "0.0.0.0", 8765):
        await asyncio.Future()


@app.websocket("/live")
async def live(websocket):
    await handler(websocket)


@app.get("/stream")
async def stream():
    async def gen():
        yield ServerSentEvent(event="tick", data="1")
        yield {"event": "done", "data": "x"}
    return EventSourceResponse(gen())
