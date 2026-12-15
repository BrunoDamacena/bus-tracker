import asyncio

import pytest

from app.domain.events import location_event, status_event
from app.domain.status import StudentStatus
from app.infrastructure.websockets import WebSocketManager


class Socket:
    def __init__(self, fails=False):
        self.fails = fails
        self.messages = []
        self.closed = asyncio.Event()
        self.close_code = None

    async def accept(self):
        pass

    async def send_json(self, location):
        if self.fails:
            raise RuntimeError("Disconnected")
        self.messages.append(location)

    async def close(self, code=1000):
        self.close_code = code
        self.closed.set()



@pytest.mark.asyncio
async def test_disconnect_does_not_break_broadcast_or_cross_trip_boundary():
    manager = WebSocketManager()
    key = ("trip-1", "student-1")
    healthy, disconnected, other_trip = Socket(), Socket(), Socket()
    initial = status_event("student-1", StudentStatus.WAITING)
    await manager.connect(key, healthy, initial)
    await manager.connect(key, disconnected, initial)
    await manager.connect(("trip-2", "student-1"), other_trip, initial)
    await asyncio.wait_for(manager.connections[key][disconnected].queue.join(), 1)
    disconnected.fails = True
    location = {"lat": -19.9, "lon": -43.9}
    event = location_event("student-1", location)
    await manager.broadcast(key, event)
    await asyncio.wait_for(manager.connections[key][healthy].queue.join(), 1)
    await asyncio.wait_for(disconnected.closed.wait(), 1)
    assert healthy.messages == [initial, event]
    assert other_trip.messages == [initial]
    assert disconnected not in manager.connections[key]
    manager.disconnect(key, healthy)
    manager.disconnect(key, healthy)
    assert key not in manager.connections
    await manager.stop()


class StalledSocket(Socket):
    def __init__(self):
        super().__init__()
        self.sending = asyncio.Event()

    async def send_json(self, event):
        self.sending.set()
        await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_send_timeout_closes_only_stalled_socket():
    manager = WebSocketManager(send_timeout_seconds=0.05)
    key = ("trip", "student")
    slow, healthy = StalledSocket(), Socket()
    initial = status_event("student", StudentStatus.WAITING)
    try:
        await manager.connect(key, slow, initial)
        await manager.connect(key, healthy, initial)
        await asyncio.wait_for(slow.closed.wait(), 1)
        assert slow.close_code == 1013
        assert slow not in manager.connections[key]
        assert healthy.messages == [initial]
        assert not healthy.closed.is_set()
    finally:
        await manager.stop()
    assert not manager.connections
    assert not manager._tasks


@pytest.mark.asyncio
async def test_queue_overflow_disconnects_only_slow_client():
    manager = WebSocketManager(queue_size=2)
    key = ("trip", "student")
    slow, healthy = StalledSocket(), Socket()
    initial = status_event("student", StudentStatus.WAITING)
    try:
        await manager.connect(key, slow, initial)
        await manager.connect(key, healthy, initial)
        await asyncio.wait_for(slow.sending.wait(), 1)
        for _ in range(3):
            await manager.broadcast(key, initial)
            await asyncio.wait_for(manager.connections[key][healthy].queue.join(), 1)
        await asyncio.wait_for(slow.closed.wait(), 1)
        assert slow.close_code == 1013
        assert healthy.messages == [initial] * 4
        assert not healthy.closed.is_set()
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_overflow_before_sender_starts_still_closes_socket():
    manager = WebSocketManager(queue_size=1)
    socket = Socket()
    key = ("trip", "student")
    initial = status_event("student", StudentStatus.WAITING)
    await manager.connect(key, socket, initial)
    await manager.broadcast(key, initial)
    await asyncio.wait_for(socket.closed.wait(), 1)
    assert socket.close_code == 1013
    assert not manager.connections
    await manager.stop()


@pytest.mark.asyncio
async def test_fifo_preserves_status_and_location_order():
    manager = WebSocketManager()
    socket = Socket()
    key = ("trip", "student")
    events = [status_event("student", StudentStatus.WAITING),
              status_event("student", StudentStatus.ON_BUS),
              location_event("student", {"lat": -19.9, "lon": -43.9}),
              status_event("student", StudentStatus.DROPPED_OFF)]
    try:
        await manager.connect(key, socket, events[0])
        for event in events[1:]:
            await manager.broadcast(key, event)
        await asyncio.wait_for(manager.connections[key][socket].queue.join(), 1)
        assert socket.messages == events
        assert not socket.closed.is_set()
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_shutdown_bounds_stalled_close_and_cleans_up_tasks():
    class StalledCloseSocket(StalledSocket):
        async def close(self, code=1000):
            await asyncio.Event().wait()

    manager = WebSocketManager(send_timeout_seconds=0.05)
    socket = StalledCloseSocket()
    await manager.connect(("trip", "student"), socket,
                          status_event("student", StudentStatus.WAITING))
    await asyncio.wait_for(socket.sending.wait(), 1)
    await asyncio.wait_for(manager.stop(), 1)
    assert not manager.connections
    assert not manager._tasks
