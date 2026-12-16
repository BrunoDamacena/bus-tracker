"""Run with ``python -m scripts.verify_e2e`` while broker, API and simulator are running.

The simulator is a separate process (``python -m app.simulation.device --bus-id bus-1 --bus-id bus-2``)
and the demo catalog must be loaded (``python -m app.seed``, or run the API without a database).
Expected GPS fixes are derived from what the API serves at ``/routes/{id}``, not from constants.
"""

import asyncio
import json

import httpx
import websockets

from app.config import Settings
from app.domain.buses import STEPS_PER_SEGMENT, route_length
from app.simulation.route import interpolate_route

# (bus, route, [(student, parent token)]): the first student boards at the first stop.
FLEET = {
    "bus-1": ("route-1", [("student-1", "ana-parent-token"), ("student-4", "diego-parent-token")]),
    "bus-2": ("route-2", [("student-11", "lara-parent-token"), ("student-13", "nina-parent-token")]),
}


async def receive_student_events(websocket, student_id: str) -> list[dict]:
    statuses = []
    locations = []
    while True:
        event = json.loads(await websocket.recv())
        assert event["student_id"] == student_id
        if event["type"] == "student_status":
            statuses.append(event["status"])
            if event["status"] == "DROPPED_OFF":
                assert statuses == ["WAITING", "ON_BUS", "DROPPED_OFF"]
                return locations
        else:
            assert event["type"] == "location"
            assert statuses and statuses[-1] == "ON_BUS"
            locations.append(event["location"])


async def expected_route(client: httpx.AsyncClient, route_id: str) -> list[dict]:
    stops = (await client.get(f"/routes/{route_id}")).raise_for_status().json()["stops"]
    return interpolate_route(
        [{"lat": stop["lat"], "lon": stop["lon"]} for stop in stops], STEPS_PER_SEGMENT
    )


async def receive_trip(client: httpx.AsyncClient, bus_id: str) -> str:
    route_id, students = FLEET[bus_id]
    route = await expected_route(client, route_id)
    started = await client.post("/trips", json={"bus_id": bus_id})
    started.raise_for_status()
    assert started.json()["bus_id"] == bus_id and started.json()["route_id"] == route_id
    print(f"started a trip on {bus_id} ({route_id}); waiting for it to finish...", flush=True)
    trip_id = started.json()["id"]
    ws_scheme = "wss" if client.base_url.scheme == "https" else "ws"
    ws_base_url = str(client.base_url.copy_with(scheme=ws_scheme)).rstrip("/")

    sockets = []
    pickups = []
    try:
        for student_id, token in students:
            student = (await client.get(f"/students/{student_id}")).raise_for_status().json()
            pickups.append(student["pickup_stop"])
            sockets.append(await websockets.connect(
                f"{ws_base_url}/trips/{trip_id}/students/{student_id}/location?parent_token={token}"
            ))
        # The bus is busy, and so is its route.
        assert (await client.post("/trips", json={"bus_id": bus_id})).status_code == 409
        timeout = max(30, len(route) * Settings.from_env().simulation_interval_seconds + 30)
        received = await asyncio.wait_for(
            asyncio.gather(*(
                receive_student_events(socket, student_id)
                for socket, (student_id, _) in zip(sockets, students, strict=True)
            )),
            timeout=timeout,
        )
        # Each parent receives exactly the fixes from their own pickup stop onward.
        for locations, pickup in zip(received, pickups, strict=True):
            assert locations == route[pickup * STEPS_PER_SEGMENT:]
        assert pickups[0] == 0 and pickups[1] > 0  # one early and one late boarder
    finally:
        for socket in sockets:
            await socket.close()
    return trip_id


async def main() -> None:
    settings = Settings.from_env()
    print(f"each trip takes about {route_length(5) * settings.simulation_interval_seconds:.0f}s at "
          f"SIMULATION_INTERVAL_SECONDS={settings.simulation_interval_seconds}; "
          "the simulator must use the same value", flush=True)
    async with httpx.AsyncClient(
        base_url=str(settings.e2e_base_url),
        headers={"X-Admin-Token": settings.admin_token},
    ) as client:
        trip_ids = []
        for run_number in (1, 2):
            trip_id = await receive_trip(client, "bus-1")
            trip_ids.append(trip_id)
            completed = (await client.get(f"/trips/{trip_id}")).json()
            assert completed["status"] == "COMPLETED"
            assert all(s["status"] == "DROPPED_OFF" for s in completed["students"].values())
            print(f"run {run_number}: trip {trip_id} completed")

        assert trip_ids[0] != trip_ids[1]
        assert (await client.get(f"/trips/{trip_ids[0]}")).status_code == 200

        # Two buses on their own routes drive at the same time without interfering.
        concurrent = await asyncio.gather(*(receive_trip(client, bus) for bus in FLEET))
        for trip_id in concurrent:
            assert (await client.get(f"/trips/{trip_id}")).json()["status"] == "COMPLETED"
        print(f"concurrent: trips {concurrent[0]} (bus-1) and {concurrent[1]} (bus-2) completed")


if __name__ == "__main__":
    asyncio.run(main())
