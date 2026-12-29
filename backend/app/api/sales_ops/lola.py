"""Lola chat context for a rep's own accounts and "Where is my order?".

The context returned here becomes part of Lola's UNTRUSTED data block (the
chat layer wraps it in data-only delimiters). It is built only from records
the caller may see: a sales rep gets accounts and orders assigned to them,
nothing else. Failures say the data is unavailable; they never invent figures.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import timedelta

from fastapi import HTTPException

from app.intelligence.sales_ops import account_intel, service
from app.intelligence.net_sales import OTHER_ITEM_ID
from app.intelligence.sales_ops.common import ZERO, clean, money

from app.utils.company_date import company_today

from ._shared import load_sales_lines, perms, rows

log = logging.getLogger(__name__)

_OWN = re.compile(
    r"\b(my|mine)\b[^.?!]{0,40}\b(accounts?|customers?|orders?|territory|scorecard|sales|stores?)\b"
    r"|\bmis?\b[^.?!]{0,40}\b(cuentas?|clientes?|pedidos?|[oó]rdenes|orden|territorio|zona|ventas?|tiendas?"
    r"|resultados|comisi[oó]n|comisiones)\b", re.I)
_ORDER = re.compile(
    r"\bwhere(?:'s|\s+is|\s+are)\s+(?:my|the|our|this|that)\s+orders?\b|\border\s+status\b|\bwismo\b"
    r"|\bwhen\s+will\b[^.?!]{0,60}\b(?:deliver(?:ed|y)?|arrive)\b"
    r"|\bd[oó]nde\s+est[aá]n?\s+(?:mis?|el|los|la|las|nuestros?|nuestras?|est[ea]|es[ea])\s+(?:pedidos?|orden|[oó]rdenes)\b"
    r"|\bestado\s+(?:del?|de\s+(?:mi|la|los|mis))\s+(?:pedidos?|orden|[oó]rdenes)\b"
    r"|\bcu[aá]ndo\b[^.?!]{0,60}\b(?:llegan?|llegar[aá]n?|entregan?|entregar[aá]n?)\b", re.I)


def is_own_scope_question(message: str) -> bool:
    text = str(message or "")
    return bool(_OWN.search(text) or _ORDER.search(text))


def is_order_status_question(message: str) -> bool:
    return bool(_ORDER.search(str(message or "")))


def _orders_for(user: dict, db) -> list[dict]:
    query = db.table("order_queue").select(
        "id,source_ref,account_name,account_ref,notes,lines,status,hold_reason,delivery_date,"
        "requested_date,updated_at,created_at,assigned_rep_id").eq("company_id", user["company_id"])
    if "view_orders" not in perms(user):
        query = query.eq("assigned_rep_id", user.get("sub"))
    return rows(query.order("created_at", desc=True).limit(500).execute())


def order_status_chat_context(user: dict, db, message: str) -> str:
    try:
        orders = _orders_for(user, db)
    except Exception:
        log.warning("Lola order status source unavailable")
        return "[Order queue] Unavailable right now. Say so; do not guess an order status."
    text = str(message or "").lower()
    matched = [o for o in orders if (
        (len(str(o.get("account_name") or "")) >= 3 and str(o["account_name"]).lower() in text)
        or (o.get("source_ref") and str(o["source_ref"]).lower() in text)
        or (o.get("id") and str(o["id"]).lower() in text))]
    if not matched:
        return ("[Order queue] No order you can see matches this question. Ask for the account name "
                "or order number; do not guess a status.")
    answers = [service.where_is_my_order([o], str(o["id"]))["answer"] for o in matched[:5]]
    return "[Order queue status — recorded in Lion BI, carrier tracking not checked]\n" + "\n".join(answers)


async def rep_scoped_chat_context(user: dict, adapter, db, message: str) -> str:
    parts: list[str] = []
    today = company_today(db, user["company_id"])
    try:
        lines, quality = await load_sales_lines(adapter, db, user, today - timedelta(days=89), today, net=True)
    except HTTPException:
        lines, quality = None, None
    if lines is None:
        parts.append("[Your accounts] Sales data is unavailable right now. Say so; do not guess.")
    else:
        recent_start = today - timedelta(days=89)
        revenue: dict[str, tuple[str, object]] = {}
        for line in lines:
            if line.day >= recent_start:
                name, total = revenue.get(line.account_id, (line.account_name, ZERO))
                revenue[line.account_id] = (name, total + line.revenue)
        # Buying habits are about products bought, not about money given back.
        lines = [line for line in lines if line.is_order and line.item_id != OTHER_ITEM_ID]
        top = sorted(revenue.items(), key=lambda kv: (-kv[1][1], kv[0]))[:10]
        dropped = []
        for account_id in sorted({l.account_id for l in lines}):
            exp = account_intel.explain_account(lines, account_id, today)
            if exp["dropped"]:
                dropped.append({"account": exp["account_name"], "change_pct": exp["change_pct"],
                                "reasons": [r["text"] for r in exp["reasons"]]})
        summary = {
            "scope": "Only accounts assigned to you in Lion BI",
            "accounts_with_sales_last_90_days": len(revenue),
            "top_accounts_last_90_days": [{"account": clean(n, 120), "revenue": money(v)} for _, (n, v) in top],
            "dormant_accounts": [{"account": d["account_name"], "days_since_order": d["days_since_order"]}
                                 for d in account_intel.dormant_accounts(lines, today)[:10]],
            "dropping_accounts": dropped[:10],
            "basis": "Sales are QuickBooks invoices and sales receipts minus credits, refunds and discounts, before tax. Explanations are patterns to confirm.",
        }
        parts.append("[Your accounts]\n" + json.dumps(summary, ensure_ascii=False))
    if is_order_status_question(message):
        parts.append(order_status_chat_context(user, db, message))
    parts.append("Answer only from the records above. Never describe other reps' accounts or company totals.")
    return "\n\n".join(parts)
