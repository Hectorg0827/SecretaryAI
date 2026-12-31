"""Bill one supplier: an invoice in QuickBooks, its documents, and the email.

Runs only when a person presses "Approve and send". Every step first looks for
what an interrupted try already did, so there is never a second invoice, a
second copy of a file, or (as far as QuickBooks reports) a second email.
"""
from __future__ import annotations

import io
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Mapping, Optional

import httpx

from app.bill_backs import core, files, requests, service
from app.intelligence.sales_ops.common import clean
from app.utils.company_date import company_today

log = logging.getLogger(__name__)
_NAMESPACE = uuid.UUID("5a5a2c1e-0f43-4c64-9d0b-6c7a4d2f9b11")
STUCK_AFTER = timedelta(minutes=10)
PROOF_LIST = "proof"


class SendError(RuntimeError):
    """It did not finish; the message is safe to show."""


def allowed(db, company_id: str, settings: Mapping[str, Any], adapter: Any = None) -> tuple[bool, str]:
    from app.config import get_settings
    from app.safety.kill_switch import KillSwitch

    if get_settings().quickbooks_bill_backs_enabled is not True:
        return False, "Sending bill backs through QuickBooks is switched off on the server"
    if not settings.get("send_on"):
        return False, "Sending bill backs through QuickBooks is switched off"
    if not settings.get("qb_account_id"):
        return False, "First choose the QuickBooks income account for bill backs"
    if KillSwitch(db).is_paused(company_id):
        return False, "Automation is paused"
    if adapter is not None and adapter.supplier_invoices() is None:
        return False, "This works with QuickBooks Online only"
    return True, ""


