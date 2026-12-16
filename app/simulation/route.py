"""Linear interpolation between route stops: the sampling a simulated device performs."""
from app.domain.models import Location


def interpolate_route(
    points: list[Location], steps_per_segment: int = 10
) -> list[Location]:
    if steps_per_segment <= 0:
        raise ValueError("steps_per_segment must be greater than zero")
    if not points:
        return []

    route: list[Location] = []
    for index in range(len(points) - 1):
        start = points[index]
        end = points[index + 1]
        for step in range(steps_per_segment):
            progress = step / steps_per_segment
            route.append(
                {
                    "lat": start["lat"] + (end["lat"] - start["lat"]) * progress,
                    "lon": start["lon"] + (end["lon"] - start["lon"]) * progress,
                }
            )
    route.append(points[-1].copy())
    return route
