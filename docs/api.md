# API reference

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

The trip runs on bus `bus-1` unless the body names another: `{"bus_id": "bus-2"}` (letters, digits, `_` and `-`, up to 64 characters). Buses can have one trip each at the same time. A simulated bus must be running for the trip to receive GPS (`python -m app.simulation.device`); otherwise the trip fails with `TELEMETRY_TIMEOUT`.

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

Each trip receives a new UUID. Trips are persisted to PostgreSQL (when `DATABASE_URL` is set) and remain queryable across restarts; without a database they live in memory until the process exits. A bus can drive only one trip at a time: starting a second trip on a bus that already has one returns `409 Conflict`, while other buses are unaffected.

## Telemetry identity and failures

Starting a trip publishes the assignment `{"trip_id": "<id>"}` (QoS 1) to `bus/{bus_id}/trip`. The bus reports on `bus/{bus_id}/location`; the bus ID comes from the topic, and a bus can only advance its own active trip. Messages require the active trip ID and a non-negative integer `sequence` (the zero-based interpolated mock-route index). Messages without these fields, from another trip, or from another bus are ignored:

```json
{"trip_id":"<returned-trip-id>","sequence":0,"lat":-19.9568,"lon":-43.9155}
```

Telemetry-processing errors or a lack of accepted GPS progress mark the trip `FAILED`. If the assignment cannot be published at all, `POST /trips` returns `503` and no trip is created. `GET /trips/{trip_id}` includes `failure_reason`: `TELEMETRY_PROCESSING_FAILED`, `TELEMETRY_TIMEOUT`, or `INTERRUPTED` (otherwise `null`). The bus is released, and another trip can start on it once MQTT is available. The failed trip retains its last location and student states: a tracking failure does not mean a child was dropped off.

Connected parents receive a failure event without GPS or other students' information:

```json
{"type":"trip_status","trip_id":"<returned-trip-id>","status":"FAILED","failure_reason":"TELEMETRY_TIMEOUT"}
```

Late connections to failed trips receive their student's current status followed by this failure event. Connections remain open. Normal completion still sends the final location and `DROPPED_OFF`; it does not add a `trip_status` event.

Newer sequences advance the trip even when intermediate messages are missing. Gaps are logged; duplicate, older and out-of-route sequences are ignored without refreshing the timeout. Coordinates no longer need to equal the predefined mock point exactly.

Crossing a pickup applies `ON_BUS` before broadcasting the received location, including for students sharing that stop. Receiving the final sequence (`1200` for the default route) broadcasts the final location, then sends `DROPPED_OFF` and completes the trip. Missing positions are never invented or replayed. If the final message never arrives, the telemetry timeout still fails the trip. Boarding based on sequence is a simulation rule, not proof of real-world boarding. HTTP and WebSocket location formats are unchanged.

Each WebSocket has its own bounded FIFO queue and sender task. State updates only enqueue events; network sends, handshakes and closes occur outside the trip-state lock. Initial status, boarding, locations and drop-off retain their order. Late failure snapshots use the same queue.

A full queue or failed/timed-out send disconnects only that client (close code `1013` when the close handshake can be delivered). Other clients and telemetry processing continue. Reconnect to obtain current status and future eligible GPS updates; there is no replay of missed events. Normal drop-off does not close the connection. Sender tasks are cleaned up on disconnect and application shutdown.

There is no automatic trip *resumption* across restarts: active-trip tracking lives in the API process, so a trip that was `IN_PROGRESS` when the process died can never progress. On startup such trips are marked `FAILED` with `failure_reason` `INTERRUPTED` (and parents who reconnect see the failure event). Completed and failed history is served from the database. The incoming telemetry queue remains in memory without backpressure limits; per-client delivery queues are bounded.

## Endpoints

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

Using Ana's token for another student returns `403 Forbidden`. Trip-wide state and controls use the separate `demo-admin-token`, so parent credentials cannot bypass the student-specific location window. These are deliberately simple demo credentials, not production authentication. Parent tokens are stored only as SHA-256 digests and compared in constant time.
