"""Privacy-preserving sales discovery. No raw peer records in responses."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from math import asin, cos, radians, sin, sqrt
import re
import unicodedata

NJ_REPORT = "https://www.njoag.gov/about/divisions-and-offices/division-of-alcoholic-beverage-control-home/licensing-bureau-applications-and-information/licensing-reports/"
MIN_PEERS = 5
MIN_BUYERS = 3


def norm(value):
    return " ".join(re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", str(value or "")).casefold()))


def address(value):
    words = norm(value).split()
    aliases = {"street": "st", "avenue": "ave", "road": "rd", "boulevard": "blvd",
               "drive": "dr", "place": "pl", "lane": "ln", "highway": "hwy",
               "north": "n", "south": "s", "east": "e", "west": "w"}
    for i, word in enumerate(words):
        if word in {"suite", "ste", "unit", "apt", "floor", "fl"} and i > 1:
            words = words[:i]
            break
    return " ".join(aliases.get(x, x) for x in words)


def postal(value):
    match = re.fullmatch(r"(\d{5})(?:-?\d{4})?", str(value or "").strip())
    return match.group(1) if match else ""


def state(value):
    return {"ny": "NY", "new york": "NY", "nj": "NJ", "new jersey": "NJ"}.get(norm(value))


def day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


# NY SLA active licenses, grouped by class and description. A description
# alone can cover several classes with different beverage privileges.
NY_CLASSES = {
    "0100": ("liquor store", "Package retail"),
    "0091": ("wine store", "Package retail"),
    **dict.fromkeys(("0071", "0081"), ("grocery store", "Grocery retail")),
    **dict.fromkeys(("0072", "0082"), ("drug store", "Grocery retail")),
    **dict.fromkeys(("0111", "0240", "0340"), ("restaurant", "On-premise")),
    **dict.fromkeys(("0243", "0343"), ("hotel", "On-premise")),
    **dict.fromkeys(("0138", "0267", "0370"), ("food beverage business", "On-premise")),
}


def ny_site(row, today):
    if not isinstance(row, dict) or not isinstance(row.get("georeference"), dict):
        return None
    expiry, effective = day(row.get("expirationdate")), day(row.get("effectivedate"))
    code = str(row.get("class") or "")
    expected, category = NY_CLASSES.get(code, (None, None))
    if not category or norm(row.get("description")) != expected:
        return None
    point = row["georeference"].get("coordinates")
    permit = str(row.get("licensepermitid") or "")
    name, street = row.get("dba") or row.get("legalname"), row.get("actualaddressofpremises")
    zip_code = postal(row.get("zipcode"))
    if (not category or not expiry or expiry < today or not effective or effective > today
            or row.get("parentlicenseid") or not re.fullmatch(r"[A-Za-z0-9-]{1,40}", permit)
            or not name or not street or not zip_code or not isinstance(point, list) or len(point) != 2):
        return None
    try:
        lng, lat = map(float, point)
    except (ValueError, TypeError, OverflowError):
        return None
    if not (40 <= lat <= 46 and -80 <= lng <= -71):
        return None
    return {"state": "NY", "permit": permit, "name": name, "street": street,
            "city": row.get("city") or "", "zip": zip_code, "category": category,
            "license_type": code + " " + expected, "expiry": expiry.isoformat(),
            "point": [lat, lng], "source_date": None}


def distance(lat, lon, point):
    a, b = radians(lat), radians(point[0])
    h = sin((b-a)/2)**2 + cos(a)*cos(b)*sin(radians(point[1]-lon)/2)**2
    return 3958.76 * 2 * asin(sqrt(min(1, max(0, h))))


def candidates(sites, customers, linked, lat, lon, radius):
    """Suppress possible existing accounts across ALL company customers, without exposing them."""
    names, addresses = set(), set()
    for c in customers:
        name = norm(c.get("name"))
        if name:
            names.add(name)
        key = (state(c.get("state")), postal(c.get("zip")), address(c.get("street")))
        if all(key):
            addresses.add(key)
    # A second license at a linked premise must not turn an existing customer into a lead.
    def already_linked(site):
        return (site["state"], site["permit"]) in linked or site["permit"] in linked

    addresses.update((s["state"], s["zip"], address(s["street"])) for s in sites if already_linked(s))
    names.update(norm(s["name"]) for s in sites if already_linked(s))
    result, seen = [], set()
    for site in sorted(sites, key=lambda s: (distance(lat, lon, s["point"]), s["permit"])):
        key = (site["state"], site["zip"], address(site["street"]))
        if (already_linked(site) or key in addresses or key in seen
                or norm(site["name"]) in names):
            continue
        miles = distance(lat, lon, site["point"])
        if miles > radius:
            continue
        seen.add(key)
        # No GPS coordinates, customer IDs or assignments in the response.
        result.append({k: v for k, v in site.items() if k != "point"} | {"miles": round(miles, 2)})
    return result[:50]


def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def opportunities(target, peer_reps, invoices, catalog, today):
    """Only comparable, observed peers passed by the authenticated endpoint.
    Cohort is fixed server-side. Never reveal counts, rep names, revenue or peer IDs.
    """
    accounts = set(peer_reps) | {target}
    incomplete, observed = set(), set()
    bought = defaultdict(set)
    recent = defaultdict(set)
    seen = {}
    for invoice in invoices:
        account = str(_get(invoice, "customer_id") or "")
        if account not in accounts:
            continue
        # Conflicting versions (including voids) must fail closed regardless of row order.
        status = norm(_get(invoice, "status"))
        if status in {"credit", "credit memo"}:
            continue  # Credit memos use a separate transaction ID namespace.
        ident = str(_get(invoice, "qb_id") or _get(invoice, "id") or "").strip()
        if ident:
            if ident in seen:
                incomplete.update((account, seen[ident]))
                continue
            seen[ident] = account
        when = day(_get(invoice, "date"))
        if not when:
            incomplete.add(account)
            continue
        if not today-timedelta(days=365) <= when <= today:
            continue
        if status in {"void", "voided", "cancelled", "canceled", "deleted", "draft"}:
            continue
        if status not in {"paid", "open", "overdue", "unpaid", "partial", "partially paid", "closed", "sent"}:
            incomplete.add(account)
            continue
        if not ident or _get(invoice, "line_items_observed") is not True:
            incomplete.add(account)
            continue
        lines = _get(invoice, "line_items") or []
        if not lines:
            incomplete.add(account)
            continue
        for line in lines:
            sku = str(_get(line, "item_id") or "")
            try:
                qty = Decimal(str(_get(line, "quantity")))
                if not qty.is_finite():
                    raise InvalidOperation
            except (InvalidOperation, ValueError, TypeError):
                incomplete.add(account)
                continue
            if qty != 0:
                if not sku:
                    incomplete.add(account)
                    continue
                bought[account].add(sku)
                if qty > 0:
                    observed.add(account)
                    if when >= today-timedelta(days=90):
                        recent[account].add(sku)
    if target in incomplete or target not in observed:
        return {"reason": "Target invoice history is incomplete.", "items": []}
    peers = {key: rep for key, rep in peer_reps.items() if key in observed and key not in incomplete and recent[key]}
    if len(peers) < MIN_PEERS or len(set(peers.values())) < 2:
        return {"reason": "Not enough comparable, observed accounts for private recommendations.", "items": []}
    active = {str(x["id"]): x for x in catalog if x.get("id") and x.get("name") and x.get("active") is not False}
    buyers = defaultdict(set)
    for account in peers:
        for sku in recent[account] - bought[target]:
            if sku in active:
                buyers[sku].add(account)
    ranked = []
    for sku, members in buyers.items():
        share = len(members)/len(peers)
        if len(members) < MIN_BUYERS or len({peers[m] for m in members}) < 2 or share < .3:
            continue
        entry = active[sku]
        ranked.append((share, {"item_id": sku, "name": entry["name"], "sku": entry.get("sku") or "",
                               "signal": "Strong local adoption" if share >= .6 else "Local adoption",
                               "reason": "Purchased by comparable accounts in the last 90 days; no purchase observed here in the last 365 days."}))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["name"], pair[1]["item_id"]))
    return {"reason": None if ranked else "No qualifying placement gaps found.", "items": [v for _, v in ranked[:10]]}
