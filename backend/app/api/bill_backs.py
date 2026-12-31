"""Supplier arrangements and bill backs.

Nothing here writes to QuickBooks: a person confirms each credit or check that
Lola finds. Bill backs that come by email, and sending one through QuickBooks,
are in bill_back_requests.py.
"""
from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api import bill_back_requests
from app.api._desk_access import desk_user
from app.api.deps import get_adapter, get_db
from app.bill_backs import core, service
from app.intelligence.pricing.sources import PricingSourceUnavailable

log = logging.getLogger(__name__)
router = APIRouter()
router.include_router(bill_back_requests.router)

EDITORS = frozenset({"owner", "manager", "pricing_billbacks"})
SETTLERS = EDITORS | {"finance_controller", "ap_specialist"}
viewer, editor, settler = desk_user(SETTLERS), desk_user(EDITORS), desk_user(SETTLERS)

Name = Annotated[str, Field(min_length=1, max_length=120)]
Money = Annotated[Decimal, Field(gt=0, le=Decimal("100000000"), decimal_places=2)]


def _guard(call):
    try:
        return call()
    except service.BillBackError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except LookupError:
        raise HTTPException(status_code=404, detail="Bill back not found") from None
    except (PricingSourceUnavailable, service.SaveFailed) as exc:
        detail = str(exc) if isinstance(exc, service.SaveFailed) else "Bill back records are unavailable. Try again"
        raise HTTPException(status_code=503, detail=detail) from None


def _clean(value: Optional[str]) -> Optional[str]:
    return " ".join("".join(c if c.isprintable() else " " for c in value).split()) or None if value is not None else None


class ArrangementIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    supplier_refs: list[Name] = Field(min_length=1, max_length=2000)
    settlement_method: Optional[Literal["credit", "check"]] = None
    pays_basis: Optional[Literal["promotion_share", "per_case", "percent_of_sales"]] = None
    pays_rate: Optional[Annotated[Decimal, Field(gt=0, lt=100000, decimal_places=4)]] = None
    claim_deadline_days: Optional[int] = Field(None, ge=1, le=730)
    usual_pay_days: Optional[int] = Field(None, ge=1, le=365)
    proof_required: list[Literal["account_list", "invoice_list", "photos", "signed_form"]] = Field(default_factory=list, max_length=4)
    contact_name: Optional[str] = Field(None, max_length=120)
    contact_email: Optional[str] = Field(None, max_length=254)
    notes: Optional[str] = Field(None, max_length=1000)
    no_bill_backs: bool = False

    _text = field_validator("contact_name", "contact_email", "notes")(lambda cls, v: _clean(v))

    @field_validator("supplier_refs")
    @classmethod
    def _names(cls, values):
        cleaned = {core.key(v): _clean(v) for v in values if _clean(v)}
        if not cleaned:
            raise ValueError("Choose a supplier")
        return list(cleaned.values())

    @field_validator("contact_email")
    @classmethod
    def _email(cls, value):
        if value and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Enter a full email address")
        return value


class PasteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=3, max_length=500_000)
    save: bool = False


class ClaimIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    promotion_id: Optional[UUID] = None
    supplier_ref: Optional[Name] = None
    title: Optional[str] = Field(None, max_length=160)
    brand: Optional[str] = Field(None, max_length=80)
    start_date: Optional[date] = None
    end_date: Optional[date] = None

    @model_validator(mode="after")
    def _complete(self):
        if self.promotion_id is None:
            if not (self.supplier_ref and self.brand and self.start_date and self.end_date):
                raise ValueError("Choose a promotion, or a supplier, brand and period")
            if not 0 <= (self.end_date - self.start_date).days <= 366:
                raise ValueError("The period must be a year or less")
        return self


class SentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sent_on: date


class ReplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: Literal["approved", "disputed"]
    approved_amount: Optional[Money] = None
    note: str = Field("", max_length=1000)


class SettleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: Literal["credit", "check"]
    amount: Money
    reference: Name
    received_on: date
    final: bool = False
    quickbooks_id: Optional[str] = Field(None, max_length=120)


class CancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=1000)


