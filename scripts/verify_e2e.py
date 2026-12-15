"""Run with ``python -m scripts.verify_e2e`` while broker, API and simulator are running.

The simulator is a separate process (``python -m app.simulation.device --bus-id bus-1 --bus-id bus-2``).
"""

import asyncio
import json

import httpx
import websockets

from app.config import Settings
from app.simulation.route import MOCK_ROUTE, STEPS_PER_SEGMENT, interpolate_route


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


async def receive_trip(
    client: httpx.AsyncClient, bus_id: str = "bus-1"
) -> tuple[str, list[dict], list[dict]]:
    started = await client.post("/trips", json={"bus_id": bus_id})
    print(f"started a trip on {bus_id}; waiting for it to finish...", flush=True)
    started.raise_for_status()
    assert started.json()["bus_id"] == bus_id
    trip_id = started.json()["id"]
    ws_scheme = "wss" if client.base_url.scheme == "https" else "ws"
    ws_base_url = str(client.base_url.copy_with(scheme=ws_scheme)).rstrip("/")

    ana = await websockets.connect(
        f"{ws_base_url}/trips/{trip_id}/students/student-1/location"
        "?parent_token=ana-parent-token"
    )
    diego = await websockets.connect(
        f"{ws_base_url}/trips/{trip_id}/students/student-4/location"
        "?parent_token=diego-parent-token"
    )
    try:
        assert (await client.post("/trips", json={"bus_id": bus_id})).status_code == 409
        # A parent waiting at a later pickup legitimately receives no GPS yet.
        timeout = max(30, 1201 * Settings.from_env().simulation_interval_seconds + 30)
        ana_messages, diego_messages = await asyncio.wait_for(
            asyncio.gather(
                receive_student_events(ana, "student-1"),
                receive_student_events(diego, "student-4"),
            ),
            timeout=timeout,
        )
        return trip_id, ana_messages, diego_messages
    finally:
        await ana.close()
        await diego.close()


async def main() -> None:
    settings = Settings.from_env()
    expected = 1201 * settings.simulation_interval_seconds
    print(f"each trip takes about {expected:.0f}s at SIMULATION_INTERVAL_SECONDS="
          f"{settings.simulation_interval_seconds}; the simulator must use the same value", flush=True)
    route = interpolate_route(MOCK_ROUTE, STEPS_PER_SEGMENT)
    async with httpx.AsyncClient(
        base_url=str(settings.e2e_base_url),
        headers={"X-Admin-Token": settings.admin_token},
    ) as client:
        trip_ids = []
        for run_number in (1, 2):
            trip_id, ana_locations, diego_locations = await receive_trip(client)
            trip_ids.append(trip_id)
            assert ana_locations == route
            assert diego_locations == route[STEPS_PER_SEGMENT:]

            completed = (await client.get(f"/trips/{trip_id}")).json()
            assert completed["status"] == "COMPLETED"
            assert all(
                student["status"] == "DROPPED_OFF"
                for student in completed["students"].values()
            )
            print(f"run {run_number}: trip {trip_id} completed")

        assert trip_ids[0] != trip_ids[1]
        assert (await client.get(f"/trips/{trip_ids[0]}")).status_code == 200

        # Two buses drive at the same time without interfering with each other.
        runs = await asyncio.gather(
            receive_trip(client, "bus-1"), receive_trip(client, "bus-2")
        )
        assert runs[0][0] != runs[1][0]
        for trip_id, ana_locations, diego_locations in runs:
            assert ana_locations == route
            assert diego_locations == route[STEPS_PER_SEGMENT:]
            completed = (await client.get(f"/trips/{trip_id}")).json()
            assert completed["status"] == "COMPLETED"
        print(f"concurrent: trips {runs[0][0]} (bus-1) and {runs[1][0]} (bus-2) completed")


if __name__ == "__main__":
    asyncio.run(main())
