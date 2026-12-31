"""Bill backs that come in by email: review, complete the documents, approve and send.

Nothing reaches a supplier or QuickBooks without a person pressing "Approve and
send" on that one bill back. Emails that ask for documents or follow up go to
Pending Approvals first.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date
from typing import Annotated, Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.api._desk_access import desk_user
from app.api.deps import get_adapter, get_db
from app.bill_backs import core, files, requests, send, service
from app.connectors.errors import QuickBooksNotConnected
from app.intelligence.sales_ops.common import clean, dec
from app.order_entry.read import MAX_FILE, Unreadable

log = logging.getLogger(__name__)
router = APIRouter()
EDITORS = frozenset({"owner", "manager", "pricing_billbacks"})
editor, admin = desk_user(EDITORS), desk_user(frozenset({"owner", "manager"}))
Name = Annotated[str, Field(min_length=1, max_length=120)]
Email = Annotated[str, Field(min_length=5, max_length=254, pattern=r"^[^@,;<>\s]{1,64}@[^@,;<>\s]+\.[^@,;<>\s]+$")]
_LOST = "Bill back requests could not be read. Try again in a minute"


def _audit(db, user: dict, event: str, metadata: dict) -> None:
    from app.api.bill_backs import _audit as write
    write(db, user, event, metadata)


def _read(call, detail: str = _LOST):
    try:
        return call()
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("Bill back request storage failed (%s)", type(exc).__name__)
        raise HTTPException(503, detail) from exc


def _request(db, user: dict, request_id: str, *, open_only: bool = True) -> dict:
    try:
        uuid.UUID(request_id)
    except ValueError:
        raise HTTPException(404, "Request not found") from None
    found = _read(lambda: requests.rows(db.table("bill_back_requests").select("*").eq("company_id", user["company_id"]).eq("id", request_id).execute()))
    if not found:
        raise HTTPException(404, "Request not found")
    if open_only and found[0]["status"] not in ("review", "waiting"):
        raise HTTPException(409, "This request is already finished. Refresh the page")
    return found[0]


async def _books(db, user: dict, adapter) -> requests.Books:
    try:
        return await requests.Books.load(db, user["company_id"], adapter)
    except QuickBooksNotConnected:
        raise
    except Exception as exc:
        log.warning("QuickBooks unavailable for bill backs (%s)", type(exc).__name__)
        raise HTTPException(503, "QuickBooks could not be read; nothing was changed. Try again in a minute") from exc


def _company(db, company_id: str) -> str:
    try:
        return db.table("companies").select("id,name").eq("id", company_id).limit(1).execute().data[0]["name"] or ""
    except Exception:
        return ""


def _public(request: dict, documents: list[dict], claims: list[dict]) -> dict:
    keep = ("id", "source", "sender_name", "sender_email", "subject", "raw_excerpt", "asked", "result", "warnings", "status", "documents_asked_at", "created_at")
    return {**{k: request.get(k) for k in keep}, "code": requests.code_of(request["id"]),
            "documents": [{k: d[k] for k in ("id", "file_name", "kind", "size_bytes")} | {"goes_to": d.get("goes_to") or ""} for d in documents],
            "claims": [{"id": c["id"], "claim_number": c["claim_number"], "supplier": c["supplier_ref"], "qb_state": c.get("qb_state") or "none",
                        "status": c["status"], "note": c.get("qb_note") or "", "invoice": c.get("qb_invoice_number")} for c in claims]}


def _one(db, company_id: str, request: dict) -> dict:
    claims = [c for c in service.claims(db, company_id) if str(c.get("request_id")) == str(request["id"]) and c["status"] != "cancelled"]
    return _public(request, requests.documents_of(db, company_id, request["id"]), claims)


@router.get("/requests")
def list_requests(user: dict = Depends(editor), db=Depends(get_db)):
    company_id = user["company_id"]

    def load():
        open_rows = requests.rows(db.table("bill_back_requests").select("*").eq("company_id", company_id).in_("status", ("review", "waiting"))
                                  .order("created_at", desc=True).limit(200).execute())
        by_request: dict[str, list] = {}
        for c in service.claims(db, company_id):
            if c.get("request_id") and c["status"] != "cancelled":
                by_request.setdefault(str(c["request_id"]), []).append(c)
        settings = requests.read_settings(db, company_id)
        ok, why = send.allowed(db, company_id, settings)
        entry = requests.rows(db.table("order_entry_settings").select("collect_on,collect_times").eq("company_id", company_id).execute())
        return {"requests": [_public(r, requests.documents_of(db, company_id, r["id"]), by_request.get(str(r["id"]), [])) for r in open_rows],
                "settings": {k: settings[k] for k in ("read_email", "send_on", "qb_account_id", "qb_account_name")}, "sending": {"on": ok, "why": why},
                "gathering": entry[0] if entry else {"collect_on": False, "collect_times": []}, "can_edit_settings": user["role"] in ("owner", "manager")}
    return _read(load)


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    read_email: bool
    send_on: bool
    qb_account_id: Optional[str] = Field(None, max_length=40, pattern=r"^\d*$")


@router.get("/requests/accounts")
async def income_accounts(user: dict = Depends(admin), adapter=Depends(get_adapter)):
    """QuickBooks income accounts a bill back can go to."""
    qb = adapter.supplier_invoices()
    if qb is None:
        raise HTTPException(409, "This works with QuickBooks Online only")
    try:
        return {"accounts": await qb.get_income_accounts()}
    except Exception as exc:
        log.warning("Income accounts unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "The accounts could not be read from QuickBooks") from exc


@router.put("/requests/settings")
async def save_settings(body: SettingsIn, user: dict = Depends(admin), adapter=Depends(get_adapter), db=Depends(get_db)):
    name = None
    if body.qb_account_id:
        found = [a for a in (await income_accounts(user, adapter))["accounts"] if a["id"] == body.qb_account_id]
        if not found:
            raise HTTPException(422, "Choose one of the income accounts in QuickBooks")
        name = found[0]["name"][:160]
    if body.send_on and not body.qb_account_id:
        raise HTTPException(422, "First choose the QuickBooks income account for bill backs")
    values = {"read_email": body.read_email, "send_on": body.send_on, "qb_account_id": body.qb_account_id or None, "qb_account_name": name}
    _read(lambda: requests.rows(db.table("bill_back_settings").upsert({**values, "company_id": user["company_id"], "updated_by": user["sub"],
                                                                      "updated_at": requests.now_iso()}, on_conflict="company_id").execute()),
          "Settings could not be saved")
    _audit(db, user, "bill_back_settings", values)
    return values


@router.post("/requests/gather")
async def gather_now(user: dict = Depends(editor)):
    """Read new email now. It runs in the background."""
    from tasks.order_collection import run
    try:
        run.apply_async(args=[user["company_id"]], expires=600)
    except Exception as exc:
        raise HTTPException(503, "The email could not be read right now. Try again in a minute") from exc
    return {"started": True}


class TypedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=3, max_length=12000)
    source_ref: str = Field(min_length=8, max_length=100)


@router.post("/requests")
async def type_request(body: TypedIn, user: dict = Depends(editor), adapter=Depends(get_adapter), db=Depends(get_db)):
    """Type or paste a bill back that did not come by email."""
    from app.order_entry.collect import ai_reader
    company_id = user["company_id"]
    books = await _books(db, user, adapter)
    whole = requests.combine(await requests.read_text(body.text, ai_reader(company_id)), [])
    created = _read(lambda: requests.rows(db.table("bill_back_requests").upsert({
        "company_id": company_id, "source": "typed", "source_ref": body.source_ref, "subject": whole["asked"]["program"], "raw_excerpt": body.text[:4000],
        "asked": whole["asked"], "warnings": whole["warnings"], "created_by": user["sub"]},
        on_conflict="company_id,source,source_ref", ignore_duplicates=True).execute()), "The request could not be saved")
    if not created:
        raise HTTPException(409, "This was already added")
    _audit(db, user, "bill_back_request_typed", {"request_id": created[0]["id"]})
    return _one(db, company_id, _read(lambda: requests.refresh(db, company_id, created[0], books)))


class LineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    supplier: Optional[Name] = None
    amount: Optional[str] = Field(None, max_length=20)
    ok: Optional[bool] = None
    remove: Optional[bool] = None


class AddIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product: Annotated[str, Field(min_length=1, max_length=200)]
    amount: Annotated[str, Field(min_length=1, max_length=20)]
    cases: str = Field("", max_length=20)
    account: str = Field("", max_length=150)
    invoice: str = Field("", max_length=60)


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    program: Optional[str] = Field(None, max_length=160)
    start: Optional[date] = None
    end: Optional[date] = None
    total_ok: Optional[bool] = None
    complete_ok: Optional[bool] = None
    not_repeat: Optional[bool] = None
    lines: dict[str, LineIn] = Field(default_factory=dict, max_length=200)
    documents_ok: Optional[Name] = None      # supplier: send without the missing documents
    method: Optional[Literal["credit", "check"]] = None
    method_for: Optional[Name] = None
    add: Optional[AddIn] = None


def _amount(value: str) -> str:
    number = dec(value.replace("$", "").replace(",", "").strip())
    if number is None or not 0 < number <= 10_000_000 or number != number.quantize(core.CENT):
        raise HTTPException(422, "Enter an amount like 125.50")
    return str(number)


@router.post("/requests/{request_id}/review")
async def review(request_id: str, body: ReviewIn, user: dict = Depends(editor), adapter=Depends(get_adapter), db=Depends(get_db)):
    """Save a person's answers and match the request again."""
    company_id, request = user["company_id"], _request(db, user, request_id)
    billed = {core.key(c["supplier"]) for c in _one(db, company_id, request)["claims"]}
    # After one supplier is billed, only the other suppliers' own questions can still be answered.
    answers = {core.key(s) for s in (body.documents_ok, body.method_for) if s}
    if billed and (answers & billed or set(body.model_dump(exclude_none=True, exclude_defaults=True)) - {"documents_ok", "method", "method_for"}):
        raise HTTPException(409, "Part of this request was already billed, so its lines cannot be changed")
    asked, choices = dict(request["asked"]), dict(request.get("choices") or {})
    if body.add:
        cases = dec(body.add.cases) if body.add.cases.strip() else None
        asked["lines"] = [*(asked.get("lines") or []), {
            "text": clean(body.add.product, 200), "sku": "", "cases": str(cases) if cases is not None and cases >= 0 else "", "rate": "",
            "amount": _amount(body.add.amount), "account": clean(body.add.account, 150), "invoice": clean(body.add.invoice, 60), "date": ""}]
        if len(asked["lines"]) > requests.MAX_LINES:
            raise HTTPException(422, "This request has too many lines")
    for field in ("total_ok", "complete_ok", "not_repeat"):
        if getattr(body, field) is not None:
            choices[field] = getattr(body, field)
    for field in ("start", "end"):
        if getattr(body, field) is not None:
            choices[field] = getattr(body, field).isoformat()
    if body.program is not None:
        choices["program"] = clean(body.program, 160)
    lines = {k: dict(v) for k, v in (choices.get("lines") or {}).items()}
    for number, line in body.lines.items():
        if not number.isdigit() or int(number) >= len(asked.get("lines") or []):
            raise HTTPException(422, "That line is not on this request")
        given = line.model_dump(exclude_none=True)
        if "amount" in given:
            given["amount"] = _amount(given["amount"])
        if "supplier" in given:
            given["supplier"] = clean(given["supplier"], 120)
        lines.setdefault(str(int(number)), {}).update(given)
    choices["lines"] = lines
    if body.documents_ok:
        groups = {k: dict(v) for k, v in (choices.get("suppliers") or {}).items()}
        groups.setdefault(core.key(body.documents_ok), {})["documents_ok"] = True
        choices["suppliers"] = groups
    books = await _books(db, user, adapter)
    names = {core.key(s["name"]): s["name"] for s in books.suppliers}
    for line in body.lines.values():
        if line.supplier and core.key(line.supplier) not in names:
            raise HTTPException(422, "Choose a supplier that is in QuickBooks")
    if body.method and body.method_for:
        if core.key(body.method_for) not in names:
            raise HTTPException(422, "Choose a supplier that is in QuickBooks")
        _read(lambda: service.save_arrangements(db, company_id, user["sub"], [{"supplier_ref": names[core.key(body.method_for)], "settlement_method": body.method}]),
              "The supplier's answer could not be saved")
        books.known = _read(lambda: service.arrangements(db, company_id))
    try:
        saved = requests.refresh(db, company_id, request, books, choices=choices, asked=asked)
    except Exception as exc:
        raise HTTPException(409, "The request changed meanwhile; refresh the page") from exc
    _audit(db, user, "bill_back_request_reviewed", {"request_id": request_id, "changes": body.model_dump(exclude_none=True, mode="json")})
    return _one(db, company_id, saved)


