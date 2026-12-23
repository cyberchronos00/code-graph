from fastapi import FastAPI

app = FastAPI()


@app.websocket("/live")
async def handler(websocket):
    await websocket.accept()
    await websocket.receive_text()
