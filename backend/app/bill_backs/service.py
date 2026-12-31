"""Reads and writes for supplier bill backs. Every query is limited to one company."""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from app.bill_backs import core
from app.intelligence.pricing.sources import read_all

log = logging.getLogger(__name__)

ARRANGEMENT_FIELDS = ("settlement_method", "pays_basis", "pays_rate", "claim_deadline_days", "usual_pay_days", "proof_required",
                      "contact_name", "contact_email", "notes", "no_bill_backs")
_ARRANGEMENT = "company_id,supplier_ref," + ",".join(ARRANGEMENT_FIELDS) + ",updated_at"
_CLAIM = ("id,company_id,claim_number,supplier_ref,promotion_id,title,period_start,period_end,settlement_method,terms,cases,"
          "claimed_amount,approved_amount,received_amount,status,claim_by,sent_on,expected_by,status_note,created_at,request_id,"
          "qb_state,qb_note,qb_started_at,qb_invoice_id,qb_invoice_number,qb_files,qb_sent_to,reminded_at,reminders")
_PROMOTION = ("id,company_id,name,brand,item_ids,kind,start_date,end_date,allowance_per_case,fixed_cost,supplier_funded,"
              "supplier_ref,status")
_SETTLEMENT = "id,company_id,claim_id,method,amount,reference,source_id,received_on,created_at"


class BillBackError(RuntimeError):
    """Something the person can fix. The text is safe to show."""


class SaveFailed(RuntimeError):
    """A write was not confirmed."""


def today() -> date:
    return datetime.now(timezone.utc).date()


def _write(query) -> list[dict]:
    try:
        rows = query.execute().data
    except Exception as exc:
        log.warning("Bill back write failed")
        raise SaveFailed("It could not be saved; nothing changed") from exc
    if not isinstance(rows, list) or not rows:
        raise SaveFailed("The save could not be confirmed")
    return rows


def arrangements(db, company_id: str) -> dict[str, dict]:
    return {core.key(r["supplier_ref"]): r for r in read_all(db, "supplier_arrangements", _ARRANGEMENT, company_id, order="supplier_ref")}


def promotions(db, company_id: str) -> list[dict]:
    rows = read_all(db, "brand_promotions", _PROMOTION, company_id, order="id")
    return [r for r in rows if r.get("supplier_funded") and r.get("status") != "cancelled"]


def claims(db, company_id: str) -> list[dict]:
    return sorted(read_all(db, "bill_back_claims", _CLAIM, company_id, order="id"), key=lambda c: str(c.get("created_at")), reverse=True)


def claim(db, company_id: str, claim_id: str) -> dict:
    rows = read_all(db, "bill_back_claims", _CLAIM + ",evidence", company_id, filters=(("eq", "id", claim_id),), order="id")
    if len(rows) != 1:
        raise LookupError("Bill back not found")
    return rows[0]


def settlements(db, company_id: str) -> list[dict]:
    return read_all(db, "bill_back_settlements", _SETTLEMENT, company_id, order="id")


def save_arrangements(db, company_id: str, actor: str, rows: list[dict]) -> int:
    """Set only the given details on each supplier; everything else is kept."""
    known = arrangements(db, company_id)
    prepared = []
    for row in rows:
        old = known.get(core.key(row["supplier_ref"]))
        merged: dict[str, Any] = {f: (old or {}).get(f) for f in ARRANGEMENT_FIELDS}
        merged["proof_required"] = merged["proof_required"] or []
        merged["no_bill_backs"] = bool(merged["no_bill_backs"])
        merged.update({f: v for f, v in row.items() if f in ARRANGEMENT_FIELDS})
        rate = core.dec(merged["pays_rate"])
        if merged["pays_basis"] in ("promotion_share", "percent_of_sales") and rate is not None and rate > 100:
            raise BillBackError(f"{row['supplier_ref']}: a percent cannot be more than 100")
        prepared.append({**merged, "company_id": company_id, "supplier_ref": (old or row)["supplier_ref"], "updated_by": actor,
                         "updated_at": datetime.now(timezone.utc).isoformat()})
    saved = _write(db.table("supplier_arrangements").upsert(prepared, on_conflict="company_id,supplier_ref"))
    if len(saved) != len(prepared) or any(str(r.get("company_id")) != str(company_id) for r in saved):
        raise SaveFailed("The save could not be confirmed")
    return len(saved)


def unclaimed(db, company_id: str, *, on: date) -> list[dict]:
    """Supplier-funded promotions that have started and have no bill back yet."""
    claimed = {str(c["promotion_id"]) for c in claims(db, company_id) if c.get("promotion_id") and c["status"] != "cancelled"}
    known, out = arrangements(db, company_id), []
    for promo in promotions(db, company_id):
        start, end = core.day(promo["start_date"]), core.day(promo["end_date"])
        if str(promo["id"]) in claimed or start > on:
            continue
        supplier = str(promo.get("supplier_ref") or "").strip()
        arrangement = known.get(core.key(supplier)) if supplier else None
        if arrangement and arrangement.get("no_bill_backs"):
            continue
        deadline = core.claim_by(arrangement, end)
        out.append({"promotion": promo, "supplier": supplier, "arrangement": arrangement, "ended": end < on, "claim_by": deadline,
                    "days_left": (deadline - on).days if deadline else None,
                    "questions": core.missing(arrangement) if supplier else ["supplier"]})
    return sorted(out, key=lambda u: (not u["ended"], u["claim_by"] or date.max))