@router.get("/requests/suppliers")
async def supplier_names(user: dict = Depends(editor), adapter=Depends(get_adapter)):
    try:
        return {"suppliers": sorted(await adapter.get_supplier_names(), key=str.casefold)}
    except Exception as exc:
        raise HTTPException(503, "The suppliers could not be read from QuickBooks") from exc


@router.post("/requests/{request_id}/files")
async def add_file(request_id: str, file: UploadFile = File(...), kind: str = Form("other"), user: dict = Depends(editor),
                   adapter=Depends(get_adapter), db=Depends(get_db)):
    request = _request(db, user, request_id)
    if kind not in requests.KINDS:
        raise HTTPException(422, "Choose what this document is")
    data = await file.read(MAX_FILE + 1)
    try:
        added = requests.add_document(db, user["company_id"], request_id, file.filename or "document", data, kind)
    except Unreadable as exc:
        raise HTTPException(422, f"This document was not added: {exc}") from None
    except Exception as exc:
        log.warning("Bill back document not saved (%s)", type(exc).__name__)
        raise HTTPException(503, "The document could not be saved. Try again") from exc
    if not added:
        raise HTTPException(409, "This document is already here")
    _audit(db, user, "bill_back_document_added", {"request_id": request_id, "kind": kind})
    books = await _books(db, user, adapter)
    return _one(db, user["company_id"], _read(lambda: requests.refresh(db, user["company_id"], request, books)))


