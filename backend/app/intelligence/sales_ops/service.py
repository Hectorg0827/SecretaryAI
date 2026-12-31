"""Customer service: returns analytics, customer issue alerts with drafted
replies, and "Where is my order?" answers.

Return reasons are classified with the existing ``ReturnsManagementEngine``
keyword classifier. Flags are signals for a person to look at, never verdicts:
a "possible fraud" flag means the pattern is unusual, not that anyone did
anything wrong. Drafted replies are only drafts; sending goes through the
approval queue (draft_and_wait).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional

from .common import ZERO, as_date, clean, dec, money, pct, qty_str

QUALITY_CATEGORIES = frozenset({"defective", "quality_concern", "expired"})
MIN_SAMPLE = 3


def classify_reason(reason: str) -> str:
    from app.intelligence.wholesale_distribution.returns_mgmt import (
        ReturnRecord, ReturnsManagementEngine,
    )
    engine = ReturnsManagementEngine(company_id="classification-only")
    record = ReturnRecord(return_id="x", customer_id="x", supplier_id="x", sku="x",
                          units=1, unit_cost=0, return_reason=reason or "")
    return engine.classify_return(record).value


def returns_analytics(
    returns: Iterable[Mapping[str, Any]], sold_qty_by_sku: Mapping[str, Decimal] | None = None,
    sold_qty_by_account: Mapping[str, Decimal] | None = None, *,
    sku_rate_alert_pct: Decimal = Decimal("5"), account_rate_alert_pct: Decimal = Decimal("10"),
) -> dict:
    sold_qty_by_sku = sold_qty_by_sku or {}
    sold_qty_by_account = sold_qty_by_account or {}
    by_sku: dict[str, dict] = defaultdict(lambda: {"cases": ZERO, "credit": ZERO, "count": 0,
                                                   "reasons": Counter(), "lots": Counter(), "accounts": set()})
    by_account: dict[str, dict] = defaultdict(lambda: {"cases": ZERO, "credit": ZERO, "count": 0,
                                                       "reasons": Counter(), "name": "", "no_reason": 0})
    by_reason: dict[str, dict] = defaultdict(lambda: {"cases": ZERO, "count": 0})
    for r in returns:
        sku = clean(r.get("sku"), 120)
        account = clean(r.get("account_ref"), 150)
        cases = dec(r.get("cases"))
        if not sku or not account or cases is None or cases <= 0:
            continue
        credit = dec(r.get("credit_amount")) or ZERO
        category = clean(r.get("reason_code"), 40) or classify_reason(str(r.get("reason") or ""))
        s = by_sku[sku]
        s["cases"] += cases; s["credit"] += credit; s["count"] += 1
        s["reasons"][category] += 1; s["accounts"].add(account)
        if r.get("lot_code"):
            s["lots"][clean(r.get("lot_code"), 120)] += 1
        a = by_account[account]
        a["cases"] += cases; a["credit"] += credit; a["count"] += 1
        a["reasons"][category] += 1
        a["name"] = a["name"] or clean(r.get("account_name"), 150)
        if category == "unclassified":
            a["no_reason"] += 1
        by_reason[category]["cases"] += cases
        by_reason[category]["count"] += 1

    flags: list[dict] = []
    sku_rows = []
    for sku, s in by_sku.items():
        sold = sold_qty_by_sku.get(sku)
        rate = pct(s["cases"], sold) if sold else None
        quality = sum(n for c, n in s["reasons"].items() if c in QUALITY_CATEGORIES)
        top_lot = s["lots"].most_common(1)
        sku_rows.append({
            "sku": sku, "returns": s["count"], "cases": qty_str(s["cases"]), "credit": money(s["credit"]),
            "return_rate_pct": rate, "accounts": len(s["accounts"]),
            "reasons": dict(s["reasons"]), "top_lot": top_lot[0][0] if top_lot else None,
        })
        if quality >= MIN_SAMPLE and len(s["accounts"]) >= 2:
            flags.append({"type": "possible_quality_problem", "sku": sku,
                          "why": f"{quality} quality-type returns from {len(s['accounts'])} accounts"
                                 + (f"; lot {top_lot[0][0]} appears {top_lot[0][1]} times" if top_lot and top_lot[0][1] >= 2 else "")})
        if rate is not None and Decimal(rate) >= sku_rate_alert_pct and s["count"] >= MIN_SAMPLE:
            flags.append({"type": "high_return_rate", "sku": sku, "why": f"{rate}% of cases sold came back"})
    account_rows = []
    for account, a in by_account.items():
        sold = sold_qty_by_account.get(account)
        rate = pct(a["cases"], sold) if sold else None
        account_rows.append({
            "account_ref": account, "account_name": a["name"] or account, "returns": a["count"],
            "cases": qty_str(a["cases"]), "credit": money(a["credit"]), "return_rate_pct": rate,
            "reasons": dict(a["reasons"]),
        })
        if a["count"] >= MIN_SAMPLE and rate is not None and Decimal(rate) >= account_rate_alert_pct:
            flags.append({"type": "possible_fraud_or_abuse", "account_ref": account,
                          "why": f"{a['count']} returns, {rate}% of cases bought; review before more credits"})
        elif a["count"] >= MIN_SAMPLE and a["no_reason"] * 2 >= a["count"]:
            flags.append({"type": "possible_fraud_or_abuse", "account_ref": account,
                          "why": f"{a['no_reason']} of {a['count']} returns have no clear reason"})
    sku_rows.sort(key=lambda r: (-Decimal(r["cases"]), r["sku"]))
    account_rows.sort(key=lambda r: (-Decimal(r["cases"]), r["account_ref"]))
    return {
        "by_sku": sku_rows, "by_account": account_rows,
        "by_reason": [{"reason": k, "returns": v["count"], "cases": qty_str(v["cases"])}
                      for k, v in sorted(by_reason.items(), key=lambda kv: (-kv[1]["count"], kv[0]))],
        "flags": flags,
        "basis": "Flags are signals for review, not findings of fault. Rates need sales volume; "
                 "missing volume shows no rate.",
    }


def draft_issue_reply(*, account_name: str, issue_type: str, details: str, rep_name: str = "") -> dict:
    """A plain draft reply. It is never sent from here."""
    name = clean(account_name, 120) or "there"
    opener = {
        "return": "Thank you for letting us know about the return.",
        "quality": "Thank you for telling us about the product problem; we take quality seriously.",
        "late_delivery": "I'm sorry your delivery is late.",
        "billing": "Thank you for raising the billing question.",
    }.get(issue_type, "Thank you for reaching out.")
    body = (
        f"Hi {name},\n\n{opener} We are looking into it now"
        + (f" ({clean(details, 300)})" if details else "")
        + " and will come back to you with next steps shortly.\n\n"
        + f"Best regards,\n{clean(rep_name, 80) or 'Customer Service'}"
    )
    return {"subject": f"Re: your {issue_type.replace('_', ' ')}", "body": body,
            "status": "draft_requires_approval"}


def where_is_my_order(orders: Iterable[Mapping[str, Any]], query: str) -> dict:
    """Answer from the order queue only. Unknown is said plainly."""
    q = clean(query, 150).lower()
    if not q:
        return {"found": False, "answer": "Tell me the order number, account or SKU."}
    matches = []
    for o in orders:
        hay = " ".join(str(o.get(k) or "") for k in ("id", "source_ref", "account_name", "account_ref", "notes")).lower()
        skus = " ".join(str(l.get("sku")) for l in (o.get("lines") or []) if isinstance(l, Mapping)).lower()
        if q in hay or q in skus:
            matches.append(o)
    if not matches:
        return {"found": False, "answer": f"No order in the queue matches '{clean(query, 80)}'. "
                                          "It may not have been entered yet."}
    matches.sort(key=lambda o: str(o.get("updated_at") or o.get("created_at") or ""), reverse=True)
    answers = []
    for o in matches[:5]:
        status = o.get("status") or "unknown"
        when = o.get("delivery_date") or o.get("requested_date")
        text = {
            "needs_review": "received and waiting for someone to confirm the details",
            "new": "received and waiting for the pre-ship check",
            "checked": "checked and waiting for approval",
            "on_hold": "on hold" + (f": {o.get('hold_reason')}" if o.get("hold_reason") else ""),
            "approved": "approved and waiting to be scheduled",
            "scheduled": f"scheduled for delivery{f' on {when}' if when else ''}",
            "shipped": "shipped (as reported by the warehouse)",
            "delivered": "delivered (as reported)",
            "cancelled": "cancelled",
        }.get(status, "in an unknown state — verify with the order desk")
        answers.append({"order_id": o.get("id"), "account_name": o.get("account_name"),
                        "status": status, "answer": f"Order for {o.get('account_name') or 'this account'} is {text}."})
    return {"found": True, "matches": answers, "answer": answers[0]["answer"],
            "basis": "Order queue status as recorded in Lion BI; carrier tracking is not checked."}