def _safe(value: Any) -> str:
    text = str(value or "")
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def proof_list(claim: Mapping[str, Any]) -> bytes:
    """The lines behind the amount, as an Excel file for the supplier."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    book = Workbook()
    sheet = book.active
    sheet.title = claim["claim_number"]
    submitted = claim["terms"]["pays_basis"] == "as_submitted"
    sheet.append(["Account", "Invoice", "Date", "Product", "Cases", "Bill back amount" if submitted else "Net sales"])
    for line in claim["evidence"]:
        sheet.append([_safe(line["account"]), _safe(line["invoice"]), line["date"], _safe(line["product"]), Decimal(str(line["cases"])),
                      Decimal(str(line["amount"] if submitted else line["net_sales"]))])
        sheet.cell(sheet.max_row, 6).number_format = '"$"#,##0.00'
    sheet.append([])
    sheet.append(["Total bill back", None, None, None, None, Decimal(str(claim["claimed_amount"]))])
    sheet.cell(sheet.max_row, 6).number_format = '"$"#,##0.00'
    for cell in [*sheet[1], *sheet[sheet.max_row]]:
        cell.font = Font(bold=True)
    for column, width in zip("ABCDEF", (34, 16, 12, 44, 10, 18)):
        sheet.column_dimensions[column].width = width
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def invoice_lines(claim: Mapping[str, Any]) -> list[dict]:
    """One invoice line for each product. Calculated bill backs are one line."""
    if claim["terms"]["pays_basis"] != "as_submitted":
        cases = core.dec(claim["cases"]).normalize()
        return [{"amount": str(claim["claimed_amount"]), "description":
                 f"{claim['title']}, {claim['period_start']} to {claim['period_end']}: {cases:f} cases, {core.terms_text(claim['terms'])}"}]
    by_product: dict[str, dict] = {}
    for line in claim["evidence"]:
        total = by_product.setdefault(line["product"], {"amount": Decimal("0"), "cases": Decimal("0"), "accounts": set()})
        total["amount"] += Decimal(str(line["amount"]))
        total["cases"] += Decimal(str(line["cases"]))
        total["accounts"] |= {line["account"]} - {""}
    out = []
    for product, t in by_product.items():
        detail = [f"{t['cases'].normalize():f} cases"] if t["cases"] else []
        detail += [next(iter(t["accounts"])) if len(t["accounts"]) == 1 else f"{len(t['accounts'])} accounts"] if t["accounts"] else []
        out.append({"amount": str(t["amount"]), "description": ": ".join(x for x in (product, ", ".join(detail)) if x)})
    return out


def _set(db, company_id: str, claim_id: str, values: Mapping[str, Any]) -> None:
    saved = requests.rows(db.table("bill_back_claims").update({**values, "updated_at": requests.now_iso()})
                          .eq("company_id", company_id).eq("id", claim_id).eq("qb_state", "sending").execute())
    if len(saved) != 1:
        raise RuntimeError("The bill back changed meanwhile")


def _claim(db, company_id: str, claim: Mapping[str, Any], actor: str, to: str) -> bool:
    now, state = datetime.now(timezone.utc), claim.get("qb_state") or "none"
    query = (db.table("bill_back_claims").update({"qb_state": "sending", "qb_started_at": now.isoformat(), "qb_note": "", "approved_by": actor,
                                                   "qb_sent_to": to, "updated_at": now.isoformat()})
             .eq("company_id", company_id).eq("id", claim["id"]).eq("qb_state", state).eq("status", "draft"))
    if state == "sending":
        started = claim.get("qb_started_at")
        if started and now - datetime.fromisoformat(str(started).replace("Z", "+00:00")) < STUCK_AFTER:
            return False
        query = query.eq("qb_started_at", started)
    return len(requests.rows(query.execute())) == 1


def _explain(exc: Exception, step: str) -> str:
    if isinstance(exc, httpx.HTTPStatusError) and 400 <= exc.response.status_code < 500:
        try:
            errors = exc.response.json()["Fault"]["Error"]
            detail = clean(errors[0].get("Detail") or errors[0].get("Message"), 150)
        except Exception:
            detail = ""
        return f"QuickBooks refused to {step}{': ' + detail if detail else ''}"[:290]
    if isinstance(exc, ValueError) and str(exc).startswith(("Supplier bill back", "That customer")):
        return str(exc)[:290]
    return f"It stopped while trying to {step}. Press the button again: it continues where it stopped"


def _documents(db, company_id: str, claim: Mapping[str, Any]) -> list[dict]:
    """Everything to put on the invoice: our list of lines first, then the files that came in."""
    out = [{"key": PROOF_LIST, "name": f"{claim['claim_number']} details.xlsx", "mime": files._SIGNATURES[".xlsx"][0], "data": lambda: proof_list(claim)}]
    if claim.get("request_id"):
        used = {out[0]["name"].casefold()}
        request = requests.rows(db.table("bill_back_requests").select("id,result").eq("company_id", company_id).eq("id", claim["request_id"]).execute())[0]
        several = len(request["result"]["groups"]) > 1
        for n, document in enumerate(requests.documents_of(db, company_id, claim["request_id"]), start=1):
            if not requests.reaches(document, claim["supplier_ref"], several=several):
                continue
            name = document["file_name"]
            if name.casefold() in used:
                name = f"{n} {name}"
            used.add(name.casefold())
            out.append({"key": document["id"], "name": name, "mime": document["mime"], "data": lambda document=document: files.load(db, document)})
    return out


async def approve_and_send(db, company_id: str, adapter: Any, claim: dict, *, actor: str, to: str, company: str, on: Optional[date] = None) -> dict:
    """Returns the claim as sent. Raises SendError when it stopped; pressing again continues."""
    # The company's own day: in the evening the servers are already on tomorrow.
    on = on or company_today(db, company_id)
    settings = requests.read_settings(db, company_id)
    ok, why = allowed(db, company_id, settings, adapter)
    if not ok:
        raise SendError(why)
    if claim["status"] != "draft":
        raise SendError("This bill back was already sent or cancelled. Refresh the page")
    earlier = claim.get("qb_started_at")
    if not _claim(db, company_id, claim, actor, to):
        raise SendError("This bill back is already being sent. Refresh in a minute")
    qb, claim_id = adapter.supplier_invoices(), str(claim["id"])
    key = lambda part: str(uuid.uuid5(_NAMESPACE, f"{company_id}:{part}"))  # noqa: E731
    step = "read the supplier"
    try:
        arrangement = service.arrangements(db, company_id).get(core.key(claim["supplier_ref"])) or {}
        step = "set up the supplier as a customer"
        customer = await qb.bill_back_customer(claim["supplier_ref"], to, request_id=key(f"customer:{core.key(claim['supplier_ref'])}"))
        step = "set up the bill back service"
        item = await qb.bill_back_item(settings["qb_account_id"], request_id=key(f"item:{settings['qb_account_id']}"))
        step = "make the invoice"
        invoice = await qb.read_bill_back_invoice(claim["qb_invoice_id"]) if claim.get("qb_invoice_id") else None
        if invoice is None and earlier:
            since = datetime.fromisoformat(str(earlier).replace("Z", "+00:00")).date() - timedelta(days=2)
            invoice = await qb.find_bill_back_invoice(claim["claim_number"], since)
        if invoice is None:
            wait = int((claim["terms"] or {}).get("usual_pay_days") or 30)
            invoice = await qb.create_bill_back_invoice({
                "customer_id": customer, "item_id": item, "date": on.isoformat(), "due": (on + timedelta(days=wait)).isoformat(),
                "number": claim["claim_number"], "email": to, "memo": core.letter(claim, company), "lines": invoice_lines(claim)},
                request_id=key(f"invoice:{claim_id}"))
        if claim.get("qb_invoice_id") != invoice["id"]:
            _set(db, company_id, claim_id, {"qb_invoice_id": invoice["id"], "qb_invoice_number": invoice["number"][:40]})
        if invoice["total"] != Decimal(str(claim["claimed_amount"])) or invoice["customer_id"] != customer:
            raise SendError(f"QuickBooks invoice {invoice['number']} does not match this bill back, so it was not emailed. Check it in QuickBooks")
        # Already emailed counts only for this address; a person may have corrected it since.
        reached = (invoice.get("sent_to") or claim.get("qb_sent_to") or "").casefold() if invoice["emailed"] else ""
        if reached != to.casefold():
            step = "attach the documents"
            done = dict(claim.get("qb_files") or {})
            there = set(await qb.attached_files(invoice["id"])) if earlier else set()
            for document in _documents(db, company_id, claim):
                if document["key"] in done:
                    continue
                if document["name"] in there:
                    done[document["key"]] = "attached"
                else:
                    done[document["key"]] = await qb.attach_file(invoice["id"], document["name"], document["mime"], document["data"]())
                _set(db, company_id, claim_id, {"qb_files": done})
            step = "email the supplier"
            await qb.email_document("invoice", invoice["id"], to)
        step = "save it here"
        _set(db, company_id, claim_id, {"qb_state": "sent", **service.sent_values(claim, on)})
    except Exception as exc:
        note = str(exc) if isinstance(exc, SendError) else _explain(exc, step)
        log.warning("Bill back not sent (%s, %s)", step, type(exc).__name__)
        try:
            _set(db, company_id, claim_id, {"qb_state": "failed", "qb_note": note[:300]})
        except Exception:
            log.warning("Bill back state not saved")
        raise SendError(note) from exc
    if not arrangement.get("contact_email"):
        try:
            service.save_arrangements(db, company_id, actor, [{"supplier_ref": claim["supplier_ref"], "contact_email": to}])
        except Exception:
            log.warning("Supplier email not remembered")
    return service.claim(db, company_id, claim_id)


def reminder_message(claim: Mapping[str, Any], to: str, company: str, on: date) -> dict:
    """A polite follow-up. A person approves it before it goes."""
    days = (on - core.day(claim["expected_by"])).days if claim.get("expected_by") else 0
    owed = core.dec(claim["claimed_amount"]) - (core.dec(claim["received_amount"]) or Decimal("0"))
    number = claim.get("qb_invoice_number") or claim["claim_number"]
    late = f" It was expected by {claim['expected_by']}." if days > 0 else ""
    return {"to": to, "subject": f"Following up: bill back {claim['claim_number']}",
            "body": f"Hello,\n\nWe are following up on bill back {claim['claim_number']} (invoice {number}) for {claim['title']}, sent on {claim['sent_on']}."
                    f"\n\nAmount still open: {core.show(owed)}.{late}\n\nCould you tell us when we can expect the "
                    f"{'credit' if claim['settlement_method'] == 'credit' else 'check'}, or if you need anything else from us?\n\nThank you,\n{company}"}


async def draft_reminder(db, company_id: str, actor: str, claim: Mapping[str, Any], to: str, company: str) -> None:
    """Put a follow-up in Pending Approvals and remember that we did."""
    from app.actions.engine import ActionEngine
    saved = await ActionEngine(db).process("email_reply", {**reminder_message(claim, to, company, service.today()), "source": "bill_back_reminder",
                                                           "requested_by": actor}, company_id, actor)
    if not saved.get("draft_id"):
        raise SendError("The follow-up could not be saved")
    requests.rows(db.table("bill_back_claims").update({"reminded_at": requests.now_iso(), "reminders": min(100, int(claim.get("reminders") or 0) + 1)})
                  .eq("company_id", company_id).eq("id", claim["id"]).execute())
