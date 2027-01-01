"""The first download of Lion BI's own copy of QuickBooks Online sales.

See docs/sales-copy.md. Only reads QuickBooks. No page uses the copy yet.
``covers_from`` is set last, so a copy that stopped half way never looks complete.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable

import httpx

from app.connectors.invoice_integrity import decimal_field
from app.connectors.qb_online import BILL_BACK_MARK, QBOnlineAdapter, _invoice_sales_rep

log = logging.getLogger(__name__)

MONTHS = 25          # this month and the 24 before it
BATCH = 500
TRIES, WAIT_SECONDS = 4, 60
KINDS = {"Invoice": "invoice", "SalesReceipt": "receipt", "CreditMemo": "credit", "RefundReceipt": "refund"}
# A sale whose product lines cannot be read still counts in the totals. A report by
# product must see this and refuse, as it does when it reads QuickBooks directly.
UNREADABLE = [{"error": "unreadable"}]


class CopyStopped(RuntimeError):
    """The copy could not be finished. Nothing of it is kept."""


def first_day(today: date) -> date:
    month = today.year * 12 + today.month - 1 - (MONTHS - 1)
    return date(month // 12, month % 12 + 1, 1)


def month_filters(start: date, today: date) -> list[str]:
    """One month at a time. The last has no end: sales can be dated ahead."""
    filters = []
    while (start.year, start.month) < (today.year, today.month):
        following = date(start.year + start.month // 12, start.month % 12 + 1, 1)
        filters.append(f"TxnDate >= '{start.isoformat()}' AND TxnDate < '{following.isoformat()}'")
        start = following
    return [*filters, f"TxnDate >= '{start.isoformat()}'"]


def _text(amount: Decimal | None) -> str | None:
    return None if amount is None else format(amount, "f")


def _lines(lines: list[dict]) -> list[dict]:
    """Only these four. A line's own description is free text and is not saved."""
    return [{"item_id": x["item_id"], "name": x["name"], "quantity": _text(x["quantity"]), "amount": _text(x["amount"])}
            for x in lines]


def document_row(qb: QBOnlineAdapter, entity: str, raw: dict) -> dict:
    """One sale, credit or refund, read with the same rules as the live pages."""
    row: dict[str, Any] = {"kind": KINDS[entity], "number": str(raw.get("DocNumber") or "") or None,
                           "sales_rep": _invoice_sales_rep(raw), "currency": qb._currency(raw),
                           "due_date": None, "balance": None, "bill_back": False}
    if entity == "Invoice":
        head = qb._normalize_invoice_summary(raw)
        try:
            lines = _lines(qb._normalize_invoice(raw).line_items)
        except (ValueError, TypeError, AttributeError):
            lines = UNREADABLE
        return {**row, "qb_id": head.qb_id, "txn_date": head.date.isoformat(),
                "due_date": head.due_date.isoformat() if head.due_date else None,
                "customer_id": head.customer_id, "customer_name": head.customer_name, "status": head.status,
                "total": _text(head.total), "balance": _text(head.balance), "tax": _text(head.tax),
                "exchange_rate": _text(head.exchange_rate), "lines": lines,
                "bill_back": str(raw.get("PrivateNote") or "").startswith(BILL_BACK_MARK)}
    total = decimal_field(raw.get("TotalAmt"), f"QBO {entity} TotalAmt")
    customer_id, customer_name = qb._ref(raw, "CustomerRef")
    extra = qb._tax_and_rate(raw)
    return {**row, "qb_id": str(raw["Id"]), "txn_date": date.fromisoformat(raw["TxnDate"]).isoformat(),
            "customer_id": customer_id, "customer_name": customer_name,
            "status": qb._invoice_status(raw, total, Decimal("0")), "total": _text(total),
            "tax": _text(extra["tax"]), "exchange_rate": _text(extra["exchange_rate"]),
            "lines": _lines(qb._product_lines(raw))}


def payment_row(qb: QBOnlineAdapter, raw: dict) -> dict:
    return {"qb_id": str(raw["Id"]), "customer_id": qb._ref(raw, "CustomerRef")[0],
            "paid_date": date.fromisoformat(raw["TxnDate"]).isoformat(),
            "amount": _text(decimal_field(raw.get("TotalAmt"), "QBO Payment TotalAmt")),
            "invoice_ids": qb.paid_invoice_ids(raw)}


