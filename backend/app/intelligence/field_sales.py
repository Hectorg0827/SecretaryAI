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
