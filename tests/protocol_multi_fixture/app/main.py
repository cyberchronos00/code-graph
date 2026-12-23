from fastapi import FastAPI

from app.bus import publish_created
from app.events import sio
from app.rpc_client import place

app = FastAPI()


@app.post("/orders")
async def create_order(sku: str, qty: int):
    publish_created(sku, qty)
    await sio.emit("order:created", {"sku": sku})
    place(sku)
    return {"ok": True}


@app.get("/health")
async def health():
    return {"ok": True}
