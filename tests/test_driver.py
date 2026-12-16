import pytest

from app.simulation.driver import BusSlot, Driver, next_action


@pytest.mark.parametrize(("status", "idle_since", "now", "expected"), [
    (None, None, 100.0, "start"),              # never driven
    ("IN_PROGRESS", None, 100.0, "wait"),      # on the road
    ("COMPLETED", None, 100.0, "wait"),        # just ended: the pause starts now
    ("COMPLETED", 100.0, 130.0, "wait"),       # still pausing
    ("COMPLETED", 100.0, 160.0, "start"),      # pause over
    ("FAILED", 100.0, 200.0, "start"),         # failures are retried like completions
])
def test_next_action(status, idle_since, now, expected) -> None:
    assert next_action(status, idle_since, now, pause=60) == expected


class FakeApi(Driver):
    """The driver with its HTTP replaced by a scripted trip lifecycle."""

    def __init__(self) -> None:
        super().__init__("http://api", "admin", ["bus-1"], pause=60)
        self.status = "IN_PROGRESS"
        self.started = 0
        self.post_result = 201

    def _request(self, method, path, body=None):
        if method == "POST":
            self.started += 1 if self.post_result == 201 else 0
            return self.post_result, {"id": f"trip-{self.started}"}
        return 200, {"status": self.status}


def test_the_driver_runs_a_bus_through_trip_pause_and_next_trip() -> None:
    driver = FakeApi()

    driver.tick(0)                       # idle bus: first trip
    assert driver.started == 1
    driver.tick(10)                      # still driving
    assert driver.started == 1
    driver.status = "COMPLETED"
    driver.tick(20)                      # ended: the pause begins
    driver.tick(70)                      # 50 s into the pause
    assert driver.started == 1
    driver.tick(80)                      # pause over
    assert driver.started == 2
    assert driver.slots[0].trip_id == "trip-2" and driver.slots[0].idle_since is None


def test_a_refused_start_is_retried_not_recorded() -> None:
    driver = FakeApi()
    driver.post_result = 409             # someone else started the trip

    driver.tick(0)
    driver.tick(2)

    assert driver.slots == [BusSlot("bus-1")]
