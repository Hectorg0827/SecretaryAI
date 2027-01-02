"""Rep scorecards and sales reports by brand / rep / territory / state."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.api.deps import get_adapter, get_db
from app.api.insights._common import advisory_response
from app.auth.rbac import require_permission
from app.intelligence.net_sales import EXCLUDED
from app.intelligence.sales_ops import scorecards
from app.intelligence.sales_ops.common import as_date, dec, field, qty_str

from ._shared import full_view, check_period, is_rep_scoped, load_sales_lines, without_margin

router = APIRouter()


@router.get("/scorecards")
async def rep_scorecards(
    start: date = Query(...), end: date = Query(...),
    reactivation_gap_days: int = Query(90, ge=30, le=365),
    user: dict = Depends(require_permission("view_own_accounts")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """Owners/managers see every rep; a sales rep sees only their own card."""
    check_period(start, end)
    lines, quality = await load_sales_lines(adapter, db, user, start, end, net=True)
    result = scorecards.rep_scorecards(
        lines, start, end, reactivation_gap_days=reactivation_gap_days,
        lookback_start=date.fromisoformat(quality["lookback_start"]),
    )
    if is_rep_scoped(user):
        result = {**result, "scorecards": without_margin(result["scorecards"]),
                  "basis": {k: v for k, v in result["basis"].items() if k != "margin"}}
        quality = {k: v for k, v in quality.items() if "cost" not in k}
    return advisory_response({**result, "quality": quality}, source="connected_data")


@router.get("/sales")
async def sales_by(
    start: date = Query(...), end: date = Query(...),
    group_by: Literal["brand", "rep", "territory", "state", "account", "item"] = Query("brand"),
    user: dict = Depends(require_permission("view_own_accounts")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    check_period(start, end)
    lines, quality = await load_sales_lines(adapter, db, user, start, end, net=True)
    try:
        result = scorecards.sales_report(lines, start, end, group_by)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if is_rep_scoped(user):
        result = {**result, "rows": without_margin(result["rows"])}
        quality = {k: v for k, v in quality.items() if "cost" not in k}
    return advisory_response({**result, "quality": quality}, source="connected_data")


MAX_DETAIL_LINES = 200_000


def _paper(row, kind: str) -> dict:
    """What is printed on a document. Foreign amounts are left out: sales are in home currency."""
    rate = dec(field(row, "exchange_rate"))
    home = rate is None or rate == 1
    day = as_date(field(row, "due_date")) if kind == "invoice" else None

    def money(name: str) -> str | None:
        value = dec(field(row, name)) if home else None
        return None if value is None else str(value.quantize(Decimal("0.01")))
    return {"kind": kind, "number": field(row, "number") or None, "due": day.isoformat() if day else None,
            "total": money("total"), "tax": money("tax"), "balance": money("balance") if kind == "invoice" else None}


@router.get("/detail")
async def sales_detail(
    response: Response, start: date = Query(...), end: date = Query(...),
    user: dict = Depends(require_permission("view_own_accounts")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """Every sale of a period, line by line, so the page can open any total without asking again.

    The same lines, rep credit and customer scope as the scorecards, so a total
    here is the total that was clicked. No cost or margin, for anyone.
    """
    response.headers["Cache-Control"] = "private, no-store"
    check_period(start, end)
    source: dict = {}
    lines, quality = await load_sales_lines(
        adapter, db, user, start, end, net=True, lookback_days=0, source=source)
    papers: dict[str, dict] = {}
    for rows, prefix, kind in (("current_invoices", "", "invoice"), ("current_receipts", "receipt:", "receipt"),
                               ("current_credits", "credit:", "credit")):
        for row in source.get(rows) or []:
            if str(field(row, "status") or "").strip().casefold() not in EXCLUDED:
                papers[prefix + str(field(row, "qb_id") or field(row, "id") or "")] = _paper(row, kind)
    reps: dict[str, int] = {}
    accounts: dict[str, int] = {}
    items: dict[str, int] = {}
    documents: dict[str, int] = {}
    out: dict[str, list] = {"reps": [], "accounts": [], "items": [], "documents": [], "lines": []}

    def at(index: dict[str, int], rows: list, key: str, value) -> int:
        if key not in index:
            index[key] = len(rows)
            rows.append(value)
        return index[key]
    catalog = source.get("items") or {}
    for line in lines:
        if not start <= line.day <= end:
            continue
        rep = at(reps, out["reps"], line.rep_key, {"key": line.rep_key, "name": line.rep_label})
        account = at(accounts, out["accounts"], line.account_id, {
            "key": line.account_id, "name": line.account_name, "state": line.state, "territory": line.territory})
        item = at(items, out["items"], line.item_id, {
            "key": line.item_id, "name": line.item_name, "brand": line.brand,
            "sku": str((catalog.get(line.item_id) or {}).get("sku") or "")})
        paper = papers.get(line.invoice_id) or {"kind": "invoice" if line.is_order else "credit"}
        document = at(documents, out["documents"], line.invoice_id, {
            "key": line.invoice_id, "date": line.day.isoformat(), "account": account, "rep": rep, **paper})
        if len(out["lines"]) >= MAX_DETAIL_LINES:
            raise HTTPException(422, "Too many sales to open at once. Choose a shorter period")
        out["lines"].append([document, item, int(line.revenue * 100), None if line.qty is None else qty_str(line.qty)])
    return advisory_response({
        "period": {"start": start.isoformat(), "end": end.isoformat()}, **out,
        # Counted over the whole company, so it is not for a rep to see.
        "scope": quality["scope"], "invoices_invalid": quality["invoices_invalid"] if full_view(user) else None,
    }, source="connected_data")
