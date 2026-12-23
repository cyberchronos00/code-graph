import asyncio
import websockets


async def talk():
    async with websockets.connect("ws://127.0.0.1:8765/live") as ws:
        await ws.send("hi")
