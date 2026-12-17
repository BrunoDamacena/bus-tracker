# Deploying the demo

One host, one command: Caddy (automatic HTTPS) in front of the API, with the broker, database,
simulated buses and an optional demo driver on a private network. Only Caddy publishes ports.

```text
internet ──443──► Caddy ──► api:8000 ──► mosquitto (auth + ACL) ◄── simulator
                    │                 └─► postgres
                    └─ only /map, /auth/login, /me/students and the parent endpoints are proxied
```

## 1. DNS and host

- Point an `A` (and `AAAA`) record for your hostname at the server.
- Open ports 80 and 443 (80 is needed for the certificate challenge and the HTTP→HTTPS redirect).
- Install Docker with Compose v2.

## 2. Configure

```bash
cp deploy/.env.example deploy/.env      # then fill in every value
python -c "import secrets; print(secrets.token_urlsafe(32))"   # run once per secret
```

`DOMAIN` is the public hostname. Every secret is **required**: Compose refuses to start with a
missing one, and nothing has a default. `deploy/.env` is git-ignored.

## 3. Start

```bash
docker compose --env-file deploy/.env -f deploy/compose.yml up -d --build
# also run the demo driver, which keeps trips running so the page always has something to show:
docker compose --env-file deploy/.env -f deploy/compose.yml --profile driver up -d --build
```

Open `https://<your domain>/` and sign in with the password `demo-password` as `maria@example.com`
(Belo Horizonte), `julia@example.com` (same bus, later stops), `sofia@example.com` (São Paulo) or
`beatriz@example.com` (Rio de Janeiro).

The demo guardian accounts share that password **on purpose** (they are public demo data), and
they only ever see their own demo children. The catalog and trip controls are protected by
`ADMIN_TOKEN` and are not reachable from the internet (see below).

## Behind a Cloudflare Tunnel instead

Use this when you cannot or do not want to open router ports (for example behind CGNAT). You
need a domain managed by Cloudflare.

1. In the Cloudflare dashboard (Zero Trust, Networks, Tunnels) create a tunnel and copy its token.
2. Add a public hostname to it for your domain, with service **`http://caddy:80`**.
   **Never point it at `api:8000`**: that would publish the admin endpoints and `/docs`.
3. In `deploy/.env` set `DOMAIN` to that hostname and `CLOUDFLARE_TUNNEL_TOKEN` to the token.
4. Start with both files (add `--profile driver` for the demo driver):

```bash
docker compose --env-file deploy/.env -f deploy/compose.yml -f deploy/compose.tunnel.yml up -d --build
```

Skip the DNS and port steps above. Caddy publishes no ports in this mode, serves plain HTTP on
the internal network and takes the visitor's address from `CF-Connecting-IP`. Cloudflare
terminates TLS, so it can see the traffic, including passwords and tokens. Keep passing both
`-f` files on every later command, or Caddy switches back to direct mode.

Cloudflare's free plan also offers one rate limiting rule. It can absorb floods on
`/auth/login` before they reach your network, but its window is too short to stop password
guessing; the API's own limit does that.

## What is and is not public

| Reachable from the internet | Only from the server |
| --- | --- |
| `/map/` (the page), `/auth/login`, `/me/students`, `/trips/{id}/students/{id}` and its `/location` WebSocket | everything else: `/buses`, `/routes`, `/students`, `/guardians`, `POST /trips`, `/docs`, `/health` |

Admin calls go through the loopback port the API publishes on the host (`127.0.0.1:8000`, change it
with `ADMIN_PORT`). From your laptop, tunnel to it:

```bash
ssh -L 8000:127.0.0.1:8000 you@your-server
curl -H "X-Admin-Token: $ADMIN_TOKEN" http://localhost:8000/buses
```

The broker has two users and a topic ACL (`deploy/mosquitto/acl`): `api` reads telemetry and
publishes trip assignments, `simulator` does the reverse. Neither can impersonate the other, and
there is no anonymous access. The broker port is not published at all.

## Operating it

- **Single process.** Keep the API at exactly one uvicorn process. Active trips, the telemetry
  queue and WebSocket subscriptions live in memory, so `--workers N` or gunicorn would split them
  across processes and silently break tracking.
- **Back up** the `pgdata` volume (trip history and the catalog) and `caddy_data` (certificates:
  losing it on every redeploy can hit Let's Encrypt rate limits).
- **Logs.** There is no access log, and Uvicorn's WebSocket lines have `?access_token=` redacted,
  because the WebSocket URL carries the token (browsers cannot set headers on a WebSocket).
- **Trip length.** The tracks hold one fix per second of driving, so at the default
  `SIMULATION_INTERVAL_SECONDS=1` a trip is real time (22–30 minutes); `0.25` is four times faster. `DRIVER_PAUSE_SECONDS` is the gap between trips.
- **Updating.** `git pull`, then `up -d --build`. Migrations run first, and the demo seed is
  idempotent.
- **Health.** `GET /health` (from the server) reports the broker and database connections; the
  API container's healthcheck uses it.

## Trying it locally

`DOMAIN=localhost` makes Caddy issue a certificate from its own local CA. Use other host ports
if 80/443 are taken:

```bash
# deploy/.env:  DOMAIN=localhost  HTTP_PORT=8080  HTTPS_PORT=8443
docker compose --env-file deploy/.env -f deploy/compose.yml up -d --build
docker compose --env-file deploy/.env -f deploy/compose.yml cp caddy:/data/caddy/pki/authorities/local/root.crt ./caddy-root.crt
```

Browsers will warn about that CA unless you trust `caddy-root.crt`. To verify the whole path
(TLS, `wss://`, broker auth, geofencing) with the driver **off** (it would take the buses):

```bash
E2E_BASE_URL=http://127.0.0.1:8000 E2E_PUBLIC_URL=https://localhost:8443 \
E2E_CA_CERT=./caddy-root.crt ADMIN_TOKEN=... SIMULATION_INTERVAL_SECONDS=0.01 \
python -m scripts.verify_e2e
```

(Start the stack with `SIMULATION_INTERVAL_SECONDS=0.01` too, so the simulator and verifier agree.)

## Known limits

- Sign-in limits are per address: guessing spread over many addresses is only slowed per address.
- External devices cannot connect to the broker (no published port, no TLS listener). A real
  fleet would add a TLS listener, one broker user per device and `bus/%u/location` ACLs.
- One API process (see above), so no horizontal scaling.
- The page uses OpenStreetMap's public tile server, which is fine for a demo but not for heavy use.
