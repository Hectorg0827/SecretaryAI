"""Market-access case management; never a legal entitlement or regulator submission."""
from datetime import date, timedelta
import re
from urllib.parse import urlsplit

STATES = tuple("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split())
PROGRAMS = ("out_of_state_supplier", "nonresident_vendor", "certificate_of_compliance",
            "state_importer", "state_wholesaler", "other")
CATEGORIES = ("beer", "wine", "spirits", "non_alcoholic", "hemp_thc")
# Research starting points, NOT a determination that the program applies.
SOURCES = {
    "MA": "https://www.mass.gov/how-to/apply-for-a-certificate-of-compliance-abcc",
    "NC": "https://www.abc.nc.gov/permits/commercial-permits/commercial-permit-types",
    "OH": "https://com.ohio.gov/divisions-and-programs/liquor-control/beer-and-wine/what-we-do",
    "VA": "https://www.abc.virginia.gov/licenses/val/definitions/beer-importer",
    "NY": "https://sla.ny.gov/",
}
AGENCY_DIRECTORY = 'https://www.ttb.gov/business-central/alcohol-beverage-control-boards/'

_MARKET_QUESTION = re.compile(r'\b(?:market[- ]access|out[- ]of[- ]state (?:authorized )?(?:vendors?|suppliers?|permits?|authorizations?)|non[- ]?resident (?:vendors?|suppliers?|permits?|licenses?)|certificate of compliance|interstate (?:permits?|licenses?|authorizations?)|proveedor no residente|permiso interestatal)\b', re.I)


def is_market_question(question: str) -> bool:
    return bool(_MARKET_QUESTION.search(question or ''))


CHECKLIST = {
    "scope": "Confirm the exact agency program, business activity, product category and receiving-party eligibility",
    "entity": "Review entity registration, home-state and federal permits; document exemptions if applicable",
    "documents": "Review agency form, supporting documents, signatures and any bond",
    "obligations": "Confirm fees, filing method, renewal and ongoing registration/reporting obligations",
}

def https_evidence(value: str) -> bool:
    try:
        u = urlsplit(value)
        return (u.scheme == "https" and bool(u.hostname) and not u.username and not u.password
                and not any(c.isspace() for c in value))
    except ValueError:
        return False

def scope(home: str, destination: str, program: str, category: str, activity: str) -> dict:
    home, destination = home.upper(), destination.upper()
    if home not in STATES or destination not in STATES or home == destination:
        raise ValueError("Choose different valid US home and destination jurisdictions")
    if program not in PROGRAMS or category not in CATEGORIES or not activity.strip():
        raise ValueError("Choose program, product category and describe intended activity")
    return {"home_state": home, "destination_state": destination, "program": program,
            "category": category, "activity": activity.strip()}

def review(source_url: str, checklist: list[str], note: str) -> dict:
    if not https_evidence(source_url) or set(checklist) != set(CHECKLIST) or len(note.strip()) < 10:
        raise ValueError("Attach official HTTPS guidance, complete every review item and explain scope")
    return {"source_url": source_url, "checklist": sorted(set(checklist)), "review_note": note.strip()}

def acceptance(reference: str, evidence: str, issued: date | None, expires: date | None,
               perpetual: bool, today: date) -> dict:
    if not reference.strip() or not https_evidence(evidence) or issued is None or issued > today:
        raise ValueError("Record authorization number, evidence link and actual issue date")
    if (expires is not None and (perpetual or expires < issued)) or (expires is None and not perpetual):
        raise ValueError("Enter expiry or explicitly attest that there is no expiry")
    return {"authorization_number": reference.strip(), "certificate_url": evidence,
            "issued_on": issued.isoformat(), "expires_on": expires.isoformat() if expires else None,
            "no_expiry_attested": perpetual}

def public_case(row: dict, today: date) -> dict:
    payload = row["payload"]["market_access"]
    result = {k: row.get(k) for k in ("id", "status", "created_at", "updated_at", "submitted_reference")}
    result.update({k: v for k, v in payload.items() if k not in ("last_actor", "last_note", "request_id")})
    result["renewal"] = None
    if row["status"] == "accepted" and payload.get("expires_on"):
        days = (date.fromisoformat(payload["expires_on"]) - today).days
        result["renewal"] = {"days_left": days, "level": "expired" if days < 0 else "due_soon" if days <= 90 else "recorded"}
    result["filing_route"] = filing_route(payload["destination_state"], payload["program"], payload["category"])
    result["clearance"] = "not_determined"
    return result

def calendar_entries(row: dict) -> list[dict]:
    p = row.get("payload", {}).get("market_access")
    if not p or row.get("status") != "accepted" or not p.get("expires_on"):
        return []
    expiry = date.fromisoformat(p["expires_on"])
    return [{"date": when.isoformat(), "title": f"{title}: {p['destination_state']} {p['program'].replace('_', ' ')}",
             "kind": kind, "source_type": "filing_packet", "source_id": row["id"],
             "verified_deadline": False, "owner_entered": True}
            for when, title, kind in ((expiry, "Recorded authorization expiry", "license_expiry"),
                                      (expiry - timedelta(days=90), "Start renewal", "renewal_reminder"))]

def reconcile_catalog(products: list[dict], registry: list[dict]) -> dict:
    from collections import Counter
    def sku(row):
        return str(row.get("sku") or "").strip().upper()
    active = [p for p in products if p.get("active", True)]
    registry_counts = Counter(sku(p) for p in registry if sku(p))
    catalog_counts = Counter(sku(p) for p in active if sku(p))
    results = []
    for p in active:
        key = sku(p)
        state = ("missing_sku" if not key else "duplicate_sku" if catalog_counts[key] > 1 or registry_counts[key] > 1
                 else "matched" if registry_counts[key] == 1 else "missing_registry")
        results.append({"item_id": str(p["id"]), "name": str(p.get("name") or ""), "sku": key, "status": state})
    return {"count": len(results), "matched": sum(r["status"] == "matched" for r in results),
            "products": sorted(results, key=lambda r: (r["status"] == "matched", r["name"].casefold()))}

def case_summary(applications: list[dict]) -> dict:
    """Bounded data-only intelligence for the control center and Lola."""
    from collections import Counter
    counts = Counter(a["status"] for a in applications)
    attention = [a for a in applications if a.get("renewal") and a["renewal"]["level"] != "recorded"]
    ordered = sorted(applications, key=lambda a: (
        0 if a.get("renewal") and a["renewal"]["level"] != "recorded" else 1 if a["status"] == "ready_for_review" else 2,
        str(a.get("created_at") or "")))
    return {"count": len(applications), "status_counts": dict(counts),
            "renewal_attention": len(attention),
            "cases": [{k: a.get(k) for k in ("home_state", "destination_state", "program", "category", "status", "renewal")}
                      for a in ordered[:20]],
            "truncated": len(ordered) > 20, "clearance": "not_determined",
            "agency_directory": AGENCY_DIRECTORY}


def filing_route(destination: str, program: str, category: str) -> dict:
    """Official handoff, not an API or automatic submission. Scope remains for human review."""
    if destination == "MA" and program == "certificate_of_compliance" and category in ("beer", "wine", "spirits"):
        return {"mode": "guided_online", "agency": "Massachusetts ABCC",
                "url": SOURCES["MA"], "steps": [
                    "Open the official ABCC instructions and select the applicable certificate.",
                    "Prepare the federal and home-state license evidence requested by ABCC.",
                    "Review entity, signatures, fees and supporting documents against the current agency instructions.",
                    "Submit in the agency's portal yourself; record the actual receipt in Lion BI."]}
    if destination == "NC" and program in ("out_of_state_supplier", "nonresident_vendor") and category in ("beer", "wine"):
        return {"mode": "guided_form", "agency": "North Carolina ABC Commission",
                "url": "https://aps.abc.nc.gov/PermitType",
                "instructions": "https://www.abc.nc.gov/permits/commercial-permit-information",
                "steps": ["Confirm the applicable malt beverage or wine nonresident vendor permit.",
                          "Select the current permit application and review the official commercial permit instructions.",
                          "Complete the agency form and supporting evidence; submit by the agency's specified method.",
                          "Record the actual receipt and later the agency's disposition in Lion BI."]}
    return {"mode": "research_required", "agency": "State alcohol regulator",
            "url": SOURCES.get(destination, AGENCY_DIRECTORY),
            "steps": ["Confirm the correct program and filing method with the regulator before applying."]}
