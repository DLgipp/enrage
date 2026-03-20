from __future__ import annotations

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from .room_manager import RoomManager

app = FastAPI()

room_manager = RoomManager()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    await room_manager.register_socket(ws)
    try:
        while True:
            msg = await ws.receive_json()
            await room_manager.handle_message(ws, msg)
    except WebSocketDisconnect:
        await room_manager.unregister_socket(ws)