async def _read(qb: QBOnlineAdapter, entity: str, where: str, sleep: Callable[[float], Awaitable[Any]]) -> list[dict]:
    """Straight from QuickBooks, one read at a time, so open pages keep their share of its limit."""
    for attempt in range(1, TRIES + 1):
        try:
            return await qb._read_pages(entity, where)
        except httpx.HTTPStatusError as exc:
            if attempt == TRIES or not (exc.response.status_code == 429 or exc.response.status_code >= 500):
                raise
        except httpx.TransportError:
            if attempt == TRIES:
                raise
        await sleep(WAIT_SECONDS)
    raise AssertionError("unreachable")


async def fill(db: Any, company_id: str, qb: QBOnlineAdapter, today: date,
               sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> dict:
    """Download the whole copy once. Does nothing when this company already has one."""
    realm_id = str(qb._realm_id)
    have = db.table("sales_copy").select("covers_from").eq("company_id", company_id).execute().data
    if have and have[0]["covers_from"]:
        return {"status": "already"}
    # The next step asks QuickBooks for everything that changed since this moment.
    read_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    _erase(db, company_id, realm_id)  # left by a run that was cut off
    db.table("sales_copy").insert({"company_id": company_id, "realm_id": realm_id}).execute()
    try:
        return await _download(db, company_id, realm_id, qb, today, read_at, sleep)
    except Exception:
        try:
            _erase(db, company_id, realm_id)
        except Exception:
            log.warning("An unfinished sales copy could not be erased for company %s", company_id)
        raise


def _erase(db: Any, company_id: str, realm_id: str) -> None:
    db.table("sales_copy").delete().eq("company_id", company_id).eq("realm_id", realm_id).execute()


async def _download(db: Any, company_id: str, realm_id: str, qb: QBOnlineAdapter, today: date,
                    read_at: datetime, sleep: Callable[[float], Awaitable[Any]]) -> dict:
    start = first_day(today)
    months = month_filters(start, today)
    # Money owed needs every unpaid invoice, however old.
    wanted = [(entity, where) for where in months for entity in (*KINDS, "Payment")]
    wanted.append(("Invoice", f"Balance > '0' AND TxnDate < '{start.isoformat()}'"))
    owner = {"company_id": company_id, "realm_id": realm_id}
    saved: dict[str, set] = {"sales_copy_documents": set(), "sales_copy_payments": set()}
    reads = unreadable = 0
    for entity, where in wanted:
        raw = await _read(qb, entity, where, sleep)
        reads += len(raw) // 1000 + 1
        if entity == "Payment":
            table, keys = "sales_copy_payments", "company_id,qb_id"
            rows = [{**owner, **payment_row(qb, r)} for r in raw]
        else:
            table, keys = "sales_copy_documents", "company_id,kind,qb_id"
            rows = [{**owner, **document_row(qb, entity, r)} for r in raw]
        for n in range(0, len(rows), BATCH):
            db.table(table).upsert(rows[n:n + BATCH], on_conflict=keys).execute()
        saved[table] |= {(r.get("kind"), r["qb_id"]) for r in rows}
        unreadable += sum(r.get("lines") == UNREADABLE for r in rows)
    for table, ids in saved.items():
        kept = db.table(table).select("qb_id", count="exact").eq("company_id", company_id).limit(1).execute().count
        if kept != len(ids):
            raise CopyStopped(f"{table} holds {kept} records, not the {len(ids)} downloaded")
    done = (db.table("sales_copy").update({"covers_from": start.isoformat(), "read_at": read_at.isoformat()})
            .eq("company_id", company_id).eq("realm_id", realm_id).execute())
    if not done.data:
        raise CopyStopped("QuickBooks was disconnected during the download")
    return {"status": "filled", "documents": len(saved["sales_copy_documents"]),
            "payments": len(saved["sales_copy_payments"]), "unreadable_lines": unreadable, "quickbooks_reads": reads}