def _money(value) -> Optional[str]:
    number = core.dec(value)
    return None if number is None else str(number.quantize(core.CENT))


def _public(claim: dict, on: date) -> dict:
    keep = ("id", "claim_number", "supplier_ref", "promotion_id", "title", "period_start", "period_end", "settlement_method",
            "status", "claim_by", "sent_on", "expected_by", "status_note", "created_at", "qb_state", "qb_note", "qb_invoice_number", "qb_sent_to",
            "reminded_at", "reminders")
    remaining = core.dec(claim["claimed_amount"]) - core.dec(claim["received_amount"])
    late = claim["status"] in core.OPEN and claim.get("expected_by") and core.day(claim["expected_by"]) < on
    return {**{k: claim.get(k) for k in keep}, "cases": str(core.dec(claim["cases"]).normalize().__format__("f")),
            "terms": core.terms_text(claim["terms"]), "proof_required": claim["terms"].get("proof_required") or [],
            **{k: _money(claim.get(k)) for k in ("claimed_amount", "approved_amount", "received_amount")},
            "remaining": _money(remaining), "days_late": (on - core.day(claim["expected_by"])).days if late else 0}


@router.get("")
def list_claims(user: dict = Depends(viewer), db=Depends(get_db)):
    on = service.today()
    facts = _guard(lambda: service.overview(db, user["company_id"], on=on))
    return {
        "claims": [_public(c, on) for c in facts["claims"]], "owed": _money(facts["owed"]), "late": len(facts["late"]),
        "unclaimed": len([u for u in facts["unclaimed"] if u["ended"]]),
        "can_edit": user["role"] in EDITORS, "can_settle": user["role"] in SETTLERS,
    }


@router.get("/suppliers")
async def list_suppliers(user: dict = Depends(viewer), db=Depends(get_db), adapter=Depends(get_adapter)):
    """Every supplier we know of, and what is still unknown about each."""
    company_id = user["company_id"]
    known, promos = _guard(lambda: (service.arrangements(db, company_id), service.promotions(db, company_id)))
    names = {k: r["supplier_ref"] for k, r in known.items()}
    for promo in promos:
        if promo.get("supplier_ref"):
            names.setdefault(core.key(promo["supplier_ref"]), promo["supplier_ref"])
    needed, from_quickbooks = set(names) - set(known), True
    try:
        for name in await adapter.get_supplier_names():
            if len(name) <= 120:
                names.setdefault(core.key(name), " ".join(name.split()))
    except Exception:
        log.warning("QuickBooks suppliers unavailable")
        from_quickbooks = False
    rows = [{"supplier_ref": name, **{f: (known.get(k) or {}).get(f) for f in service.ARRANGEMENT_FIELDS},
             "pays_rate": None if not (known.get(k) or {}).get("pays_rate") else format(core.dec(known[k]["pays_rate"]).normalize(), "f"),
             "saved": k in known, "has_promotions": k in needed or any(core.key(p.get("supplier_ref")) == k for p in promos),
             "questions": [core.QUESTIONS[q] for q in core.missing(known.get(k))], "ready": bool(known.get(k)) and core.can_claim(known[k])}
            for k, name in names.items()]
    rows.sort(key=lambda r: (not r["has_promotions"], r["ready"], core.key(r["supplier_ref"])))
    return {"suppliers": rows, "quickbooks_read": from_quickbooks, "can_edit": user["role"] in EDITORS}


@router.put("/suppliers")
def save_suppliers(body: ArrangementIn, user: dict = Depends(editor), db=Depends(get_db)):
    """Save one supplier's arrangement, or the same details on many. Only the sent details change."""
    values = body.model_dump(exclude_unset=True, exclude={"supplier_refs"}, mode="json")
    if not values:
        raise HTTPException(status_code=422, detail="Choose at least one detail to save")
    values = {k: ([] if k == "proof_required" else False) if v is None and k in ("proof_required", "no_bill_backs") else v for k, v in values.items()}
    saved = _guard(lambda: service.save_arrangements(db, user["company_id"], user["sub"], [{"supplier_ref": n, **values} for n in body.supplier_refs]))
    _audit(db, user, "supplier_arrangement_saved", {"suppliers": saved, "details": sorted(values)})
    return {"saved": saved}


