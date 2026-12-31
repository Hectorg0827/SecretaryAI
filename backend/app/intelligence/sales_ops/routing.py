"""Delivery planning: group orders by date and zone, then order the stops.

Stop order = deterministic nearest-neighbour from the depot, improved by 2-opt,
over straight-line (great-circle) distance on the latitude/longitude we were
given. No paid maps API is called. Road distance and traffic are NOT modelled;
the plan says so. Stops without coordinates are listed as unrouted rather than
being placed at a guessed location.

An optional geocoder can fill missing coordinates, but only when the caller
passes one in (the API wires it behind a server flag that is off by default).
"""
from __future__ import annotations

import math
from collections import defaultdict
from decimal import Decimal
from typing import Any, Callable, Iterable, Mapping, Optional, Protocol

from .common import clean, dec

EARTH_KM = 6371.0088
MAX_STOPS_PER_ROUTE = 150


class Geocoder(Protocol):
    def __call__(self, address: str) -> Optional[tuple[Decimal, Decimal]]: ...


def _coord(stop: Mapping[str, Any]) -> Optional[tuple[float, float]]:
    lat, lng = dec(stop.get("lat")), dec(stop.get("lng"))
    if lat is None or lng is None or not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        return None
    return float(lat), float(lng)


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * EARTH_KM * math.asin(min(1.0, math.sqrt(h)))


def _tour_length(points: list[tuple[float, float]], order: list[int], start: Optional[tuple[float, float]]) -> float:
    total, prev = 0.0, start
    for i in order:
        if prev is not None:
            total += haversine_km(prev, points[i])
        prev = points[i]
    return total


def nearest_neighbour(points: list[tuple[float, float]], start: Optional[tuple[float, float]]) -> list[int]:
    remaining = list(range(len(points)))
    if not remaining:
        return []
    order: list[int] = []
    current = start
    if current is None:
        first = remaining.pop(0)  # deterministic: first stop as given
        order.append(first)
        current = points[first]
    while remaining:
        # Ties broken by original index -> deterministic.
        nxt = min(remaining, key=lambda i: (haversine_km(current, points[i]), i))
        remaining.remove(nxt)
        order.append(nxt)
        current = points[nxt]
    return order


def two_opt(points: list[tuple[float, float]], order: list[int], start: Optional[tuple[float, float]],
            max_passes: int = 50) -> list[int]:
    """Classic 2-opt on an open path (no return to depot). Deterministic."""
    best = list(order)
    best_len = _tour_length(points, best, start)
    fixed_first = 1 if start is None else 0
    for _ in range(max_passes):
        improved = False
        for i in range(fixed_first, len(best) - 1):
            for k in range(i + 1, len(best)):
                candidate = best[:i] + best[i:k + 1][::-1] + best[k + 1:]
                length = _tour_length(points, candidate, start)
                if length + 1e-9 < best_len:
                    best, best_len, improved = candidate, length, True
        if not improved:
            break
    return best


def plan_route(stops: list[Mapping[str, Any]], depot: Optional[Mapping[str, Any]] = None,
               geocoder: Optional[Geocoder] = None) -> dict:
    routable, unrouted = [], []
    for stop in stops:
        point = _coord(stop)
        if point is None and geocoder is not None and stop.get("address"):
            found = geocoder(clean(stop.get("address"), 300))
            if found:
                point = _coord({"lat": found[0], "lng": found[1]})
                stop = {**stop, "lat": str(found[0]), "lng": str(found[1]), "geocoded": True}
        if point is None:
            unrouted.append({**stop, "reason": "No usable latitude/longitude"})
        else:
            routable.append((stop, point))
    if len(routable) > MAX_STOPS_PER_ROUTE:
        raise ValueError(f"A route can have at most {MAX_STOPS_PER_ROUTE} stops")
    start = _coord(depot) if depot else None
    points = [p for _, p in routable]
    order = two_opt(points, nearest_neighbour(points, start), start)
    sequence, prev, total = [], start, 0.0
    for seq, idx in enumerate(order, start=1):
        stop, point = routable[idx]
        leg = haversine_km(prev, point) if prev is not None else 0.0
        total += leg
        sequence.append({**dict(stop), "sequence": seq, "leg_km": f"{leg:.2f}"})
        prev = point
    return {
        "stops": sequence, "unrouted": unrouted,
        "total_km": f"{total:.2f}",
        "method": "nearest_neighbour_then_2opt_straight_line",
        "caveat": "Straight-line distance; road distance, traffic and delivery windows are not modelled.",
    }


def group_orders(orders: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], list[dict]]:
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for order in orders:
        day = clean(order.get("delivery_date") or order.get("requested_date"), 10) or "unscheduled"
        zone = clean(order.get("delivery_zone"), 60) or (clean(order.get("ship_state"), 2) or "no-zone")
        groups[(day, zone)].append(dict(order))
    return groups


def plan_deliveries(orders: Iterable[Mapping[str, Any]], depot: Optional[Mapping[str, Any]] = None,
                    geocoder: Optional[Geocoder] = None) -> list[dict]:
    plans = []
    for (day, zone), members in sorted(group_orders(orders).items()):
        stops = [{
            "order_id": m.get("id"), "account_name": m.get("account_name"),
            "address": m.get("delivery_address"), "lat": m.get("lat"), "lng": m.get("lng"),
        } for m in sorted(members, key=lambda m: str(m.get("id")))]
        plans.append({"delivery_date": day, "zone": zone, **plan_route(stops, depot, geocoder)})
    return plans
