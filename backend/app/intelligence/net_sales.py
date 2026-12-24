"""The one definition of "sales" for the dashboard, reports, briefing and Lola.

Sales = invoices + sales receipts - credit memos - refunds,
before sales tax, in the company's own currency.

Every figure comes from document headers. Nothing is estimated: when one of
these sources cannot be read, the caller gets the error, not a smaller number.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Iterable

MAX_AMOUNT = Decimal("1000000000000000")
EXCLUDED = frozenset({"void", "voided", "cancelled", "canceled", "deleted", "draft", "refunded"})


@dataclass(frozen=True)
class SalesDocument:
    day: date
    customer_id: str
    customer_name: str
    amount: Decimal      # negative for a credit memo or refund
    is_order: bool       # an invoice or a sales receipt


def _get(row: Any, name: str) -> Any:
    return row.get(name) if isinstance(row, dict) else getattr(row, name, None)


def _money(value: Any, what: str, *, default: Decimal | None = None) -> Decimal:
    if value is None and default is not None:
        return default
    if value is None or isinstance(value, bool):
        raise ValueError(f"{what} is missing or invalid")
    try:
        amount = Decimal(str(value))
    except ArithmeticError as exc:
        raise ValueError(f"{what} is missing or invalid") from exc
    if not amount.is_finite() or abs(amount) >= MAX_AMOUNT:
        raise ValueError(f"{what} is missing or invalid")
    return amount


def home_amount(row: Any, amount: Any) -> Decimal:
    """An amount in the company's own currency, at the document's own rate."""
    rate = _money(_get(row, "exchange_rate"), "Exchange rate", default=Decimal("1"))
    if rate <= 0:
        raise ValueError("Exchange rate is missing or invalid")
    return _money(amount, "Amount") * rate


def _document(row: Any, *, sign: int, is_order: bool) -> SalesDocument | None:
    if str(_get(row, "status") or "").strip().casefold() in EXCLUDED:
        return None
    day = _get(row, "date") or _get(row, "txn_date") or _get(row, "order_date")
    if isinstance(day, str):
        day = date.fromisoformat(day[:10])
    if not isinstance(day, date):
        raise ValueError("Sales document date is missing or invalid")
    total = _get(row, "total")
    before_tax = (_money(total if total is not None else _get(row, "total_amount"), "Sales document total")
                  - _money(_get(row, "tax"), "Sales tax", default=Decimal("0")))
    return SalesDocument(
        day=day, customer_id=str(_get(row, "customer_id") or ""),
        customer_name=str(_get(row, "customer_name") or "").strip(),
        amount=sign * home_amount(row, before_tax), is_order=is_order,
    )


def sales_documents(invoices: Iterable[Any], receipts: Iterable[Any] = (),
                    credits: Iterable[Any] = ()) -> list[SalesDocument]:
    """``credits`` are credit memos and refunds, reported as positive amounts."""
    invoices, receipts, credits = list(invoices), list(receipts), list(credits)
    for rows in (invoices, receipts):
        ids = [i for r in rows if (i := _get(r, "qb_id") or _get(r, "id"))]
        if len(ids) != len(set(ids)):
            raise ValueError("Sales documents contain a duplicate; totals would be counted twice")
    found = [_document(r, sign=1, is_order=True) for r in invoices]
    found += [_document(r, sign=1, is_order=True) for r in receipts]
    found += [_document(r, sign=-1, is_order=False) for r in credits]
    return [d for d in found if d is not None]


async def read_sales_documents(adapter, start: date, end: date) -> list[SalesDocument]:
    """Every sale and return dated from ``start`` to ``end``, both included."""
    from app.connectors.unified_adapter import read_invoice_summaries

    reader = getattr(type(adapter), "get_sales_documents_between", None)
    if reader is not None:
        invoices, receipts, credits = await reader(adapter, start, end)
    else:  # an older adapter that only reads invoices
        invoices = await read_invoice_summaries(adapter, max((date.today() - start).days, 0))
        receipts, credits = [], []
    return [d for d in sales_documents(invoices, receipts, credits) if start <= d.day <= end]