def terms_for(arrangement: dict, promo: Optional[dict]) -> dict:
    terms = {k: arrangement.get(k) for k in ("pays_basis", "proof_required", "claim_deadline_days", "usual_pay_days")}
    terms["pays_rate"] = str(arrangement["pays_rate"])
    if arrangement["pays_basis"] == "promotion_share":
        if not promo:
            raise BillBackError("This supplier pays a share of a promotion, so choose the promotion")
        terms.update(allowance_per_case=str(promo.get("allowance_per_case") or 0), fixed_cost=str(promo.get("fixed_cost") or 0))
    return terms


def measure(ds, arrangement: dict, promo: Optional[dict], *, start: date, end: date, item_ids=(), brand="") -> dict:
    """Cases, sales and the amount due, straight from the QuickBooks invoices in ``ds``."""
    if start < ds.window_start:
        raise BillBackError("This period is older than the sales history Lion BI can read")
    lost = {"brand_overrides_unavailable", "brand_hints_unavailable"} & set(ds.gaps)
    if brand and lost:
        raise BillBackError("The list of which products belong to each brand could not be read, so the amount could be too low. Try again later")
    terms = terms_for(arrangement, promo)
    lines = core.evidence(ds, start=start, end=end, item_ids=item_ids, brand=brand)
    cases, net = core.totals(lines)
    return {"terms": terms, "lines": lines, "cases": cases, "net_sales": net, "amount": core.amount(terms, cases, net)}


def create_claim(db, company_id: str, actor: str, *, supplier: str, arrangement: dict, title: str, start: date, end: date,
                 measured: dict, promotion_id: Optional[str]) -> dict:
    if measured["amount"] <= 0 or measured["cases"] <= 0 and measured["terms"]["pays_basis"] != "promotion_share":
        raise BillBackError("No sales were found in QuickBooks for this period, so there is nothing to bill")
    if len(measured["lines"]) > 5000:
        raise BillBackError("This bill back has more than 5,000 invoice lines. Split it into shorter periods")
    if end >= today():
        raise BillBackError("This period has not ended yet. Bill it the day after it ends")
    if promotion_id is None:
        for other in claims(db, company_id):
            if (other["status"] != "cancelled" and core.key(other["supplier_ref"]) == core.key(supplier) and not other.get("promotion_id")
                    and core.day(other["period_start"]) <= end and core.day(other["period_end"]) >= start and other["title"].casefold() == title.casefold()):
                raise BillBackError(f"{other['claim_number']} already bills “{title}” for part of this period")
    identity = str(uuid.uuid4())
    row = {
        "id": identity, "company_id": company_id, "claim_number": f"BB-{identity[:8].upper()}", "supplier_ref": supplier,
        "promotion_id": promotion_id, "title": title[:160], "period_start": start.isoformat(), "period_end": end.isoformat(),
        "settlement_method": arrangement["settlement_method"], "terms": measured["terms"],
        "evidence": [{**l, "cases": str(l["cases"]), "net_sales": str(l["net_sales"])} for l in measured["lines"]],
        "cases": str(measured["cases"]), "claimed_amount": str(measured["amount"]), "created_by": actor,
        "claim_by": d.isoformat() if (d := core.claim_by(arrangement, end)) else None,
    }
    try:
        saved = db.table("bill_back_claims").insert(row).execute().data
    except Exception as exc:
        if "bill_back_claims_one_per_promotion" in str(exc):
            raise BillBackError("This promotion already has a bill back") from exc
        log.warning("Bill back write failed")
        raise SaveFailed("The bill back could not be saved; nothing changed") from exc
    if not saved or str(saved[0].get("company_id")) != str(company_id):
        raise SaveFailed("The save could not be confirmed")
    return saved[0]


