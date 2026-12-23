import socketio

from app.models import OrderCreated

sio = socketio.AsyncServer()
client = socketio.AsyncClient()


@sio.on("order:created")
async def on_created(sid, payload: OrderCreated):
    await client.emit("order:seen", payload)


@sio.on("order:seen")
async def on_seen(sid, payload: OrderCreated):
    return payload.sku
