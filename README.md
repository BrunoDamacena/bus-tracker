# School Bus Live Tracking

[![CI](https://github.com/BrunoDamacena/bus-tracker/actions/workflows/ci.yml/badge.svg)](https://github.com/BrunoDamacena/bus-tracker/actions/workflows/ci.yml)

A backend that streams a school bus's GPS position to parents in real time, **only while their own child is on board**. It covers the full path from device to client:

```mermaid
flowchart LR
    Bus["Bus device<br/>(simulated, separate process)"] -- "bus/{id}/location<br/>trip_id + sequence" --> MQ[("Mosquitto<br/>MQTT")]
    TC -- "bus/{id}/trip<br/>assignment" --> MQ
    MQ -- "trip assignment" --> Bus
    MQ -- "paho thread" --> Bridge["MQTT bridge<br/>call_soon_threadsafe"]
    Bridge --> Q["telemetry queue"]
    Q --> TC["TripController<br/>(lock + state machine)"]
    TC -- "pure rules" --> Dom["domain.trips<br/>apply_location()"]
    TC -- "events on transitions" --> WS["WebSocketManager<br/>bounded queue per client"]
    WS --> P1["Parent A"]
    WS --> P2["Parent B"]
    TC -- "save on transitions only" --> DB[("PostgreSQL")]
    API["FastAPI routes"] --> TC
    Admin["Admin / parent HTTP"] --> API
```

## What this demonstrates

- **Async + threads, correctly bridged.** Paho's network thread hands telemetry to the asyncio loop via `call_soon_threadsafe`; nothing touches loop-owned state from the wrong thread.
- **Slow-client isolation.** Every WebSocket has its own bounded FIFO queue and sender task. A full queue or a stalled send disconnects only that client (close code `1013`); telemetry processing and other parents never wait on it.
- **Explicit failure modes.** Publish errors, processing errors and telemetry silence fail the trip with a machine-readable `failure_reason`, and parents are told. A tracking failure never claims a child was dropped off.
- **Ordering and idempotence.** Telemetry carries a per-trip `sequence`; duplicates and stale messages are dropped, gaps are logged but never invented.
- **Geofenced boarding.** Boarding and drop-off are a pure function of the bus's position against 50 m fences around the route's stops, with a forward-only cursor so GPS jitter can't repeat a transition.
- **Many buses at once.** One active trip per bus, keyed by `bus_id`; topics are per bus (`bus/{id}/location`), and a bus can only report on its own trip. The bus simulator is a separate process that talks to the API only through the broker, exactly as a real device would.
- **A real domain model.** Buses, routes with ordered stops and students live in PostgreSQL behind admin CRUD; trips snapshot the catalog when they start, so edits never rewrite history or a running trip.
- **Real parent auth.** Guardians sign in with email and password (scrypt, verified off the event loop, no user enumeration) and get short-lived HS256 JWTs. Guardian-to-student links live in PostgreSQL and are checked on every request, so unlinking or deleting takes effect immediately. A parent only ever sees their own children, and only during that child's on-board window; admin credentials are separate.
- **Persistence without hurting the hot path.** PostgreSQL (SQLAlchemy 2 async, asyncpg, Alembic migrations) behind a repository port. See [design decisions](#design-decisions).
- **Layered, testable code.** Pure domain rules, a ports-and-adapters application layer, and a composition root. 90+ tests, strict mypy, ruff, CI with a real Postgres.

## Quick start

Requires Python 3.11+ and Docker.

**Everything in containers** (broker, database, migrations, API, and two simulated buses):

```bash
docker compose --profile app up --build
```

**Or run the API on the host** (hot reload):

```bash
docker compose up -d                    # broker + database only
python -m venv .venv && source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env                    # set POSTGRES_PORT if 5432 is taken, and match DATABASE_URL
alembic upgrade head
python -m app.seed                      # demo buses, routes and students (idempotent)
uvicorn app.main:app --reload
# in another terminal: the simulated buses (the API only starts trips; buses drive them)
python -m app.simulation.device --bus-id bus-1 --bus-id bus-2 --bus-id bus-3 --bus-id bus-4
```

Leave `DATABASE_URL` unset to run without a database: trips are then kept in memory only.

Interactive docs: <http://localhost:8000/docs>. Start a trip and follow it:

```bash
curl -X POST -H "X-Admin-Token: demo-admin-token" http://localhost:8000/trips
# a parent signs in, then follows their child (see docs/api.md):
curl -X POST -H "Content-Type: application/json" \
  -d '{"email":"maria@example.com","password":"demo-password"}' http://localhost:8000/auth/login
# ws://localhost:8000/trips/{trip_id}/students/student-1/location?access_token=<jwt>
```

**Demo routes.** Four buses drive real streets in Belo Horizonte (the 10-student showcase route and Pampulha), São Paulo and Rio de Janeiro. Each route has a GPX track in [app/simulation/gpx](app/simulation/gpx): one fix per second, with stops, braking for corners and GPS noise. The simulator replays the track that visits a trip's stops, and draws straight lines for routes without one. `python -m scripts.generate_tracks` rebuilds them. Road geometry © OpenStreetMap contributors (ODbL), routed with OSRM.

A browser page for parents is served at <http://localhost:8000/map/> (sign in as `maria@example.com` / `demo-password`, then start a trip). The full contract (endpoints, WebSocket events, failure semantics, demo roster) is in [docs/api.md](docs/api.md).

**Deploying a public demo** (HTTPS and `wss://` through Caddy, authenticated broker with a topic ACL, a driver that keeps trips running) is covered in [deploy/README.md](deploy/README.md).

## Architecture

```text
app/
├── main.py                  # Composition root: builds the object graph, owns startup/shutdown
├── config.py                # Environment settings (.env, shell precedence)
├── domain/                  # Pure: no I/O, no asyncio
│   ├── trips.py             #   TripPlan, plan_trip, apply_location (boarding / drop-off rules)
│   ├── catalog.py           #   Bus, Route, Stop, Student
│   ├── buses.py             #   MQTT topics and the trip-assignment payload
│   ├── models.py, events.py, status.py, errors.py, passwords.py
├── application/
│   ├── trips.py             # TripController: lock, lifecycle, timeouts, failure handling
│   ├── catalog.py           # CatalogService: integrity rules and trip planning
│   └── ports.py             # Protocols: BusDispatcher, StudentEventBroadcaster, TripRepository, CatalogRepository
├── infrastructure/          # Adapters for the ports
│   ├── mqtt.py              #   paho client -> asyncio bridge
│   ├── websockets.py        #   per-client bounded queues
│   └── persistence/         #   tables.py; postgres*.py (SQLAlchemy); memory*.py (fakes / no-database default)
├── api/                     # Trip routes, admin CRUD (admin.py), schemas, error mapping
├── seed.py                  # Demo catalog; `python -m app.seed`
└── simulation/              # the simulated buses (own process) and the GPX tracks they drive
migrations/                  # Alembic
tests/                       # Unit tests (fakes) + integration/ (Postgres)
scripts/verify_e2e.py        # Full MQTT -> WebSocket check against a running stack
```

Dependencies point inward: `domain` imports nothing from the project; `application` depends on `domain` and the ports; `infrastructure` and `api` depend on the application. The controller is tested with in-memory fakes of every port.

## Design decisions

**Memory is the source of truth for the active trip; the database is history.** The controller processes about one GPS fix per second under a lock. Awaiting a database write on every fix would add latency to every broadcast and risk false telemetry timeouts. So the repository is written only on **transitions**: trip start, boarding, drop-off, completion, failure. The last location is stored at those points. The cost is that a crash can lose the most recent in-flight position, which is acceptable because the trip cannot resume anyway.

**Persistence is best-effort and bounded, after startup.** Saves have a timeout and log on failure; once the API is running, a database outage degrades durability, not live tracking. Startup itself fails fast if the database is unreachable (compose only starts the API after migrations succeed).

**Restart reconciliation.** Active-trip tracking (timeouts, expected sequence) lives in the API process, so a trip left `IN_PROGRESS` by a dead process can never be tracked again. On startup those rows are marked `FAILED` / `INTERRUPTED`. Persisted trips are loaded read-through into memory on first access, so the existing synchronous accessors keep working.

**Credentials at rest.** Guardian passwords are stored as self-describing scrypt hashes (stdlib, no extra dependency; cost parameters live in the hash so they can be raised later) and compared in constant time. Access tokens are never stored.

**One lock, no awaits on foreign tasks under it.** State transitions happen under a single lock; network sends only enqueue. Failure cleanup awaits tasks outside the lock to avoid self-deadlock.

**Pure rules, thin controller.** `apply_location` decides who boards, who sees a location and who is dropped off, and returns the events to emit. The controller owns concurrency; the rules are plain synchronous functions with their own unit tests.

**Trip assignment over MQTT.** Starting a trip publishes `{trip_id}` (QoS 1) to `bus/{bus_id}/trip`; the bus then reports against that trip. If nothing answers, the trip fails explicitly with `TELEMETRY_TIMEOUT`. Telemetry is processed under the same lock that registers the trip, so a fast reply cannot overtake registration.

**The catalog is data; a trip is a snapshot.** Buses, routes (ordered stops) and students are administered through CRUD endpoints and stored in PostgreSQL. Starting a trip reads the catalog *before* taking the controller lock (so a slow query never stalls other buses) and freezes a `TripPlan`: the route's stops, the roster and each student's pickup/drop-off. Later edits never change a running or finished trip, and `trips` deliberately has no foreign keys into the catalog so history survives deletions. Referential rules live in one place (`CatalogService`), with database foreign keys as a backstop.

**One trip per bus and per route.** A bus cannot drive two trips, and a route cannot have two in progress, so a child is never on two trips at once.

**Known limits.** The catalog has no update endpoints (delete and recreate); boarding uses geofences only (no explicit driver events); no OIDC, refresh tokens or login rate limiting (demo-grade auth); the incoming telemetry queue is unbounded.

## Configuration

Copy `.env.example` to `.env`. Shell variables take precedence. Restart the API after changes.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | unset | PostgreSQL URL (`postgresql://…`). Unset keeps trips in memory only |
| `MQTT_HOST` / `MQTT_PORT` | `localhost` / `1883` | Broker (`mosquitto` inside compose) |
| `ADMIN_TOKEN` | `demo-admin-token` | Admin endpoints and the verifier |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | unset | Broker credentials (both or neither; unset means an anonymous local broker) |
| `LOGIN_ATTEMPTS_PER_ACCOUNT`, `LOGIN_ATTEMPTS_PER_ADDRESS`, `LOGIN_WINDOW_SECONDS` | `5`, `20`, `300` | Failed sign-ins allowed per window before `429` |
| `JWT_SECRET` | random per process | Signs parent access tokens (32+ characters) |
| `ACCESS_TOKEN_TTL_SECONDS` | `3600` | Parent access token lifetime |
| `SIMULATION_INTERVAL_SECONDS` | `1` | Interval between GPS updates (read by the simulator process) |
| `TELEMETRY_TIMEOUT_SECONDS` | `10` | Max time without accepted GPS progress, including startup |
| `WEBSOCKET_QUEUE_SIZE` | `128` | Pending events per WebSocket connection |
| `WEBSOCKET_SEND_TIMEOUT_SECONDS` | `5` | Timeout for each WebSocket send, accept or close |
| `E2E_BASE_URL` | `http://127.0.0.1:8000` | API URL used by the verifier |
| `POSTGRES_PORT` | `5432` | Host port compose publishes for Postgres |

## Tests and quality

```bash
pytest -q          # unit tests; integration tests skip unless TEST_DATABASE_URL is set
ruff check .
mypy               # strict
```

Run the Postgres integration tests (a separate database, so your dev data is untouched):

```bash
docker compose exec postgres createdb -U bus bus_test
export DATABASE_URL=postgresql://bus:bus@localhost:5432/bus_test TEST_DATABASE_URL=$DATABASE_URL
alembic upgrade head && pytest -q
```

The integration tests truncate `trips`, so point them at a test database, not one you care about.

**End-to-end** (real broker, API and simulator; two sequential trips, then two buses driving concurrently; overlapping-trip protection per bus; guardians sign in and follow only their own child). Use the fast interval so a trip takes seconds instead of 25 minutes:

```bash
SIMULATION_INTERVAL_SECONDS=0.01 docker compose --profile app up --build -d
python -m scripts.verify_e2e
```

Or against host processes: start the API, then the simulator with the fast interval (`SIMULATION_INTERVAL_SECONDS=0.01 python -m app.simulation.device --bus-id bus-1 --bus-id bus-2 --bus-id bus-3 --bus-id bus-4`), then the same verifier.

CI (`.github/workflows/ci.yml`) runs ruff, mypy, migrations, an `alembic check` that models match migrations, and the full suite against a Postgres service.

## AI Usage Disclaimer

I have used LLM tools (Claude Code running [deepseek-r1:8b](https://ollama.com/library/deepseek-r1:8b)) to assist with documentation, unit and e2e tests, and Mosquitto implementation. All of the AI-assisted changes were checked through the unit tests and local MQTT-to-WebSocket end-to-end runs.
