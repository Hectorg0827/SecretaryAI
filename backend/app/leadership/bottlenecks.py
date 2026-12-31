"""Bottleneck finder: where work is piling up, ranked.

Reads only the tenant's own records (each query filtered by company_id):
pending approvals and unsent draft replies (``drafts``), workflow runs waiting
for approval, stalled purchase orders (``purchasing_orders``), shipments with
no tracking event for a while (``logistics_events``) and overdue follow-ups
(``follow_up_notes``). A source that cannot be read is reported as
unavailable, never as "nothing waiting".
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

STALLED_PO_DAYS = 14
STALLED_SHIPMENT_DAYS = 14
APPROVAL_SLA_DAYS = 2
DONE_SHIPMENT_CODES = {"delivered", "pod_received"}
_REPLY_TYPES = ("email", "reply")


def _when(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _age_days(value: Any, now: datetime) -> Optional[int]:
    when = _when(value)
    return None if when is None else max(0, (now - when).days)


def _rows(db, table: str, company_id: str, columns: str, build: Callable | None = None) -> list[dict]:
    q = db.table(table).select(columns).eq("company_id", company_id)
    if build:
        q = build(q)
    data = q.limit(1000).execute().data
    if not isinstance(data, list):
        raise RuntimeError("no result")
    return [r for r in data if isinstance(r, dict) and r.get("company_id") == company_id]


def _category(key: str, label: str, items: list[dict], *, threshold: int, owner_hint: str) -> dict:
    ages = [i["age_days"] for i in items if i.get("age_days") is not None]
    oldest = max(ages) if ages else None
    overdue = sum(1 for a in ages if a >= threshold)
    # Rank: work past its expected time counts most, then volume, then oldest age.
    score = overdue * 10 + len(items) + (oldest or 0)
    items = sorted(items, key=lambda i: -(i.get("age_days") or 0))
    return {"key": key, "label": label, "status": "ok", "count": len(items),
            "past_threshold": overdue, "threshold_days": threshold, "oldest_age_days": oldest,
            "score": score, "who_can_unblock": owner_hint, "items": items[:5]}


def find_bottlenecks(db, company_id: str, *, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today: date = now.date()
    categories: list[dict] = []
    unavailable: list[dict] = []

    def guard(key: str, label: str, fn: Callable[[], dict]) -> None:
        try:
            categories.append(fn())
        except Exception:
            log.warning("Bottleneck source unavailable")
            unavailable.append({"key": key, "label": label, "status": "unavailable"})

    def drafts() -> list[dict]:
        return _rows(db, "drafts", company_id, "id,company_id,action_type,status,created_at",
                     lambda q: q.eq("status", "pending"))

    cached: dict[str, list[dict]] = {}

    def pending() -> list[dict]:
        if "d" not in cached:
            cached["d"] = drafts()
        return cached["d"]

    def approvals() -> dict:
        items = [{"id": d["id"], "what": str(d.get("action_type") or "action").replace("_", " "),
                  "age_days": _age_days(d.get("created_at"), now)}
                 for d in pending() if not any(t in str(d.get("action_type") or "") for t in _REPLY_TYPES)]
        return _category("pending_approvals", "Actions waiting for approval", items,
                         threshold=APPROVAL_SLA_DAYS, owner_hint="owner or manager (approval queue)")

    def replies() -> dict:
        items = [{"id": d["id"], "what": str(d.get("action_type") or "draft").replace("_", " "),
                  "age_days": _age_days(d.get("created_at"), now)}
                 for d in pending() if any(t in str(d.get("action_type") or "") for t in _REPLY_TYPES)]
        return _category("unanswered_drafts", "Draft replies not yet reviewed", items,
                         threshold=1, owner_hint="whoever owns the inbox")

    def workflows() -> dict:
        rows = _rows(db, "workflow_runs", company_id, "id,company_id,workflow_name,status,started_at",
                     lambda q: q.eq("status", "awaiting_approval"))
        items = [{"id": r["id"], "what": r.get("workflow_name") or "workflow",
                  "age_days": _age_days(r.get("started_at"), now)} for r in rows]
        return _category("workflows_waiting", "Automations paused for approval", items,
                         threshold=APPROVAL_SLA_DAYS, owner_hint="owner or manager")

    def purchase_orders() -> dict:
        rows = _rows(db, "purchasing_orders", company_id,
                     "id,company_id,po_number,supplier_ref,status,updated_at",
                     lambda q: q.in_("status", ["draft", "approved", "partially_received"]))
        items = []
        for r in rows:
            age = _age_days(r.get("updated_at"), now)
            if age is not None and age >= STALLED_PO_DAYS:
                items.append({"id": r["id"], "what": f"PO {r.get('po_number')} ({r.get('status')})",
                              "supplier": r.get("supplier_ref"), "age_days": age})
        return _category("stalled_purchase_orders", "Purchase orders with no progress", items,
                         threshold=STALLED_PO_DAYS, owner_hint="purchasing")

    def shipments() -> dict:
        rows = _rows(db, "logistics_events", company_id, "company_id,shipment_id,code,recorded_at")
        last: dict[str, str] = {}
        done: set[str] = set()
        for r in rows:
            sid = str(r.get("shipment_id") or "")
            if not sid:
                continue
            if r.get("code") in DONE_SHIPMENT_CODES:
                done.add(sid)
            if str(r.get("recorded_at") or "") > last.get(sid, ""):
                last[sid] = str(r.get("recorded_at"))
        items = []
        for sid, when in last.items():
            age = _age_days(when, now)
            if sid not in done and age is not None and age >= STALLED_SHIPMENT_DAYS:
                items.append({"id": sid, "what": f"Shipment {sid}: no new tracking event",
                              "age_days": age})
        return _category("stalled_shipments", "Shipments with no tracking update", items,
                         threshold=STALLED_SHIPMENT_DAYS, owner_hint="logistics / forwarder")

    def follow_ups() -> dict:
        rows = _rows(db, "follow_up_notes", company_id, "id,company_id,text,account_name,due_date,done",
                     lambda q: q.eq("done", False))
        items = []
        for r in rows:
            try:
                due = date.fromisoformat(str(r.get("due_date"))[:10]) if r.get("due_date") else None
            except ValueError:
                due = None
            if due and due < today:
                items.append({"id": r["id"], "what": str(r.get("text") or "")[:120],
                              "account": r.get("account_name"), "age_days": (today - due).days})
        return _category("overdue_tasks", "Overdue follow-ups", items, threshold=1,
                         owner_hint="the person who set the follow-up")

    guard("pending_approvals", "Actions waiting for approval", approvals)
    guard("unanswered_drafts", "Draft replies not yet reviewed", replies)
    guard("workflows_waiting", "Automations paused for approval", workflows)
    guard("stalled_purchase_orders", "Purchase orders with no progress", purchase_orders)
    guard("stalled_shipments", "Shipments with no tracking update", shipments)
    guard("overdue_tasks", "Overdue follow-ups", follow_ups)

    ranked = sorted((c for c in categories if c["count"]), key=lambda c: -c["score"])
    for rank, cat in enumerate(ranked, start=1):
        cat["rank"] = rank
    return {
        "as_of": now.isoformat(),
        "ranked": ranked,
        "clear": [c["key"] for c in categories if not c["count"]],
        "unavailable": unavailable,
        "source": "Lion BI records (approval queue, workflows, purchasing, logistics, follow-ups)",
        "method": "Score = 10 x items past their expected time + item count + oldest age in days.",
    }


def bottlenecks_text(result: dict) -> str:
    lines = []
    for c in result.get("ranked", [])[:5]:
        lines.append(f"{c['rank']}. {c['label']}: {c['count']} waiting, {c['past_threshold']} past "
                     f"{c['threshold_days']} day(s), oldest {c['oldest_age_days']} day(s).")
    if result.get("unavailable"):
        lines.append("Could not check: " + ", ".join(u["label"] for u in result["unavailable"]))
    return "\n".join(lines) if lines else "No work is piling up in the checked areas."