def create_from_request(db, company_id: str, actor: str, request: dict, supplier: str, arrangement: dict) -> dict:
    """A bill back for one supplier, from the lines a person reviewed. The amounts are the ones on the request."""
    result = request["result"]
    lines = [line for line in result["lines"] if not line.get("removed") and core.key(line["supplier"]) == core.key(supplier)]
    total = sum((core.dec(line["amount"]) for line in lines), Decimal("0"))
    if not lines or total <= 0:
        raise BillBackError("There is nothing to bill this supplier")
    identity = str(uuid.uuid4())
    end = core.day(result["end"])
    row = {
        "id": identity, "company_id": company_id, "claim_number": f"BB-{identity[:8].upper()}", "supplier_ref": supplier, "promotion_id": None,
        "request_id": request["id"], "title": (result["program"] or f"Bill back {supplier}")[:160], "period_start": result["start"],
        "period_end": result["end"], "settlement_method": arrangement["settlement_method"],
        "terms": {"pays_basis": "as_submitted", "pays_rate": "0", "proof_required": arrangement.get("proof_required") or [],
                  "usual_pay_days": arrangement.get("usual_pay_days")},
        "evidence": [{"invoice": line["invoice"], "date": line["date"], "account": line["account"], "product": line["product"],
                      "cases": line["cases"] or "0", "net_sales": "0", "amount": line["amount"]} for line in lines],
        "cases": str(sum((core.dec(line["cases"]) or Decimal("0") for line in lines), Decimal("0"))), "claimed_amount": str(total), "created_by": actor,
        "claim_by": d.isoformat() if (d := core.claim_by(arrangement, end)) else None}
    try:
        saved = db.table("bill_back_claims").insert(row).execute().data
    except Exception as exc:
        if "bill_back_claims_one_per_request" in str(exc):
            raise BillBackError("This request already has a bill back for this supplier") from exc
        log.warning("Bill back write failed")
        raise SaveFailed("The bill back could not be saved; nothing changed") from exc
    if not saved or str(saved[0].get("company_id")) != str(company_id):
        raise SaveFailed("The save could not be confirmed")
    return saved[0]


def move(db, company_id: str, claim_id: str, allowed: tuple[str, ...], values: dict) -> dict:
    """Change a claim's status, only from the statuses that allow it."""
    current = claim(db, company_id, claim_id)
    if current["status"] not in allowed:
        raise BillBackError("This bill back has already moved on. Refresh the page")
    rows = _write(db.table("bill_back_claims").update({**values, "updated_at": datetime.now(timezone.utc).isoformat()})
                  .eq("company_id", company_id).eq("id", claim_id).eq("status", current["status"]))
    from app.leadership.assignments import wake
    wake(db, company_id, "claim", claim_id)
    return rows[0]


def sent_values(current: dict, sent_on: date) -> dict:
    wait = (current.get("terms") or {}).get("usual_pay_days") or 30
    return {"status": "sent", "sent_on": sent_on.isoformat(), "expected_by": (sent_on + timedelta(days=int(wait))).isoformat()}


_SETTLE_ERRORS = {
    "BILL_BACK_TOO_MUCH": "That is more than the amount still owed",
    "BILL_BACK_SOURCE_USED": "This credit or check does not have that much left. Part of it was already used on another bill back",
    "BILL_BACK_NOT_OPEN": "Mark this bill back as sent before recording a payment",
    "BILL_BACK_NOT_FOUND": "Bill back not found",
    "bill_back_settlements_once": "This credit or check was already recorded on this bill back",
}


def settle(db, company_id: str, actor: str, claim_id: str, *, method: str, amount: Decimal, reference: str, received_on: date,
           final: bool, source_id: Optional[str] = None, source_total: Optional[Decimal] = None) -> dict:
    try:
        result = db.rpc("settle_bill_back_claim", {
            "p_company_id": company_id, "p_claim_id": claim_id, "p_actor": actor, "p_method": method, "p_amount": str(amount),
            "p_reference": reference, "p_received_on": received_on.isoformat(), "p_final": final, "p_source_id": source_id,
            "p_source_total": None if source_total is None else str(source_total),
        }).execute().data
    except Exception as exc:
        for code, text in _SETTLE_ERRORS.items():
            if code in str(exc):
                raise BillBackError(text) from exc
        log.warning("Bill back settlement failed")
        raise SaveFailed("The payment could not be saved; nothing changed") from exc
    if not isinstance(result, dict) or not result.get("status"):
        raise SaveFailed("The payment could not be confirmed")
    from app.leadership.assignments import wake
    wake(db, company_id, "claim", claim_id)
    return result


def suggested_payments(db, company_id: str, current: dict, received: list[dict]) -> list[dict]:
    used: dict[tuple[str, str], Decimal] = {}
    for row in settlements(db, company_id):
        if row.get("source_id"):
            spot = (row["method"], str(row["source_id"]))
            used[spot] = used.get(spot, Decimal(0)) + core.dec(row["amount"])
    return core.matches(current, received, used)


def overview(db, company_id: str, *, on: date) -> dict:
    """Short facts for Lola and the daily check; no QuickBooks read."""
    rows = claims(db, company_id)
    open_rows = [c for c in rows if c["status"] in core.OPEN]
    owed = sum((core.dec(c["claimed_amount"]) - core.dec(c["received_amount"]) for c in open_rows), Decimal(0))
    late = [c for c in open_rows if c.get("expected_by") and core.day(c["expected_by"]) < on]
    return {"claims": rows, "owed": owed, "late": late, "unclaimed": unclaimed(db, company_id, on=on)}
