# School Bus Live Tracking MVP

A small backend that demonstrates real-time school bus tracking through the complete flow:

```text
Mock bus → MQTT → FastAPI → WebSocket client
```

The mock bus follows an interpolated route through Belo Horizonte, publishes GPS coordinates to Eclipse Mosquitto approximately once per second, and completes the trip after 1201 locations (about 20 minutes). I chose 5 locations in the city, and interpolated coordinates between them to simulate a bus that sends GPS data constantly. FastAPI keeps one trip and multiple students in memory. Each parent receives the bus location only while their own student is on board.

## Requirements

- Python 3.10+
- Docker with Docker Compose

## Run locally

Create a virtual environment and install the dependencies:

```bash
python -m venv .venv
```

On Windows:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

On macOS or Linux:

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

Start Mosquitto:

```bash
docker compose up -d
```

Start the API in another terminal:

```bash
uvicorn app.main:app --reload
```

The API is available at `http://localhost:8000`; interactive documentation is at `http://localhost:8000/docs`.

## Environment configuration

Copy `.env.example` to `.env` and adjust as needed. The application and E2E verifier load it automatically; shell environment variables take precedence. Restart the API after changing settings.

| Variable | Default | Purpose |
| --- | --- | --- |
| `MQTT_HOST` | `localhost` | Broker hostname |
| `MQTT_PORT` | `1883` | Broker port (does not change Docker's published port) |
| `ADMIN_TOKEN` | `demo-admin-token` | Token used by admin HTTP endpoints and the verifier |
| `SIMULATION_INTERVAL_SECONDS` | `1` | Normal interval between GPS updates |
| `E2E_BASE_URL` | `http://127.0.0.1:8000` | API URL used by the verifier, not Uvicorn's bind address |

`.env` is ignored by Git. Use your configured admin token instead of the demo token in the examples below.

## Use the API

The default demo has ten students distributed across the four pickup waypoints. Students at the same stop board together:

| Student | Pickup | Parent token | Locations received |
| --- | ---: | --- | ---: |
| Ana (`student-1`) | Waypoint 0 | `ana-parent-token` | 1201 |
| Bruno (`student-2`) | Waypoint 0 | `bruno-parent-token` | 1201 |
| Carla (`student-3`) | Waypoint 0 | `carla-parent-token` | 1201 |
| Diego (`student-4`) | Waypoint 1 | `diego-parent-token` | 901 |
| Elisa (`student-5`) | Waypoint 1 | `elisa-parent-token` | 901 |
| Felipe (`student-6`) | Waypoint 2 | `felipe-parent-token` | 601 |
| Gabriela (`student-7`) | Waypoint 2 | `gabriela-parent-token` | 601 |
| Hugo (`student-8`) | Waypoint 2 | `hugo-parent-token` | 601 |
| Isabela (`student-9`) | Waypoint 3 | `isabela-parent-token` | 301 |
| Joao (`student-10`) | Waypoint 3 | `joao-parent-token` | 301 |

Create a trip and copy the returned `id`:

```bash
curl -X POST -H "X-Admin-Token: demo-admin-token" \
  http://localhost:8000/trips
```

Connect the parent using that ID during the one-second startup window:

```text
ws://localhost:8000/trips/{trip_id}/students/student-1/location?parent_token=ana-parent-token
```

Inspect the trip at any time, including after completion:

```bash
curl -H "X-Admin-Token: demo-admin-token" \
  http://localhost:8000/trips/{trip_id}
```

`POST /trips` also accepts a custom roster. Pickup waypoint indexes may range from `0` through `3`, and multiple students may use the same waypoint:

```bash
curl -X POST -H "Content-Type: application/json" \
  -H "X-Admin-Token: demo-admin-token" \
  -d '{"students":[{"id":"student-a","name":"Marina","parent_token":"marina-token","pickup_waypoint_index":1},{"id":"student-b","name":"Rafael","parent_token":"rafael-token","pickup_waypoint_index":1}]}' \
  http://localhost:8000/trips
```

Omitting the body uses the ten-student default roster. The school is the final waypoint and is automatically used as every student's drop-off.

The WebSocket sends the student's current status immediately on connection, including when connecting late:

```json
{"type": "student_status", "student_id": "student-1", "status": "WAITING"}
```

At pickup, an `ON_BUS` status event is sent before the first visible GPS event. Location events are wrapped in an envelope:

```json
{"type": "location", "student_id": "student-1", "location": {"lat": -19.9568, "lon": -43.9155}}
```

After the final drop-off location, the client receives:

```json
{"type": "student_status", "student_id": "student-1", "status": "DROPPED_OFF"}
```

Clients should dispatch on `type`. Status events contain no GPS data; location events are sent only while the student is on board. HTTP status fields still serialize as strings, backed internally by `StudentStatus` and `TripStatus` enums.

After roughly 20 minutes, `GET /trips/{trip_id}` reports `COMPLETED`, and all students are `DROPPED_OFF`. Start another trip immediately without resetting:

```bash
curl -X POST -H "X-Admin-Token: demo-admin-token" http://localhost:8000/trips
```

Each trip receives a new UUID. Completed trips remain queryable in memory until the application restarts. Because the demo has one bus and one MQTT topic, overlapping active trips return `409 Conflict`.

### Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/trips` | Create and start a trip (`X-Admin-Token` required) |
| `GET` | `/trips/{trip_id}` | Read a current or completed trip (`X-Admin-Token` required) |
| `GET` | `/trips/{trip_id}/students/{student_id}` | Read one student using `X-Parent-Token` |
| WebSocket | `/trips/{trip_id}/students/{student_id}/location` | Receive that student's authorized location window |

For example, Ana's parent can read her state with:

```bash
curl -H "X-Parent-Token: ana-parent-token" \
  http://localhost:8000/trips/{trip_id}/students/student-1
```

Using Ana's token for Lucas returns `403 Forbidden`. Trip-wide state and controls use the separate `demo-admin-token`, so parent credentials cannot bypass the student-specific location window. These tokens are deliberately simple in-memory demo credentials, not production authentication.

## Code organization

```text
app/
├── main.py                 # Application factory and lifecycle wiring
├── api/
│   ├── routes.py           # HTTP/WebSocket routes and HTTP error mapping
│   └── schemas.py          # Request validation
├── core/
│   └── config.py           # Environment settings and MQTT topic
├── entities/
│   ├── models.py           # Trip, student, and location state types
│   ├── status.py           # StudentStatus and TripStatus enums
│   └── events.py           # Typed WebSocket events
├── mocks/
│   ├── route.py            # Belo Horizonte route and simulator
│   └── students.py         # Demo roster and student construction
├── mqtt/
│   └── client.py           # MQTT transport and asyncio bridge
├── services/
│   └── trips.py            # In-memory trip lifecycle
└── websockets/
    └── manager.py          # Trip/student-scoped connections
```

Each subpackage includes an `__init__.py`. The startup command remains `uvicorn app.main:app`.

## Test

Run the automated tests:

```bash
pytest -q
```

For a fast MQTT and WebSocket check, copy `.env.e2e.example` to `.env.e2e`. This file contains `SIMULATION_INTERVAL_SECONDS=0.01`; your normal `.env` keeps its usual interval.

Keep Mosquitto running and start the API with the E2E environment file (same command on Windows, macOS, and Linux):

```bash
uvicorn app.main:app --env-file .env.e2e
```

Then run in another terminal:

```bash
python -m scripts.verify_e2e
```

The E2E file overrides only the API's publish interval. Other settings still come from `.env` or the shell, so the verifier uses the same admin token and URL as usual. An existing shell `SIMULATION_INTERVAL_SECONDS` takes precedence over both files; unset it if necessary.

The route, one-second startup window, MQTT flow, and authorization are unchanged. The script runs two complete trips without resetting and verifies unique IDs, retained history, separate parent location windows, lifecycle transitions, and overlapping-trip protection.

To return to normal speed, stop the API and restart without `--env-file .env.e2e`. Both local environment files are Git-ignored; their example files are tracked.

## AI Usage Disclaimer

I have used LLM tools (Claude Code running [deepseek-r1:8b](https://ollama.com/library/deepseek-r1:8b)) to assist with documentation, unit and e2e tests, and Mosquitto implementation. All of the AI-assisted changes were checked through the unit tests and local MQTT-to-WebSocket end-to-end runs.
