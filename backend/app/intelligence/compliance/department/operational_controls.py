"""Operational compliance controls. A recorded check is not regulatory clearance."""
from datetime import date, datetime, timezone
from decimal import Decimal
from app.intelligence.sales_ops import order_check
from app.intelligence.sales_ops.common import as_date, dec
from app.intelligence.compliance.department import confirmed, market_access, rulebook

RECALLS = "compliance_recalls"
PACKETS = "compliance_filing_packets"
TOPICS = ("brand_registration.required", "excise_return.due_rule",
          "trade_practice.gift", "trade_practice.discount", "trade_practice.promotion",
          "price_posting.required", "market_access.authorization_required")


def key(value):
    return str(value or "").strip().upper()


def read_all(db, table, company, columns="*"):
    """Explicit tenant filter and pagination. Missing/error results are not empty evidence."""
    out = []
    for offset in range(0, 100000, 500):
        data = (db.table(table).select(columns).eq("company_id", company)
                .order("id").range(offset, offset + 499).execute()).data
        if not isinstance(data, list) or any(str(row.get("company_id")) != str(company) for row in data):
            raise ValueError("Incomplete compliance evidence")
        out.extend(data)
        if len(data) < 500:
            return out
    raise ValueError("Compliance evidence exceeds safe read limit")


def open_recalls(db, company):
    return [r for r in read_all(db, RECALLS, company, "id,company_id,sku,lot_code,status")
            if r.get("status") != "closed"]


def recall_hit(recalls, sku, lot=None):
    return any(key(r.get("sku")) == key(sku) and
               (lot is None or key(r.get("lot_code")) == key(lot))
               for r in recalls if r.get("status") != "closed")


def eligibility(db, company, account, state, lines, today, registry_loader, *, on=None):
    """Single-read sources for a whole catalog/order. Return no license numbers or costs."""
    state = key(state)
    if state not in market_access.STATES:
        state = ''
    on = on or today
    try:
        licenses = [r for r in db.table("customer_licenses").select("*")
                    .eq("company_id", company).eq("account_ref", account).execute().data
                    if str(r.get("company_id")) == str(company) and str(r.get("account_ref")) == str(account)]
        license_result = order_check.check_customer_license(licenses, state, on)
        # Active without a verified identity and known expiry cannot clear this gate.
        if license_result["status"] == "ok" and not (
                license_result.get("verified") and license_result.get("expires")):
            license_result = {"status": "unknown"}
    except Exception:
        license_result = {"status": "unknown"}
    try:
        registry = registry_loader(db, company)
        resolver = confirmed.lookup(confirmed.read_own_rules(db, company), company)
    except Exception:
        registry, resolver = None, None
    try:
        recalls = open_recalls(db, company)
    except Exception:
        recalls = None
    result = []
    for line in lines:
        sku = line.get("sku") or ""
        try:
            qty = dec(line.get("qty")) or Decimal(1)
            brand = order_check.check_brand_state(registry, sku, state, max(1, int(qty)), resolver)
            brand_status = brand["status"]
        except Exception:
            brand_status = "unknown"
        parts = {"customer_license": license_result["status"], "brand_registration": brand_status,
                 "recall": "unknown" if recalls is None or not sku else "problem" if recall_hit(recalls, sku) else "ok"}
        status = "problem" if "problem" in parts.values() else "unknown" if "unknown" in parts.values() else "ok"
        result.append({"sku": sku, "status": status, "checks": parts})
    verdict = ("problem" if any(r["status"] == "problem" for r in result) else
               "unknown" if not result or any(r["status"] == "unknown" for r in result) else "ok")
    return {"verdict": verdict, "lines": result, "ship_state": state or None,
            "checked_for_date": on.isoformat(), "basis": "recorded_checks_not_regulator_clearance"}


def coverage(rules, company, state, category, now):
    code = "US-" + key(state)
    if key(state) not in market_access.STATES or category not in market_access.CATEGORIES:
        raise ValueError("Choose a valid state and category")
    out = []
    for topic in TOPICS:
        # A country-level or other state's rule is not proof of state coverage.
        exact = [r for r in rules if r.jurisdiction_code == code and r.rule_key == topic]
        res = rulebook.resolve(exact, rule_key=topic, jurisdiction_code=code, product_category=category,
                               company_id=company, now=now)
        r = res.rule
        out.append({"topic": topic, "status": "verified" if res.usable else "review" if r else "missing",
                    "rule_id": r.id if r else None, "source_url": r.source_url if r else None,
                    "last_checked_at": r.last_checked_at.isoformat() if r and r.last_checked_at else None})
    return {"state": key(state), "category": category, "topics": out, "notice": "Research coverage only; not authorization."}


def attention(db, company, today):
    """Use current records, not assumptions. Stable IDs let Lola deduplicate notices."""
    out = []
    for r in read_all(db, PACKETS, company):
        p = (r.get("payload") or {}).get("market_access")
        if not p:
            continue
        status = r.get("status")
        expiry = as_date(p.get("expires_on"))
        if status == "accepted" and expiry and (expiry-today).days <= 90:
            days = (expiry-today).days
            level = "expired" if days < 0 else "urgent" if days <= 14 else "due"
            out.append({"key": f"market-renewal:{r['id']}:{expiry}:{level}", "kind": "market_renewal",
                        "title": f"Market authorization: {p['destination_state']} {level}",
                        "detail": f"Recorded expiry {expiry}; review renewal with the agency.", "urgent": days <= 14})
        elif status == "ready_for_review":
            out.append({"key": f"market-review:{r['id']}:{r.get('updated_at')}", "kind": "market_review",
                        "title": "Interstate application needs review", "detail": "Open Compliance, Market access.", "urgent": False})
    for r in open_recalls(db, company):
        out.append({"key": f"recall:{r['id']}", "kind": "recall_hold",
                    "title": "Active recall requires attention", "detail": "Open Compliance, Recalls and verify quarantine.", "urgent": True})
    now = datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc)
    for r in confirmed.read_own_rules(db, company):
        if r.status == "verified" and not rulebook.is_usable_as_fact(r, now=now):
            out.append({"key": f"rule-review:{r.id}:{r.last_checked_at}", "kind": "rule_recheck",
                        "title": "Verified rule needs recheck", "detail": f"{r.jurisdiction_code}: {r.title or r.rule_key}. Confirm official evidence.",
                        "urgent": False})
    return sorted(out, key=lambda r: (not r["urgent"], r["key"]))
