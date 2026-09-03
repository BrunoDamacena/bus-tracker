import pytest

from app.websockets.manager import WebSocketManager
from app.entities.events import location_event, status_event
from app.entities.status import StudentStatus


class Socket:
    def __init__(self, fails=False):
        self.fails = fails
        self.messages = []

    async def accept(self):
        pass

    async def send_json(self, location):
        if self.fails:
            raise RuntimeError("Disconnected")
        self.messages.append(location)



@pytest.mark.asyncio
async def test_disconnect_does_not_break_broadcast_or_cross_trip_boundary():
    manager = WebSocketManager()
    key = ("trip-1", "student-1")
    healthy, disconnected, other_trip = Socket(), Socket(), Socket()
    initial = status_event("student-1", StudentStatus.WAITING)
    await manager.connect(key, healthy, initial)
    await manager.connect(key, disconnected, initial)
    await manager.connect(("trip-2", "student-1"), other_trip, initial)
    disconnected.fails = True
    location = {"lat": -19.9, "lon": -43.9}
    event = location_event("student-1", location)
    await manager.broadcast(key, event)
    assert healthy.messages == [initial, event]
    assert other_trip.messages == [initial]
    assert disconnected not in manager.connections[key]
    manager.disconnect(key, healthy)
    manager.disconnect(key, healthy)
    assert key not in manager.connections
