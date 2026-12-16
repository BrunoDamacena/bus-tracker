"""Run with ``python -m scripts.verify_e2e`` while broker, API and simulator are running.

The simulator is a separate process (``python -m app.simulation.device --bus-id bus-1 --bus-id bus-2``)
and the demo catalog must be loaded (``python -m app.seed``, or run the API without a database).
Expected GPS fixes are derived from what the API serves at ``/routes/{id}``, not from constants.
"""

import asyncio
import json
import ssl

import httpx
import websockets

from app.config import Settings
from app.domain.buses import STEPS_PER_SEGMENT
from app.domain.geo import first_fix_within
from app.seed import DEMO_PASSWORD
from app.simulation.route import interpolate_route

DEMO_SEGMENTS = 4  # route-1 has five stops; used only for the printed duration estimate

# bus -> (route, [(student, guardian email)]): the first student boards at the first stop.
FLEET = {
    "bus-1": ("route-1", [("student-1", "maria@example.com"), ("student-4", "carlos@example.com")]),
    "bus-2": ("route-2", [("student-11", "fernanda@example.com"), ("student-13", "tiago@example.com")]),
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


async def expected_route(client: httpx.AsyncClient, route_id: str) -> tuple[list[dict], list[dict]]:
    """The stops the API serves and the GPS fixes a simulated device samples along them."""
    served = (await client.get(f"/routes/{route_id}")).raise_for_status().json()["stops"]
    stops = [{"lat": stop["lat"], "lon": stop["lon"]} for stop in served]
    return stops, interpolate_route(stops, STEPS_PER_SEGMENT)


async def receive_trip(
    client: httpx.AsyncClient, parents: httpx.AsyncClient, tls: ssl.SSLContext | None, bus_id: str
) -> str:
    """``client`` is the admin API; ``parents`` is what the public reaches (TLS in a deployment)."""
    route_id, students = FLEET[bus_id]
    stops, route = await expected_route(client, route_id)
    started = await client.post("/trips", json={"bus_id": bus_id})
    started.raise_for_status()
    assert started.json()["bus_id"] == bus_id and started.json()["route_id"] == route_id
    print(f"started a trip on {bus_id} ({route_id}); waiting for it to finish...", flush=True)
    trip_id = started.json()["id"]
    secure = parents.base_url.scheme == "https"
    ws_base_url = str(parents.base_url.copy_with(scheme="wss" if secure else "ws")).rstrip("/")

    sockets = []
    pickups = []
    try:
        for student_id, email in students:
            student = (await client.get(f"/students/{student_id}")).raise_for_status().json()
            pickups.append(student["pickup_stop"])
            # A parent signs in, then follows their child with the bearer token (browsers pass
            # it as a query parameter, since they cannot set WebSocket headers).
            login = await parents.post("/auth/login", json={"email": email, "password": DEMO_PASSWORD})
            login.raise_for_status()
            token = login.json()["access_token"]
            children = (await parents.get("/me/students", headers={"Authorization": f"Bearer {token}"}))
            assert any(c["id"] == student_id and c["active_trip_id"] == trip_id for c in children.json())
            sockets.append(await websockets.connect(
                f"{ws_base_url}/trips/{trip_id}/students/{student_id}/location?access_token={token}",
                ssl=tls if secure else None,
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
        # Each parent receives the fixes from the first one inside their pickup stop's geofence
        # up to the first one inside the school's: arriving there completes the trip.
        arrival = first_fix_within(route, stops[-1])
        assert arrival is not None
        for locations, pickup in zip(received, pickups, strict=True):
            boarded = first_fix_within(route, stops[pickup])
            assert boarded is not None
            assert locations == route[boarded:arrival + 1]
        assert pickups[0] == 0 and pickups[1] > 0  # one early and one late boarder
    finally:
        for socket in sockets:
            await socket.close()
    return trip_id


async def main() -> None:
    settings = Settings.from_env()
    print(f"each trip takes about {DEMO_SEGMENTS * STEPS_PER_SEGMENT * settings.simulation_interval_seconds:.0f}s at "
          f"SIMULATION_INTERVAL_SECONDS={settings.simulation_interval_seconds}; "
          "the simulator must use the same value", flush=True)
    public_url = str(settings.e2e_public_url or settings.e2e_base_url)
    tls = ssl.create_default_context(cafile=settings.e2e_ca_cert) if settings.e2e_ca_cert else None
    async with httpx.AsyncClient(
        base_url=str(settings.e2e_base_url),
        headers={"X-Admin-Token": settings.admin_token},
    ) as client, httpx.AsyncClient(
        base_url=public_url, verify=tls if tls is not None else True,
    ) as parents:
        trip_ids = []
        for run_number in (1, 2):
            trip_id = await receive_trip(client, parents, tls, "bus-1")
            trip_ids.append(trip_id)
            completed = (await client.get(f"/trips/{trip_id}")).json()
            assert completed["status"] == "COMPLETED"
            assert all(s["status"] == "DROPPED_OFF" for s in completed["students"].values())
            print(f"run {run_number}: trip {trip_id} completed")

        assert trip_ids[0] != trip_ids[1]
        assert (await client.get(f"/trips/{trip_ids[0]}")).status_code == 200

        # Two buses on their own routes drive at the same time without interfering.
        concurrent = await asyncio.gather(*(receive_trip(client, parents, tls, bus) for bus in FLEET))
        for trip_id in concurrent:
            assert (await client.get(f"/trips/{trip_id}")).json()["status"] == "COMPLETED"
        print(f"concurrent: trips {concurrent[0]} (bus-1) and {concurrent[1]} (bus-2) completed")


if __name__ == "__main__":
    asyncio.run(main())