def _document(db, user: dict, request_id: str, document_id: str) -> dict:
    found = [d for d in _read(lambda: requests.documents_of(db, user["company_id"], request_id)) if str(d["id"]) == document_id]
    if not found:
        raise HTTPException(404, "Document not found")
    return found[0]


class KindIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Optional[Literal["request", "account_list", "invoice_list", "photos", "signed_form", "other"]] = None
    goes_to: Optional[str] = Field(None, max_length=120)      # a supplier, "*" for all, "" for nobody


@router.put("/requests/{request_id}/files/{document_id}")
async def set_kind(request_id: str, document_id: str, body: KindIn, user: dict = Depends(editor), adapter=Depends(get_adapter), db=Depends(get_db)):
    request = _request(db, user, request_id)
    _document(db, user, request_id, document_id)
    values = body.model_dump(exclude_none=True)
    if "goes_to" in values:
        values["goes_to"] = core.key(values["goes_to"])
        if values["goes_to"] not in {"", "*", *(core.key(g["supplier"]) for g in (request.get("result") or {}).get("groups") or [])}:
            raise HTTPException(422, "Choose a supplier on this request")
    if not values:
        raise HTTPException(422, "Nothing to change")
    _read(lambda: requests.rows(db.table("bill_back_documents").update(values).eq("company_id", user["company_id"])
                                .eq("request_id", request_id).eq("id", document_id).execute()), "It could not be saved")
    books = await _books(db, user, adapter)
    return _one(db, user["company_id"], _read(lambda: requests.refresh(db, user["company_id"], request, books)))


