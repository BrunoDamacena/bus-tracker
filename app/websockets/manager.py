import asyncio
from dataclasses import dataclass

from fastapi import WebSocket

from app.entities.events import StudentEvent, StudentStatusEvent


@dataclass
class Connection:
    queue: asyncio.Queue[StudentEvent]
    task: asyncio.Task[None] | None = None
    close_code: int = 1000
    started: bool = False


class WebSocketManager:
    def __init__(self, queue_size: int = 128, send_timeout_seconds: float = 5) -> None:
        if queue_size < 1 or send_timeout_seconds <= 0:
            raise ValueError("WebSocket queue size and timeout must be positive")
        self.queue_size = queue_size
        self.send_timeout_seconds = send_timeout_seconds
        self.connections: dict[tuple[str, str], dict[WebSocket, Connection]] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    async def accept(self, websocket: WebSocket) -> None:
        await asyncio.wait_for(websocket.accept(), timeout=self.send_timeout_seconds)

    async def connect(
        self, key: tuple[str, str], websocket: WebSocket, initial_status: StudentStatusEvent
    ) -> asyncio.Task[None]:
        # Accept before acquiring the state lock. Registration and initial-event
        # insertion do not yield, so live updates cannot overtake the snapshot.
        connection = Connection(asyncio.Queue(maxsize=self.queue_size))
        connection.queue.put_nowait(initial_status)
        self.connections.setdefault(key, {})[websocket] = connection
        task = asyncio.create_task(self._send_events(key, websocket, connection))
        connection.task = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def send(self, key: tuple[str, str], websocket: WebSocket, event: StudentEvent) -> None:
        connection = self.connections.get(key, {}).get(websocket)
        if connection is None:
            return
        try:
            connection.queue.put_nowait(event)
        except asyncio.QueueFull:
            self.disconnect(key, websocket, code=1013)

    async def broadcast(self, key: tuple[str, str], event: StudentEvent) -> None:
        for websocket in list(self.connections.get(key, {})):
            self.send(key, websocket, event)

    def disconnect(self, key: tuple[str, str], websocket: WebSocket, code: int = 1000) -> None:
        sockets = self.connections.get(key)
        if sockets is None:
            return
        connection = sockets.pop(websocket, None)
        if not sockets:
            self.connections.pop(key, None)
        if connection is not None:
            connection.close_code = code
            if (connection.started and connection.task is not None
                    and connection.task is not asyncio.current_task()):
                connection.task.cancel()

    async def _send_events(
        self, key: tuple[str, str], websocket: WebSocket, connection: Connection
    ) -> None:
        connection.started = True
        try:
            if websocket not in self.connections.get(key, {}):
                return
            while True:
                event = await connection.queue.get()
                try:
                    await asyncio.wait_for(
                        websocket.send_json(event), timeout=self.send_timeout_seconds
                    )
                finally:
                    connection.queue.task_done()
        except asyncio.CancelledError:
            pass
        except Exception:
            connection.close_code = 1013
        finally:
            self.disconnect(key, websocket, code=connection.close_code)
            try:
                await asyncio.wait_for(
                    websocket.close(code=connection.close_code), timeout=self.send_timeout_seconds
                )
            except Exception:
                pass

    async def stop(self) -> None:
        tasks = list(self._tasks)
        for key, sockets in list(self.connections.items()):
            for websocket in list(sockets):
                self.disconnect(key, websocket, code=1001)
        await asyncio.gather(*tasks, return_exceptions=True)
