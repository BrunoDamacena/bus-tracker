from fastapi import WebSocket

from app.entities.events import StudentEvent, StudentStatusEvent


class WebSocketManager:
    def __init__(self) -> None:
        self.connections: dict[tuple[str, str], set[WebSocket]] = {}

    async def connect(
        self, key: tuple[str, str], websocket: WebSocket, initial_status: StudentStatusEvent
    ) -> None:
        await websocket.accept()
        await websocket.send_json(initial_status)
        self.connections.setdefault(key, set()).add(websocket)

    def disconnect(self, key: tuple[str, str], websocket: WebSocket) -> None:
        student_connections = self.connections.get(key)
        if student_connections is None:
            return
        student_connections.discard(websocket)
        if not student_connections:
            self.connections.pop(key, None)

    async def broadcast(self, key: tuple[str, str], event: StudentEvent) -> None:
        disconnected: list[WebSocket] = []
        for websocket in list(self.connections.get(key, set())):
            try:
                await websocket.send_json(event)
            except Exception:
                disconnected.append(websocket)
        for websocket in disconnected:
            self.disconnect(key, websocket)