@router.get("/requests/{request_id}/files/{document_id}")
def open_file(request_id: str, document_id: str, user: dict = Depends(editor), db=Depends(get_db)):
    _request(db, user, request_id, open_only=False)
    document = _document(db, user, request_id, document_id)
    data = _read(lambda: files.load(db, document), "The document could not be opened")
    return Response(data, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(document['file_name'])}", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    supplier: Name
    to: Optional[Email] = None


@router.post("/requests/{request_id}/ask-documents")
async def ask_documents(request_id: str, body: AskIn, user: dict = Depends(editor), db=Depends(get_db)):
    """Write the email that asks for what is missing. It waits in Pending Approvals."""
    from app.actions.engine import ActionEngine
    from app.actions.outbound_email import valid_address
    from app.safety.kill_switch import AutomationPausedError
    company_id, request = user["company_id"], _request(db, user, request_id)
    group = next((g for g in (request.get("result") or {}).get("groups") or [] if core.key(g["supplier"]) == core.key(body.supplier)), None)
    if not group or not group["missing"]:
        raise HTTPException(409, "Nothing is missing for this supplier")
    content = requests.documents_message(request, group["missing"], _company(db, company_id))
    content["to"] = body.to or content["to"]
    if not valid_address(content["to"]):
        raise HTTPException(422, "Write the email address to ask")
    try:
        saved = await ActionEngine(db).process("email_reply", {**content, "source": "bill_back_documents", "requested_by": user["sub"]}, company_id, user["sub"])
    except AutomationPausedError:
        raise HTTPException(409, "Automation is paused, so no email was written") from None
    except Exception as exc:
        log.warning("Document request not saved (%s)", type(exc).__name__)
        raise HTTPException(503, "The email could not be saved") from exc
    if not saved.get("draft_id"):
        raise HTTPException(503, "The email could not be saved")
    moved = _read(lambda: requests.rows(db.table("bill_back_requests").update({"status": "waiting", "documents_asked_at": requests.now_iso(), "updated_at": requests.now_iso()})
                                        .eq("company_id", company_id).eq("id", request_id).execute()))
    _audit(db, user, "bill_back_documents_asked", {"request_id": request_id, "missing": group["missing"]})
    return _one(db, company_id, moved[0])


class SendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    total: str = Field(max_length=20)       # the amount on the person's screen
    send_to: Optional[Email] = None


class ApproveIn(SendIn):
    supplier: Name


async def _send(db, user: dict, adapter, claim: dict, to: str) -> dict:
    """Send one bill back. A stop is reported, not raised: the bill back exists and can be sent again."""
    company_id = user["company_id"]
    _audit(db, user, "bill_back_send_approved", {"claim_id": str(claim["id"]), "to": to, "amount": str(claim["claimed_amount"])})
    try:
        done = await send.approve_and_send(db, company_id, adapter, claim, actor=user["sub"], to=to, company=_company(db, company_id))
    except send.SendError as exc:
        _audit(db, user, "bill_back_send_stopped", {"claim_id": str(claim["id"]), "reason": str(exc)})
        return {"claim_id": claim["id"], "claim_number": claim["claim_number"], "sent": False, "note": str(exc)}
    _audit(db, user, "bill_back_sent", {"claim_id": str(claim["id"]), "invoice": done.get("qb_invoice_number"), "to": to})
    return {"claim_id": claim["id"], "claim_number": claim["claim_number"], "sent": True, "invoice": done.get("qb_invoice_number"), "to": to, "note": ""}


@router.post("/requests/{request_id}/approve")
async def approve(request_id: str, body: ApproveIn, user: dict = Depends(editor), adapter=Depends(get_adapter), db=Depends(get_db)):
    """Make the bill back for one supplier and, when sending is on, bill the supplier now."""
    company_id, request = user["company_id"], _request(db, user, request_id)
    ok, _ = send.allowed(db, company_id, _read(lambda: requests.read_settings(db, company_id)), adapter)
    if ok and not body.send_to:
        raise HTTPException(422, "Write the supplier's email address")
    # Products, suppliers and documents may have changed since the page was opened.
    already = {core.key(c["supplier"]) for c in _one(db, company_id, request)["claims"]}
    books = await _books(db, user, adapter)
    request = _read(lambda: requests.refresh(db, company_id, request, books))
    if core.key(body.supplier) in already:
        raise HTTPException(409, "This supplier was already billed for this request. Refresh the page")
    group = next((g for g in request["result"]["groups"] if core.key(g["supplier"]) == core.key(body.supplier)), None)
    if not group or not group["ready"]:
        raise HTTPException(409, "Something on this request still needs an answer. Refresh and look at it again")
    if group["amount"] != body.total:
        raise HTTPException(409, f"The amount is now {core.show(group['amount'])}. Look at it again")
    try:
        claim = service.create_from_request(db, company_id, user["sub"], request, group["supplier"], books.known.get(core.key(group["supplier"])) or {})
    except service.BillBackError as exc:
        raise HTTPException(409, str(exc)) from None
    except service.SaveFailed as exc:
        raise HTTPException(503, str(exc)) from None
    _audit(db, user, "bill_back_created", {"claim_id": str(claim["id"]), "request_id": request_id})
    # Billed lines stay with their supplier and amount, whatever QuickBooks says later.
    choices = dict(request.get("choices") or {})
    fixed = {k: dict(v) for k, v in (choices.get("lines") or {}).items()}
    for line in request["result"]["lines"]:
        if not line.get("removed") and core.key(line["supplier"]) == core.key(group["supplier"]):
            fixed.setdefault(str(line["n"]), {}).update(supplier=line["supplier"], amount=line["amount"])
    _read(lambda: requests.rows(db.table("bill_back_requests").update({"choices": {**choices, "lines": fixed}}).eq("company_id", company_id)
                                .eq("id", request_id).execute()))
    if {core.key(g["supplier"]) for g in request["result"]["groups"]} <= already | {core.key(group["supplier"])}:
        _read(lambda: db.table("bill_back_requests").update({"status": "billed", "updated_at": requests.now_iso()}).eq("company_id", company_id)
              .eq("id", request_id).execute())
    if not ok:
        return {"claim_id": claim["id"], "claim_number": claim["claim_number"], "sent": False, "note": ""}
    return await _send(db, user, adapter, service.claim(db, company_id, str(claim["id"])), body.send_to)


class CancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field("", max_length=300)


@router.post("/requests/{request_id}/cancel")
def cancel(request_id: str, body: CancelIn, user: dict = Depends(editor), db=Depends(get_db)):
    _request(db, user, request_id)
    _read(lambda: requests.rows(db.table("bill_back_requests").update({"status": "cancelled", "updated_at": requests.now_iso()})
                                .eq("company_id", user["company_id"]).eq("id", request_id).in_("status", ("review", "waiting")).execute()))
    _audit(db, user, "bill_back_request_cancelled", {"request_id": request_id, "reason": clean(body.reason, 300)})
    return {"status": "cancelled"}


def _claim(db, user: dict, claim_id: str) -> dict:
    try:
        return service.claim(db, user["company_id"], str(uuid.UUID(claim_id)))
    except (ValueError, LookupError):
        raise HTTPException(404, "Bill back not found") from None
    except Exception as exc:
        raise HTTPException(503, "Bill back records are unavailable. Try again") from exc


@router.post("/claims/{claim_id}/send")
async def send_claim(claim_id: str, body: SendIn, user: dict = Depends(editor), adapter=Depends(get_adapter), db=Depends(get_db)):
    """Send a bill back that is ready, or continue one that stopped."""
    claim = _claim(db, user, claim_id)
    if core.dec(claim["claimed_amount"]) != core.dec(body.total):
        raise HTTPException(409, "The amount changed. Refresh and look at it again")
    if not body.send_to:
        raise HTTPException(422, "Write the supplier's email address")
    return await _send(db, user, adapter, claim, body.send_to)


@router.post("/claims/{claim_id}/reminder")
async def write_reminder(claim_id: str, user: dict = Depends(editor), db=Depends(get_db)):
    """Write a follow-up email. It waits in Pending Approvals."""
    company_id, claim = user["company_id"], _claim(db, user, claim_id)
    if claim["status"] not in core.OPEN:
        raise HTTPException(409, "This bill back is not waiting for payment")
    to = claim.get("qb_sent_to") or (_read(lambda: service.arrangements(db, company_id)).get(core.key(claim["supplier_ref"])) or {}).get("contact_email")
    if not to:
        raise HTTPException(409, "First save the supplier's email address, under Suppliers")
    try:
        await send.draft_reminder(db, company_id, user["sub"], claim, to, _company(db, company_id))
    except Exception as exc:
        log.warning("Bill back follow-up not saved (%s)", type(exc).__name__)
        raise HTTPException(503, "The follow-up could not be saved. If automation is paused, turn it on first") from exc
    _audit(db, user, "bill_back_reminder_written", {"claim_id": claim_id})
    return {"saved": True}
