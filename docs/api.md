# API reference

## The catalog

Trips run on what the catalog describes: **buses**, **routes** (ordered stops; the last stop is the school and every student's drop-off) and **students** (each assigned to a route and a pickup stop, with a parent token). Load the demo data with `python -m app.seed` (the compose stack does this for you); without a database the API starts with it already loaded.

The demo has two buses, each with its own route:

| Bus | Route | Stops | Students |
| --- | --- | ---: | --- |
| `bus-1` | `route-1` Centro-Sul | 5 | Ana, Bruno, Carla (stop 0); Diego, Elisa (1); Felipe, Gabriela, Hugo (2); Isabela, Joao (3) |
| `bus-2` | `route-2` Pampulha | 4 | Lara, Miguel (stop 0); Nina (1); Otavio (2) |

Demo parent tokens are `<first-name>-parent-token` (Ana is `student-1` / `ana-parent-token`, Diego `student-4` / `diego-parent-token`, Lara `student-11` / `lara-parent-token`). A student receives locations from the first fix inside their pickup stop's geofence until the first fix inside the school's geofence (see [boarding rules](#boarding-and-drop-off)).

### Managing the catalog

All catalog endpoints need `X-Admin-Token`. IDs use letters, digits, `_` and `-` (up to 64 characters). There is no update: delete and recreate.

```bash
curl -X POST -H "X-Admin-Token: demo-admin-token" -H "Content-Type: application/json" \
  -d '{"id":"route-3","name":"Savassi","stops":[{"name":"A","lat":-19.93,"lon":-43.93},{"name":"School","lat":-19.92,"lon":-43.93}]}' \
  http://localhost:8000/routes
curl -X POST -H "X-Admin-Token: demo-admin-token" -H "Content-Type: application/json" \
  -d '{"id":"bus-3","name":"Bus 3","route_id":"route-3"}' http://localhost:8000/buses
curl -X POST -H "X-Admin-Token: demo-admin-token" -H "Content-Type: application/json" \
  -d '{"id":"student-20","name":"Marina","route_id":"route-3","pickup_stop":0,"parent_token":"marina-token"}' \
  http://localhost:8000/students
```

`GET` on the collection or on `/{id}` reads them; `DELETE /{id}` returns `204`. The `parent_token` is write-only: only its SHA-256 digest is stored and it is never returned.

| Status | When |
| --- | --- |
| `404` | Unknown ID |
| `409` | ID already exists; deleting a route that still has students or is a bus's route; deleting a bus or route that has a trip in progress |
| `422` | Fewer than two stops, any two stops within 100 m of each other (their 50 m geofences would overlap), coordinates out of range, unknown `route_id`, `pickup_stop` outside `0..stops-2` (the last stop is the school), unsafe ID |

Trips **snapshot** the catalog when they start. Editing or deleting students, buses or routes never changes a trip that is running or already finished; the next trip sees the edits.

## Trips

Create a trip and copy the returned `id`:

```bash
curl -X POST -H "X-Admin-Token: demo-admin-token" \
  http://localhost:8000/trips
```

The trip runs on bus `bus-1` and that bus's route unless the body says otherwise: `{"bus_id": "bus-2"}`, optionally with a `route_id` to drive a different route. The roster is every student assigned to the route. Buses can drive at the same time, but a bus and a route can each have only one trip in progress (`409` otherwise), so a child can never be on two trips. A simulated bus must be running for the trip to receive GPS (`python -m app.simulation.device`); otherwise the trip fails with `TELEMETRY_TIMEOUT`.

Connect the parent using that ID during the one-second startup window:

```text
ws://localhost:8000/trips/{trip_id}/students/student-1/location?parent_token=ana-parent-token
```

Inspect the trip at any time, including after completion:

```bash
curl -H "X-Admin-Token: demo-admin-token" \
  http://localhost:8000/trips/{trip_id}
```

The school is the route's last stop and is every student's drop-off. An unknown bus or route returns `404`; a bus with no default route and no `route_id`, or a route with no students, returns `422`.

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

Each trip receives a new UUID. Trips are persisted to PostgreSQL (when `DATABASE_URL` is set) and remain queryable across restarts; without a database they live in memory until the process exits. A bus can drive only one trip at a time: starting a second trip on a bus that already has one returns `409 Conflict`, while other buses are unaffected.

## Telemetry identity and failures

Starting a trip publishes the assignment to `bus/{bus_id}/trip` (QoS 1): `{"trip_id": "<id>", "stops": [{"lat": ..., "lon": ...}, ...], "steps_per_segment": 300}`. The bus samples `steps_per_segment` fixes between consecutive stops, so any route can be driven. The bus reports on `bus/{bus_id}/location`; the bus ID comes from the topic, and a bus can only advance its own active trip. Messages require the active trip ID and an integer `sequence` that only orders the trip's fixes (a real device needs no knowledge of the route length). Messages without these fields, from another trip, or from another bus are ignored:

```json
{"trip_id":"<returned-trip-id>","sequence":0,"lat":-19.9568,"lon":-43.9155}
```

Telemetry-processing errors or a lack of accepted GPS progress mark the trip `FAILED`. If the assignment cannot be published at all, `POST /trips` returns `503` and no trip is created. `GET /trips/{trip_id}` includes `failure_reason`: `TELEMETRY_PROCESSING_FAILED`, `TELEMETRY_TIMEOUT`, or `INTERRUPTED` (otherwise `null`). The bus is released, and another trip can start on it once MQTT is available. The failed trip retains its last location and student states: a tracking failure does not mean a child was dropped off.

Connected parents receive a failure event without GPS or other students' information:

```json
{"type":"trip_status","trip_id":"<returned-trip-id>","status":"FAILED","failure_reason":"TELEMETRY_TIMEOUT"}
```

Late connections to failed trips receive their student's current status followed by this failure event. Connections remain open. Normal completion still sends the final location and `DROPPED_OFF`; it does not add a `trip_status` event.

Newer sequences are accepted even when intermediate messages are missing. Gaps are logged; duplicate and older sequences are ignored without refreshing the timeout.

### Boarding and drop-off

Position, not the sequence, decides what happens. Every stop has a 50 m geofence (`GEOFENCE_RADIUS_M`, a fixed domain rule). The trip keeps a cursor over the route's stops:

- A fix inside the geofence of stop `j` (at or after the cursor) reaches stop `j`. Every `WAITING` student whose pickup stop is `j` or earlier boards: `ON_BUS` is applied before that same fix is broadcast. Students at stops the bus never reported near still board, at the next fence it does reach.
- Every student on board receives each fix, wherever it is. A fix outside every geofence changes nobody's status.
- The first fix inside the last stop's (the school's) geofence broadcasts the location, sends `DROPPED_OFF` to everyone on board and completes the trip. Later fixes are ignored.
- The cursor only moves forward, so GPS jitter around a fence never boards or drops a student twice.
- Missing positions are never invented or replayed. If the bus never reaches the school, the telemetry timeout fails the trip. HTTP and WebSocket location formats are unchanged.

`pickup_stop` and `dropoff_stop` on a trip's students are stop indexes (they were route sample indexes, `300` per stop, before this change). Known limit: a route that passes through the school's fence before its end would complete early, so routes should not loop back past the school.

Each WebSocket has its own bounded FIFO queue and sender task. State updates only enqueue events; network sends, handshakes and closes occur outside the trip-state lock. Initial status, boarding, locations and drop-off retain their order. Late failure snapshots use the same queue.

A full queue or failed/timed-out send disconnects only that client (close code `1013` when the close handshake can be delivered). Other clients and telemetry processing continue. Reconnect to obtain current status and future eligible GPS updates; there is no replay of missed events. Normal drop-off does not close the connection. Sender tasks are cleaned up on disconnect and application shutdown.

There is no automatic trip *resumption* across restarts: active-trip tracking lives in the API process, so a trip that was `IN_PROGRESS` when the process died can never progress. On startup such trips are marked `FAILED` with `failure_reason` `INTERRUPTED` (and parents who reconnect see the failure event). Completed and failed history is served from the database. The incoming telemetry queue remains in memory without backpressure limits; per-client delivery queues are bounded.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/trips` | Create and start a trip on a bus and route (`X-Admin-Token` required) |
| `POST`/`GET`/`DELETE` | `/buses`, `/routes`, `/students` (+ `/{id}`) | Manage the catalog (`X-Admin-Token` required) |
| `GET` | `/trips/{trip_id}` | Read a current or completed trip (`X-Admin-Token` required) |
| `GET` | `/trips/{trip_id}/students/{student_id}` | Read one student using `X-Parent-Token` |
| WebSocket | `/trips/{trip_id}/students/{student_id}/location` | Receive that student's authorized location window |

For example, Ana's parent can read her state with:

```bash
curl -H "X-Parent-Token: ana-parent-token" \
  http://localhost:8000/trips/{trip_id}/students/student-1
```

Using Ana's token for another student returns `403 Forbidden`. Trip-wide state and controls use the separate `demo-admin-token`, so parent credentials cannot bypass the student-specific location window. These are deliberately simple demo credentials, not production authentication. Parent tokens are stored only as SHA-256 digests and compared in constant time.
