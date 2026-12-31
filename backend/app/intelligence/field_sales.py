"""Source-independent projections for field sales."""

from datetime import date
from decimal import Decimal
from math import radians, sin, cos, asin, sqrt


def scope(actor, role, team, active):
    if role == "owner":
        return set(active)
    if role != "sales_rep" or actor not in active:
        return set()
    result = {actor}
    for rep, path in team.items():
        if rep not in active or len(path) != 2:
            continue
        supervisor, district = path
        if actor == supervisor or (actor == district and supervisor in active):
            result.add(rep)
    return result


def history(invoices, today):
    products = {}
    for invoice in sorted(
        invoices, key=lambda i: (i["invoice_date"], i["id"]), reverse=True
    ):
        day = date.fromisoformat(invoice["invoice_date"])
        if day > today:
            continue
        totals = {}
        for line in invoice["lines"]:
            sku = line["sku"]
            if not sku:
                continue
            qty = line["quantity"]
            before = totals.get(sku, Decimal(0))
            totals[sku] = (
                None if qty is None or before is None else before + Decimal(qty)
            )
            products.setdefault(
                sku,
                dict(
                    sku=sku,
                    name=line["name"],
                    last=day.isoformat(),
                    invoice=invoice["id"],
                    ytd=Decimal(0),
                ),
            )
        for sku, quantity in totals.items():
            row = products[sku]
            if row["invoice"] == invoice["id"]:
                row["previous"] = quantity
            if day.year == today.year:
                row["ytd"] = (
                    None
                    if quantity is None or row["ytd"] is None
                    else row["ytd"] + quantity
                )
    return list(products.values())


def miles(a, b):
    x, y, u, v = map(radians, (*a, *b))
    h = sin((u - x) / 2) ** 2 + cos(x) * cos(u) * sin((v - y) / 2) ** 2
    return 7918 * asin(sqrt(min(1, h)))


def route(origin, stops, count=10):
    remaining = list(stops)
    result = []
    while remaining and len(result) < count:
        stop = min(remaining, key=lambda s: miles(origin, s["point"]))
        result.append(dict(stop, leg=round(miles(origin, stop["point"]), 2)))
        remaining.remove(stop)
        origin = stop["point"]
    return result


def retail_sites(rows, links, day):
    """Collapse duplicate permits while preserving existing account ownership."""
    sites = {}
    cutoff = day.isoformat()
    for row in rows:
        permit = row.get("licensepermitid")
        label = (row.get("description") or "").casefold().strip()
        if not permit or row.get("parentlicenseid") or not label:
            continue
        if label.startswith(("additional bar", "wholesale", "importer", "manufacturer",
                             "farm ", "brewery", "distiller", "winery", "cidery")):
            continue
        if (row.get("effectivedate") or "")[:10] > cutoff:
            continue
        expiry = (row.get("expirationdate") or "")[:10]
        if expiry and expiry < cutoff:
            continue
        point = (row.get("georeference") or {}).get("coordinates")
        if not isinstance(point, list) or len(point) != 2:
            continue
        if not all(isinstance(x, (float, int)) for x in point):
            continue
        if not (-180 <= point[0] <= 180 and -90 <= point[1] <= 90):
            continue
        name = row.get("legalname") or row.get("dba")
        address = row.get("actualaddressofpremises")
        if not name or not address:
            continue
        site = tuple(" ".join((x or "").casefold().split()) for x in
                     (name, address, row.get("additionaladdressinformation"),
                      row.get("zipcode") or row.get("city")))
        group = sites.setdefault(site, {})
        group[permit] = row
    for group in sites.values():
        linked = [key for key in group if key in links]
        for key in linked or [next(iter(group))]:
            yield group[key]


def observed_motion(visits):
    """Account-level individual-unit estimates, never inferred from invoices.
    Each interval is anchored to its preceding full count and explicitly attested.
    A partial/missing count or unverified adjustment is not a measured zero.
    """
    from datetime import datetime

    by_sku = {}
    for visit in sorted(visits, key=lambda v: (v["created_at"], str(v.get("id", "")))):
        if not visit.get("id"):
            continue
        for count in visit.get("data", {}).get("counts", []):
            if not count.get("sku"):
                continue
            zones = [count.get(k) for k in ("shelf_units", "backroom_units", "display_units")]
            if not all(type(n) is int and 0 <= n <= 1000000 for n in zones):
                continue
            total = sum(zones)
            sku = count["sku"]
            state = by_sku.setdefault(sku, {"intervals": [], "latest": None})
            previous = state["latest"]
            if previous:
                accepted = False
                days = (datetime.fromisoformat(visit["created_at"].replace("Z", "+00:00")) -
                        datetime.fromisoformat(previous["at"].replace("Z", "+00:00"))).total_seconds() / 86400
                received, adjustment = count.get("received_units"), count.get("adjustment_units")
                if (days >= 1 and count.get("interval_verified") is True
                        and count.get("previous_count_id") == previous["id"]
                        and type(received) is int and received >= 0 and type(adjustment) is int):
                    moved = previous["total"] + received + adjustment - total
                    if moved >= 0:
                        state["intervals"].append({"days": days, "units": moved})
                        accepted = True
                if not accepted:
                    state["intervals"] = []
            state["latest"] = {"id": str(visit["id"]), "at": visit["created_at"], "total": total}
    result = {}
    for sku, state in by_sku.items():
        # Up to four most recent valid intervals; no forecast from only one.
        intervals = state["intervals"][-4:]
        days = sum(i["days"] for i in intervals)
        weekly = round(sum(i["units"] for i in intervals) * 7 / days, 2) if len(intervals) >= 2 else None
        latest = state["latest"]
        result[sku] = dict(latest=latest, intervals=len(intervals), weekly_units=weekly,
                           days_remaining=round(latest["total"] * 7 / weekly, 1) if weekly and weekly > 0 else None)
    return result


def replenishment_units(weekly_units, current_units, incoming_units, coverage_days=14):
    """Suggest individual units only with explicit incoming quantity and current count."""
    from math import ceil

    if weekly_units is None or current_units is None or incoming_units is None:
        return None
    return max(0, ceil(weekly_units * coverage_days / 7 - current_units - incoming_units))
