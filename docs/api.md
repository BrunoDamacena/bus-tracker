# API reference

## The catalog

Trips run on what the catalog describes: **buses**, **routes** (ordered stops; the last stop is the school and every student's drop-off) and **students** (each assigned to a route and a pickup stop) and **guardians** (parent accounts linked to the students they may follow). Load the demo data with `python -m app.seed` (the compose stack does this for you); without a database the API starts with it already loaded.

The demo has four buses on real streets in three cities, each with its own route and GPS track:

| Bus | Route | Stops | Students |
| --- | --- | ---: | --- |
| `bus-1` | `route-1` Belo Horizonte, Centro-Sul | 9 | Ana, Bruno, Carla (stop 0); Diego (1); Elisa (2); Felipe (3); Gabriela (4); Hugo (5); Isabela (6); Joao (7) |
| `bus-2` | `route-2` Belo Horizonte, Pampulha | 4 | Lara, Miguel (stop 0); Nina (1); Otavio (2) |
| `bus-3` | `route-3` São Paulo, Pinheiros to Vila Mariana | 5 | Pedro (0); Rafaela (1); Samuel (2); Tais (3) |
| `bus-4` | `route-4` Rio de Janeiro, Leblon to Flamengo | 5 | Ursula (0); Vitor (1); Yasmin (2); Caio (3) |

The demo also has twelve guardians, all with the password `demo-password` (demo data only): `maria@example.com` follows Ana and Bruno (siblings), `carlos@example.com` follows Carla and Diego, `paula@example.com` follows Diego and Elisa (Diego has two guardians), `fernanda@example.com` follows Lara and Miguel, `tiago@example.com` follows Nina, `sofia@example.com` (São Paulo) follows Pedro and Rafaela, `beatriz@example.com` (Rio) follows Ursula and Vitor, and so on (see `app/seed.py`).

A student receives locations from the first fix inside their pickup stop's geofence until the first fix inside the school's geofence (see [boarding rules](#boarding-and-drop-off)).

### Managing the catalog

All catalog endpoints need `X-Admin-Token`. IDs use letters, digits, `_` and `-` (up to 64 characters). There is no update: delete and recreate.

```bash
curl -X POST -H "X-Admin-Token: demo-admin-token" -H "Content-Type: application/json" \
  -d '{"id":"route-9","name":"Savassi","stops":[{"name":"A","lat":-19.93,"lon":-43.93},{"name":"School","lat":-19.92,"lon":-43.93}]}' \
  http://localhost:8000/routes
curl -X POST -H "X-Admin-Token: demo-admin-token" -H "Content-Type: application/json" \
  -d '{"id":"bus-9","name":"Bus 9","route_id":"route-9"}' http://localhost:8000/buses
curl -X POST -H "X-Admin-Token: demo-admin-token" -H "Content-Type: application/json" \
  -d '{"id":"student-50","name":"Marina","route_id":"route-9","pickup_stop":0}' \
  http://localhost:8000/students
curl -X POST -H "X-Admin-Token: demo-admin-token" -H "Content-Type: application/json" \
  -d '{"id":"guardian-50","name":"Marina'"'"'s mom","email":"mom@example.com","password":"a-long-password","student_ids":["student-50"]}' \
  http://localhost:8000/guardians
```

`GET` on the collection or on `/{id}` reads them; `DELETE /{id}` returns `204`. A guardian's `password` is write-only: only its scrypt hash is stored and neither is ever returned. Emails are stored lowercase and must be unique. `PUT /guardians/{id}/students/{student_id}` links a student and `DELETE` on the same path unlinks one. Deleting a student unlinks it from every guardian.

| Status | When |
| --- | --- |
| `404` | Unknown ID |
| `409` | ID or guardian email already exists; deleting a route that still has students or is a bus's route; deleting a bus or route that has a trip in progress |
| `422` | Fewer than two stops, any two stops within 100 m of each other (their 50 m geofences would overlap), coordinates out of range, unknown `route_id` or student in a guardian's `student_ids`, a password under 8 or over 128 characters, an invalid email, `pickup_stop` outside `0..stops-2` (the last stop is the school), unsafe ID |

Trips **snapshot** the catalog when they start. Editing or deleting students, buses or routes never changes a trip that is running or already finished; the next trip sees the edits.

## Trips

Create a trip and copy the returned `id`:

```bash
curl -X POST -H "X-Admin-Token: demo-admin-token" \
  http://localhost:8000/trips
```

The trip runs on bus `bus-1` and that bus's route unless the body says otherwise: `{"bus_id": "bus-2"}`, optionally with a `route_id` to drive a different route. The roster is every student assigned to the route. Buses can drive at the same time, but a bus and a route can each have only one trip in progress (`409` otherwise), so a child can never be on two trips. A simulated bus must be running for the trip to receive GPS (`python -m app.simulation.device`); otherwise the trip fails with `TELEMETRY_TIMEOUT`.

Parents sign in (see [Parent authentication](#parent-authentication)) and then follow their child with the trip ID, which `GET /me/students` returns as `active_trip_id`. Connect during the one-second startup window:

```text
ws://localhost:8000/trips/{trip_id}/students/student-1/location?access_token=<jwt>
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

## Parent authentication

Parents are **guardians** with an email and password. They sign in, receive a short-lived JWT and send it as `Authorization: Bearer <token>`.

```bash
curl -X POST -H "Content-Type: application/json" \
  -d '{"email":"maria@example.com","password":"demo-password"}' http://localhost:8000/auth/login
# {"access_token":"<jwt>","token_type":"bearer","expires_in":3600}

curl -H "Authorization: Bearer <jwt>" http://localhost:8000/me/students
# [{"id":"student-1","name":"Ana","route_id":"route-1","pickup_stop":0,"active_trip_id":null}, ...]
```

- **Login** compares against an scrypt hash in a worker thread, so the event loop (and telemetry) never waits on it. An unknown email and a wrong password return the same `401` body and take the same time. Emails are case-insensitive.
- **Tokens** are HS256 JWTs carrying `sub` (the guardian), `iat` and `exp`; all three are required, the algorithm is pinned and `alg: none` is rejected. The signing key is `JWT_SECRET` (at least 32 characters). Without one the API generates a random key per process and logs a warning, so tokens stop working after a restart. `ACCESS_TOKEN_TTL_SECONDS` sets the lifetime (default one hour). There is no refresh token: sign in again.
- **Authorization is checked against live data on every request**, not read from the token. Deleting a guardian or unlinking a student takes effect on the next request even though the token itself is still valid. Order: verify the token (`401`), load the guardian (`401` if gone), check the student is linked (`403`), then look at the trip (`404` if the student is not on it). An unlinked guardian therefore gets `403` whether or not the trip exists.
- **WebSockets** accept the token as `?access_token=` (browsers cannot set headers on a WebSocket) or as the `Authorization` header. A missing, invalid or unauthorized token closes the socket with code `1008` before it is accepted, and an open socket is closed with `1008` ("Token expired") when its token expires. A query-string token can appear in access logs, which is why tokens are short-lived.
- Admin endpoints keep the separate `X-Admin-Token`; a parent token is not an admin credential.

Out of scope: OIDC / external identity providers, refresh tokens, login rate limiting, password reset and email verification.

## Sign-in limits

`POST /auth/login` counts failed attempts only: by default 5 per email from one address and 20 per address overall, in a sliding 5-minute window. Beyond that it answers `429` with `Retry-After`, without looking at the password. There is deliberately no limit per email alone, which would let anyone lock a parent out. When too many password checks are already running it answers `503` with `Retry-After: 1`. Counters are in memory and reset when the API restarts.

## The parent page and health

`GET /` redirects to `/map/`, a small page (Leaflet and OpenStreetMap tiles) where a guardian signs in, sees their children and follows the ones whose trip is running. It uses only the endpoints above: `POST /auth/login`, `GET /me/students` and the `access_token` WebSocket (`wss://` when served over HTTPS). Its files live in `app/static/`.

`GET /health` returns `200 {"status":"ok","mqtt":true,"database":true}` (no `database` key without one), or `503` with `"status":"unavailable"` when the broker or the database cannot be reached.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/auth/login` | Exchange email and password for an access token |
| `GET` | `/me/students` | The signed-in guardian's students and the trip to follow (`Bearer`) |
| `POST` | `/trips` | Create and start a trip on a bus and route (`X-Admin-Token` required) |
| `POST`/`GET`/`DELETE` | `/buses`, `/routes`, `/students`, `/guardians` (+ `/{id}`) | Manage the catalog (`X-Admin-Token` required) |
| `PUT`/`DELETE` | `/guardians/{id}/students/{student_id}` | Link or unlink a student (`X-Admin-Token` required) |
| `GET` | `/trips/{trip_id}` | Read a current or completed trip (`X-Admin-Token` required) |
| `GET` | `/trips/{trip_id}/students/{student_id}` | Read one student (`Bearer`, guardian of that student) |
| WebSocket | `/trips/{trip_id}/students/{student_id}/location` | Receive that student's authorized location window (`access_token`) |

For example, Maria can read Ana's state with:

```bash
curl -H "Authorization: Bearer <jwt>" http://localhost:8000/trips/{trip_id}/students/student-1
```

Reading a student who is not linked to the guardian returns `403 Forbidden`. Trip-wide state and controls use the separate admin token, so a parent token cannot bypass the student-specific location window.
