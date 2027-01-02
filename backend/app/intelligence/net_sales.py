"""The one definition of "sales" for the dashboard, reports, briefing and Lola.

Sales = invoices + sales receipts - credit memos - refunds,
before sales tax, in the company's own currency.

Every total comes from document headers. Nothing is estimated: when one of
these sources cannot be read, the caller gets the error, not a smaller number.

``sales_documents`` gives the totals. ``detailed_sales`` gives the same totals
split by product, for reports by customer, brand, rep or product: whatever the
product lines do not explain (invoice discounts, freight, rounding) is one
"other amounts" line, so the parts always add up to the total.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable

MAX_AMOUNT = Decimal("1000000000000000")
CENT = Decimal("0.01")
# Not a QuickBooks id: these are numbers there, or "8000..." in QuickBooks Desktop.
OTHER_ITEM_ID = "(other)"
OTHER_ITEM_NAME = "Discounts, freight and other amounts"
NO_CUSTOMER_ID = "(blank)"
NO_CUSTOMER_NAME = "No customer on the sale"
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
        # Whole cents per document, as QuickBooks books it, so parts and totals agree.
        amount=sign * home_amount(row, before_tax).quantize(CENT, rounding=ROUND_HALF_UP),
        is_order=is_order,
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


@dataclass(frozen=True)
class DetailedSale:
    """One sale or return. ``line_items`` always add up to its amount before tax."""
    id: str
    date: date
    customer_id: str
    customer_name: str
    sales_rep: str
    is_order: bool
    line_items: list[dict]     # item_id, name, quantity, amount; negative on a return


def _detailed(row: Any, prefix: str, *, sign: int, is_order: bool) -> DetailedSale | None:
    header = _document(row, sign=sign, is_order=is_order)
    if header is None:
        return None
    lines, explained = [], Decimal("0")
    for line in _get(row, "line_items") or []:
        if not isinstance(line, dict) or not str(line.get("item_id") or "").strip():
            continue  # stays in "other amounts"
        try:
            amount = sign * home_amount(row, line.get("amount")).quantize(CENT, rounding=ROUND_HALF_UP)
        except ValueError:
            continue
        quantity = line.get("quantity")
        lines.append({**line, "amount": amount,
                      "quantity": None if quantity is None else sign * _money(quantity, "Quantity")})
        explained += amount
    if header.amount != explained:
        lines.append({"item_id": OTHER_ITEM_ID, "name": OTHER_ITEM_NAME, "quantity": None,
                      "amount": header.amount - explained})
    return DetailedSale(
        id=prefix + str(_get(row, "qb_id") or _get(row, "id") or ""), date=header.day,
        customer_id=header.customer_id or NO_CUSTOMER_ID,
        customer_name=header.customer_name or ("" if header.customer_id else NO_CUSTOMER_NAME),
        sales_rep=" ".join(str(_get(row, "sales_rep") or "").split()), is_order=is_order, line_items=lines,
    )


def detailed_sales(invoices: Iterable[Any], receipts: Iterable[Any] = (),
                   credits: Iterable[Any] = (), *, period_start: date | None = None) -> list[DetailedSale]:
    """The same sales as ``sales_documents``, with product lines.

    A return with no rep of its own belongs to the customer's rep only when
    every sale to that customer here names that one rep; otherwise it has none.

    Give ``period_start`` when the rows also hold history from before the
    reported period: each side then looks only at its own sales, so a rep who
    had the customer last year does not change this period's figures.
    """
    found = [_detailed(r, "", sign=1, is_order=True) for r in invoices]
    found += [_detailed(r, "receipt:", sign=1, is_order=True) for r in receipts]
    def side(sale: DetailedSale) -> tuple[str, bool]:
        return sale.customer_id, period_start is not None and sale.date < period_start

    # "elena ruiz" and "Elena Ruiz" are one rep here.
    reps: dict[tuple[str, bool], dict[str, str]] = {}
    for sale in found:
        if sale is not None:
            reps.setdefault(side(sale), {}).setdefault(sale.sales_rep.casefold(), sale.sales_rep)
    for row in credits:
        credit = _detailed(row, "credit:", sign=-1, is_order=False)
        if credit is not None and not credit.sales_rep and credit.customer_id != NO_CUSTOMER_ID:
            known = reps.get(side(credit), {})
            if len(known) == 1:
                credit = replace(credit, sales_rep=next(iter(known.values())))
        found.append(credit)
    return [sale for sale in found if sale is not None]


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
