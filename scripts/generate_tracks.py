"""Regenerates the demo GPX tracks in ``app/simulation/gpx`` (run offline; outputs are committed).

    python -m scripts.generate_tracks

Road geometry comes from the public OSRM demo server, one request per route, and is derived from
OpenStreetMap data (ODbL). The rest is simulated here, with a fixed seed: a bus that
accelerates, cruises, brakes for corners, waits at each stop, and reports one slightly noisy GPS
fix per second. The snapped stop coordinates it prints are the ones ``app/seed.py`` uses.
"""
import json
import math
import random
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from app.domain.geo import distance_m
from app.domain.models import Location

OUTPUT = Path(__file__).resolve().parents[1] / "app" / "simulation" / "gpx"
CRUISE, CORNER, ACCELERATION = 10.0, 4.0, 1.0  # m/s, m/s, m/s^2
DWELL_SECONDS = 25
NOISE_METRES = 2.5

# (name, lat, lon), approximate: OSRM snaps each to the nearest road. The last one is the school.
ROUTES = {
    "route-1": ("Belo Horizonte: Centro-Sul", [
        ("Praca do Papa", -19.9568, -43.9155), ("Praca da Bandeira", -19.9498, -43.9245),
        ("Anchieta", -19.9472, -43.9310), ("Sion", -19.9440, -43.9352),
        ("Savassi", -19.9387, -43.9342), ("Funcionarios", -19.9335, -43.9300),
        ("Praca da Liberdade", -19.9321, -43.9378), ("Lourdes", -19.9290, -43.9450),
        ("School", -19.9245, -43.9352),
    ]),
    "route-2": ("Belo Horizonte: Pampulha", [
        ("Pampulha", -19.8517, -43.9677), ("Cidade Nova", -19.9075, -43.9272),
        ("Floresta", -19.9170, -43.9330), ("School", -19.9245, -43.9352),
    ]),
    "route-3": ("Sao Paulo: Pinheiros to Vila Mariana", [
        ("Largo da Batata", -23.5672, -46.6935), ("Oscar Freire", -23.5625, -46.6700),
        ("Avenida Paulista (MASP)", -23.5614, -46.6559), ("Paraiso", -23.5757, -46.6406),
        ("School", -23.5890, -46.6340),
    ]),
    "route-4": ("Rio de Janeiro: Leblon to Flamengo", [
        ("Leblon", -22.9847, -43.2236), ("Ipanema", -22.9845, -43.1980),
        ("Copacabana", -22.9698, -43.1860), ("Botafogo", -22.9510, -43.1840),
        ("School", -22.9335, -43.1765),
    ]),
}


def fetch_legs(stops: list[tuple[str, float, float]]) -> tuple[list[list[Location]], list[Location]]:
    """The road polyline between each pair of stops, and the stops snapped to the road."""
    path = ";".join(f"{lon},{lat}" for _, lat, lon in stops)
    url = (f"https://router.project-osrm.org/route/v1/driving/{path}"
           "?overview=false&steps=true&geometries=geojson")
    request = urllib.request.Request(url, headers={"User-Agent": "bus-tracker-demo-tracks"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.load(response)
    legs = []
    for leg in data["routes"][0]["legs"]:
        points: list[Location] = []
        for step in leg["steps"]:
            for lon, lat in step["geometry"]["coordinates"]:  # GeoJSON order: lon, lat
                point = {"lat": lat, "lon": lon}
                if not points or points[-1] != point:
                    points.append(point)
        legs.append(points)
    snapped = [{"lat": w["location"][1], "lon": w["location"][0]} for w in data["waypoints"]]
    return legs, snapped


def _bearing(a: Location, b: Location) -> float:
    east = (b["lon"] - a["lon"]) * math.cos(math.radians(a["lat"]))
    return math.atan2(east, b["lat"] - a["lat"])


def drive(points: list[Location]) -> list[Location]:
    """One position per second from standing at the first point to standing at the last."""
    along = [0.0]
    for a, b in zip(points, points[1:], strict=False):
        along.append(along[-1] + distance_m(a, b))
    corners = [
        along[i] for i in range(1, len(points) - 1)
        if abs(math.remainder(
            _bearing(points[i], points[i + 1]) - _bearing(points[i - 1], points[i]), math.tau,
        )) > math.radians(35)
    ]
    position, speed, segment, fixes = 0.0, 0.0, 0, [points[0]]
    while along[-1] - position > 0.5:
        # Never faster than what still allows braking for the next corner or the stop.
        limit = min(
            [CRUISE, math.sqrt(2 * ACCELERATION * (along[-1] - position)) + 0.5]
            + [math.sqrt(CORNER**2 + 2 * ACCELERATION * (c - position)) for c in corners if c >= position]
        )
        speed = min(speed + ACCELERATION, limit)
        position = min(position + speed, along[-1])
        while along[segment + 1] < position:
            segment += 1
        a, b = points[segment], points[segment + 1]
        share = (position - along[segment]) / ((along[segment + 1] - along[segment]) or 1)
        fixes.append({k: a[k] + (b[k] - a[k]) * share for k in ("lat", "lon")})  # type: ignore[literal-required]
    return fixes


def with_noise(fix: Location, rng: random.Random) -> Location:
    north, east = rng.gauss(0, NOISE_METRES), rng.gauss(0, NOISE_METRES)
    return {
        "lat": fix["lat"] + north / 111_320,
        "lon": fix["lon"] + east / (111_320 * math.cos(math.radians(fix["lat"]))),
    }


def gpx(name: str, stops: list[tuple[str, Location]], fixes: list[Location]) -> str:
    start = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    waypoints = "".join(
        f'  <wpt lat="{p["lat"]:.6f}" lon="{p["lon"]:.6f}"><name>{escape(label)}</name></wpt>\n'
        for label, p in stops
    )
    points = "".join(
        f'    <trkpt lat="{p["lat"]:.6f}" lon="{p["lon"]:.6f}">'
        f"<time>{start + timedelta(seconds=second):%Y-%m-%dT%H:%M:%SZ}</time></trkpt>\n"
        for second, p in enumerate(fixes)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<gpx version="1.1" creator="bus-tracker" xmlns="http://www.topografix.com/GPX/1/1">\n'
        f"  <metadata><name>{escape(name)}</name><desc>Simulated school bus run. Road geometry "
        "(c) OpenStreetMap contributors, ODbL, routed with OSRM.</desc></metadata>\n"
        f"{waypoints}  <trk><name>{escape(name)}</name><trkseg>\n{points}  </trkseg></trk>\n</gpx>\n"
    )


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for route_id, (name, stops) in ROUTES.items():
        legs, snapped = fetch_legs(stops)
        rng = random.Random(route_id)
        fixes: list[Location] = []
        for stop, leg in zip(snapped, legs, strict=False):
            fixes += [stop] * DWELL_SECONDS + drive(leg)
        fixes += [snapped[-1]] * DWELL_SECONDS
        labelled = [(stop[0], point) for stop, point in zip(stops, snapped, strict=True)]
        content = gpx(name, labelled, [with_noise(fix, rng) for fix in fixes])
        (OUTPUT / f"{route_id}.gpx").write_bytes(content.encode())
        length = sum(distance_m(a, b) for leg in legs for a, b in zip(leg, leg[1:], strict=False))
        print(f"{route_id}: {length / 1000:.1f} km, {len(fixes) / 60:.0f} min, {len(fixes)} fixes")
        for label, point in labelled:
            print(f'    Stop("{label}", {point["lat"]:.6f}, {point["lon"]:.6f}),')


if __name__ == "__main__":
    main()