@router.post("/suppliers/paste")
def paste_suppliers(body: PasteIn, user: dict = Depends(editor), db=Depends(get_db)):
    """Read pasted Excel cells. Saves only when ``save`` is true, after the person has seen the preview."""
    try:
        read = core.read_table(body.text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if not read["rows"]:
        raise HTTPException(status_code=422, detail="No supplier could be read")
    if body.save:
        read["saved"] = _guard(lambda: service.save_arrangements(db, user["company_id"], user["sub"], read["rows"]))
        _audit(db, user, "supplier_arrangement_saved", {"suppliers": read["saved"], "details": ["pasted"]})
    return read


async def _sales(adapter, db, company_id: str, start: date, *, purchases: bool = False):
    from app.api.insights._brand_data import MAX_DAYS, load_brand_dataset

    days = min(max((date.today() - start).days + 1, 1), MAX_DAYS)
    return await load_brand_dataset(adapter, db, company_id, days=days, with_purchases=purchases)


def _scope(promo: dict) -> dict:
    return {"item_ids": promo.get("item_ids") or [], "brand": promo.get("brand") or ""}


@router.get("/ready")
async def ready_to_bill(user: dict = Depends(viewer), db=Depends(get_db), adapter=Depends(get_adapter)):
    """Supplier-funded promotions not billed yet, with the amount each one is worth."""
    company_id, on = user["company_id"], service.today()
    waiting = _guard(lambda: service.unclaimed(db, company_id, on=on))
    measurable = [u for u in waiting if u["ended"] and core.can_claim(u["arrangement"])]
    ds, sales_read = None, True
    if measurable:
        try:
            ds = await _sales(adapter, db, company_id, min(core.day(u["promotion"]["start_date"]) for u in measurable))
        except HTTPException:
            sales_read = False
    out = []
    for item in waiting:
        promo, amount, cases, why = item["promotion"], None, None, None
        if ds is not None and item in measurable:
            try:
                got = service.measure(ds, item["arrangement"], promo, start=core.day(promo["start_date"]), end=core.day(promo["end_date"]), **_scope(promo))
                amount, cases = _money(got["amount"]), format(got["cases"].normalize(), "f")
            except service.BillBackError as exc:
                why = str(exc)
        out.append({"promotion_id": promo["id"], "name": promo["name"], "supplier_ref": item["supplier"] or None, "start_date": promo["start_date"],
                    "end_date": promo["end_date"], "ended": item["ended"], "claim_by": item["claim_by"], "days_left": item["days_left"],
                    "amount": amount, "cases": cases, "why": why, "can_bill": bool(amount) and Decimal(amount) > 0,
                    "questions": ["Which supplier pays for it?"] if item["questions"] == ["supplier"] else [core.QUESTIONS[q] for q in item["questions"]]})
    return {"ready": out, "sales_read": sales_read, "can_edit": user["role"] in EDITORS}


class SupplierIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    promotion_id: UUID
    supplier_ref: Name


@router.post("/ready/supplier")
def set_promotion_supplier(body: SupplierIn, user: dict = Depends(editor), db=Depends(get_db)):
    """Say which supplier pays for a promotion that has none recorded."""
    rows = _guard(lambda: service._write(
        db.table("brand_promotions").update({"supplier_ref": _clean(body.supplier_ref)}).eq("company_id", user["company_id"])
        .eq("id", str(body.promotion_id)).is_("supplier_ref", "null")))
    _audit(db, user, "promotion_supplier_set", {"promotion_id": str(body.promotion_id)})
    return {"saved": len(rows)}


@router.post("/claims")
async def create_claim(body: ClaimIn, user: dict = Depends(editor), db=Depends(get_db), adapter=Depends(get_adapter)):
    company_id = user["company_id"]
    promo = None
    if body.promotion_id:
        promo = next((p for p in _guard(lambda: service.promotions(db, company_id)) if str(p["id"]) == str(body.promotion_id)), None)
        if promo is None:
            raise HTTPException(status_code=404, detail="That supplier-funded promotion was not found")
        supplier, title = str(promo.get("supplier_ref") or "").strip(), promo["name"]
        start, end, scope = core.day(promo["start_date"]), core.day(promo["end_date"]), _scope(promo)
    else:
        supplier, brand = _clean(body.supplier_ref) or "", _clean(body.brand) or ""
        title, start, end, scope = _clean(body.title) or brand, body.start_date, body.end_date, {"item_ids": [], "brand": brand}
    arrangement = _guard(lambda: service.arrangements(db, company_id)).get(core.key(supplier))
    if not supplier or not core.can_claim(arrangement) or (arrangement or {}).get("no_bill_backs"):
        raise HTTPException(status_code=409, detail="First save how this supplier pays: credit or check, and how much")
    if end >= service.today():
        raise HTTPException(status_code=409, detail="This period has not ended yet. Bill it the day after it ends")
    ds = await _sales(adapter, db, company_id, start)

    def make():
        measured = service.measure(ds, arrangement, promo, start=start, end=end, **scope)
        return service.create_claim(db, company_id, user["sub"], supplier=supplier, arrangement=arrangement, title=title, start=start, end=end,
                                    measured=measured, promotion_id=str(promo["id"]) if promo else None)
    saved = _guard(make)
    _audit(db, user, "bill_back_created", {"claim_id": str(saved["id"])})
    return _public(saved, service.today())


@router.get("/claims/{claim_id}")
def read_claim(claim_id: UUID, user: dict = Depends(viewer), db=Depends(get_db)):
    company_id = user["company_id"]
    claim = _guard(lambda: service.claim(db, company_id, str(claim_id)))
    paid = [r for r in _guard(lambda: service.settlements(db, company_id)) if str(r["claim_id"]) == str(claim_id)]
    try:
        company = db.table("companies").select("id,name").eq("id", company_id).limit(1).execute().data[0]["name"]
    except Exception:
        company = ""
    arrangement = _guard(lambda: service.arrangements(db, company_id)).get(core.key(claim["supplier_ref"])) or {}
    try:
        from app.bill_backs import requests, send
        sending, _ = send.allowed(db, company_id, requests.read_settings(db, company_id))
    except Exception:
        sending = False
    return {**_public(claim, service.today()), "can_send": sending, "evidence": claim["evidence"], "letter": core.letter(claim, company),
            "contact_name": arrangement.get("contact_name"), "contact_email": arrangement.get("contact_email"),
            "payments": [{"method": p["method"], "amount": _money(p["amount"]), "reference": p["reference"], "received_on": p["received_on"]} for p in paid]}


async def _received(adapter, claim: dict) -> list[dict]:
    try:
        paid = await _paid_on_invoice(adapter, claim)
        return paid + await adapter.get_supplier_money_received(core.day(claim["sent_on"]) - timedelta(days=7))
    except Exception:
        log.warning("Supplier payments unavailable")
        raise HTTPException(status_code=503, detail="QuickBooks could not be read. You can record the payment yourself") from None


async def _paid_on_invoice(adapter, claim: dict) -> list[dict]:
    """What QuickBooks already shows as paid on this bill back's own invoice."""
    if not claim.get("qb_invoice_id"):
        return []
    invoice = await adapter.supplier_invoices().read_bill_back_invoice(claim["qb_invoice_id"])
    paid = invoice["total"] - invoice["balance"]
    if paid <= 0:
        return []
    return [{"kind": claim["settlement_method"], "id": f"invoice-{invoice['id']}", "date": service.today().isoformat(), "supplier": claim["supplier_ref"],
             "reference": f"Invoice {invoice['number']}, {core.show(paid)} paid", "memo": claim["claim_number"], "amount": str(paid)}]


@router.get("/claims/{claim_id}/payments")
async def find_payments(claim_id: UUID, user: dict = Depends(settler), db=Depends(get_db), adapter=Depends(get_adapter)):
    """Credits and checks in QuickBooks that look like payment of this bill back."""
    claim = _guard(lambda: service.claim(db, user["company_id"], str(claim_id)))
    if not claim.get("sent_on"):
        return {"matches": []}
    received = await _received(adapter, claim)
    return {"matches": _guard(lambda: service.suggested_payments(db, user["company_id"], claim, received))}


@router.post("/claims/{claim_id}/sent")
def mark_sent(claim_id: UUID, body: SentIn, user: dict = Depends(editor), db=Depends(get_db)):
    if body.sent_on > service.today():
        raise HTTPException(status_code=422, detail="The sent date cannot be in the future")
    company_id = user["company_id"]
    current = _guard(lambda: service.claim(db, company_id, str(claim_id)))
    moved = _guard(lambda: service.move(db, company_id, str(claim_id), ("draft",), service.sent_values(current, body.sent_on)))
    _audit(db, user, "bill_back_sent", {"claim_id": str(claim_id)})
    return {"status": moved["status"], "expected_by": moved["expected_by"]}


@router.post("/claims/{claim_id}/reply")
def supplier_reply(claim_id: UUID, body: ReplyIn, user: dict = Depends(editor), db=Depends(get_db)):
    company_id = user["company_id"]
    current = _guard(lambda: service.claim(db, company_id, str(claim_id)))
    if body.approved_amount is not None and body.approved_amount > core.dec(current["claimed_amount"]):
        raise HTTPException(status_code=422, detail="The approved amount cannot be more than the bill back")
    if body.answer == "disputed" and len(body.note.strip()) < 3:
        raise HTTPException(status_code=422, detail="Write what the supplier disputes")
    values = {"status": body.answer, "status_note": _clean(body.note) or ""}
    if body.answer == "approved":
        values["approved_amount"] = str(body.approved_amount or core.dec(current["claimed_amount"]))
    _guard(lambda: service.move(db, company_id, str(claim_id), ("sent", "approved", "disputed"), values))
    _audit(db, user, f"bill_back_{body.answer}", {"claim_id": str(claim_id)})
    return {"status": body.answer}


@router.post("/claims/{claim_id}/payment")
async def record_payment(claim_id: UUID, body: SettleIn, user: dict = Depends(settler), db=Depends(get_db), adapter=Depends(get_adapter)):
    if body.received_on > service.today():
        raise HTTPException(status_code=422, detail="The date cannot be in the future")
    source_total = None
    if body.quickbooks_id:
        # Read the document again: its value comes from QuickBooks, never from the form.
        claim = _guard(lambda: service.claim(db, user["company_id"], str(claim_id)))
        received = await _received(adapter, claim) if claim.get("sent_on") else []
        found = next((r for r in received if r["kind"] == body.method and r["id"] == body.quickbooks_id), None)
        source_total = core.dec(found["amount"]) if found else None
        if source_total is None:
            raise HTTPException(status_code=409, detail="That credit or check was not found in QuickBooks. Look for payments again")
    return _guard(lambda: service.settle(
        db, user["company_id"], user["sub"], str(claim_id), method=body.method, amount=body.amount, reference=_clean(body.reference) or "",
        received_on=body.received_on, final=body.final, source_id=body.quickbooks_id, source_total=source_total))


@router.post("/claims/{claim_id}/close")
def close_short(claim_id: UUID, body: CancelIn, user: dict = Depends(editor), db=Depends(get_db)):
    """Accept a part payment as final. The unpaid difference stays on record."""
    _guard(lambda: service.move(db, user["company_id"], str(claim_id), ("part_paid",), {"status": "short_paid", "status_note": _clean(body.reason) or ""}))
    _audit(db, user, "bill_back_closed_short", {"claim_id": str(claim_id)})
    return {"status": "short_paid"}


@router.post("/claims/{claim_id}/cancel")
def cancel_claim(claim_id: UUID, body: CancelIn, user: dict = Depends(editor), db=Depends(get_db)):
    _guard(lambda: service.move(db, user["company_id"], str(claim_id), ("draft", "sent", "approved", "disputed"),
                                {"status": "cancelled", "status_note": _clean(body.reason) or ""}))
    _audit(db, user, "bill_back_cancelled", {"claim_id": str(claim_id)})
    return {"status": "cancelled"}


def _audit(db, user: dict, event: str, metadata: dict) -> None:
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=user["company_id"], event_type=event, actor_id=user.get("sub"), capability="bill_backs",
                          path_used="api", metadata=metadata)
    except Exception:
        log.warning("Bill back audit event unavailable")
