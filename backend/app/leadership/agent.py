"""Typed investigation plans. The chat model proposes a graph, a leader confirms
it, and the worker delegates only bounded company-scoped reads. No model output
can name a Python function, write tool, recipient, tenant or approval."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.leadership import assignments as store


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Preferences(Strict):
    detail: Literal["brief", "detailed"] = "brief"
    compare: Literal["year", "period", "goal"] = "year"
    unit: Literal["dollars", "cases", "both"] = "both"
    tone: Literal["friendly", "formal", "direct"] = "friendly"
    cadence_hours: Literal[6, 24, 168] = 24


def preferences(db, company, actor, save=None):
    if not company or not actor:
        raise PermissionError
    table = db.table("lola_preferences")
    if save is not None:
        table.upsert(dict(company_id=company, user_id=actor, settings=save.model_dump()),
                     on_conflict="company_id,user_id").execute()
        return save
    rows = table.select("settings").eq("company_id", company).eq("user_id", actor).limit(1).execute().data
    return Preferences(**rows[0]["settings"]) if rows else None


def personal_context(db, company, actor):
    try:
        p = preferences(db, company, actor)
    except Exception:
        return ""
    if not p:
        return ""
    return (f"\n[Personal defaults] {p.detail}, {p.tone}. When relevant and supported by the data, "
            f"show {p.unit} and compare against "
            + {"year": "same dates last year", "period": "previous comparable period", "goal": "confirmed goals"}[p.compare]
            + ". Explicit requests take precedence. These defaults never authorize actions.")


class Step(Strict):
    specialist: Literal["sales", "collections", "inventory", "claims", "goals"]
    after: int | None = Field(default=None, ge=1, le=4)
    when: Literal["always", "risk", "clear"] = "always"
    threshold: int = Field(default=1, ge=1, le=100000)


class Investigation(Strict):
    objective: str = Field(min_length=5, max_length=200)
    steps: list[Step] = Field(min_length=2, max_length=5)
    cadence_hours: Literal[6, 24, 168] | None = None

    @model_validator(mode="after")
    def validate_graph(self):
        seen = set()
        for index, step in enumerate(self.steps):
            if step.specialist in seen or (step.after is not None and step.after > index):
                raise ValueError("Each specialist runs once and may only depend on a prior step")
            if step.when != "always" and step.after is None:
                raise ValueError("Conditional branches require a dependency")
            seen.add(step.specialist)
        return self


def propose(db, company, actor, body):
    p = preferences(db, company, actor) if body.cadence_hours is None else None
    key = str(uuid4())
    plan = body.model_copy(update={"cadence_hours": body.cadence_hours or (p.cadence_hours if p else 24)})
    entry = dict(company_id=company, created_by=actor, kind="investigation", source_id=key,
                 title=plan.objective, state="proposed", mode="recommend", next_check=None,
                 source_context={"plan": plan.model_dump()}, cadence_hours=plan.cadence_hours,
                 history=[dict(action="proposed", actor=actor, at=store.now().isoformat())])
    db.table(store.TABLE).insert(entry).execute()


def result(names):
    # Only a bounded sample is retained. Names are evidence, never executable text.
    return {"count": len(names), "examples": [str(n)[:100] for n in names[:5]]}


async def sales(db, cid, adapter, today):
    """Customers invoiced in the previous 30 complete days but absent in the latest 30."""
    from app.api.chat import _validated_account_rows
    start = today - timedelta(days=60)
    invoices = await adapter.get_invoices_between(start, today - timedelta(days=1))
    customers = await adapter.get_all_customers()
    if not customers or invoices is None:
        raise ValueError
    _, groups = _validated_account_rows(customers, invoices)
    names = {c.qb_id: c.name for c in customers}
    cutoff = today - timedelta(days=30)
    return result(sorted(names[k] for k, rows in groups.items()
                         if max(date.fromisoformat(str(r["date"])[:10]) for r in rows) < cutoff))


async def collections(db, cid, adapter, today):
    invoices = await adapter.get_open_invoice_summaries()
    if any(not i.due_date for i in invoices):
        raise ValueError
    return result([i.customer_name for i in invoices if i.due_date < today and store.money(i.balance) > 0])


async def inventory(db, cid, adapter, today):
    from app.api.chat import _qty_to_status
    items = await adapter.get_inventory_merged()
    if not items:
        raise ValueError
    statuses = [(_qty_to_status(i), i["product_name"]) for i in items]
    if any(s == "unassessed" for s, _ in statuses):
        raise ValueError
    return result([name for s, name in statuses if s in ("out_of_stock", "critical", "low")])


async def claims(db, cid, adapter, today):
    from app.bill_backs import core, service
    return result([r["claim_number"] for r in service.claims(db, cid)
                   if r["status"] in core.OPEN and r.get("expected_by") and core.day(r["expected_by"]) < today])


async def goals(db, cid, adapter, today):
    from app.leadership import goals as source
    active = [g for g in source.list_goals(db, cid) if g["status"] == "active" and g.get("target_value")]
    progress = await source.progress_for_goals(active, adapter=adapter, db=db, company_id=cid, today=today)
    if len(progress) != len(active):
        raise ValueError
    issues = []
    for g, p in zip(active, progress):
        finding = store.evaluate({"kind": "goal"}, p, today)
        if finding["code"] in ("review", "unavailable"):
            raise ValueError
        if finding["attention"]:
            issues.append(g["title"])
    return result(issues)


SPECIALISTS = dict(sales=sales, collections=collections, inventory=inventory, claims=claims, goals=goals)


async def delegate(step, prior, db, cid, adapter, at):
    unit = step.specialist
    if step.after:
        parent = prior[step.after - 1]["status"]
        if parent in ("blocked", "unavailable"):
            return dict(specialist=unit, status="blocked")
        if parent == "skipped" or step.when not in ("always", parent):
            return dict(specialist=unit, status="skipped")
    try:
        evidence = await asyncio.wait_for(SPECIALISTS[unit](db, cid, adapter, at.date()), timeout=60)
        return dict(specialist=unit, status="risk" if evidence["count"] >= step.threshold else "clear",
                    at=at.isoformat(), **evidence)
    except Exception:
        return dict(specialist=unit, status="unavailable")


async def investigate(db, cid, row, adapter, at, paused):
    context = row["source_context"].copy()
    plan = Investigation.model_validate(context["plan"])
    # Resume interrupted work only within the same observation window.
    start = datetime.fromisoformat(context["started"]) if context.get("started") else at
    if start.date() != at.date() or at - start > timedelta(minutes=45):
        context.pop("results", None)
        start = at
    prior = list(context.get("results", []))
    for step in plan.steps[len(prior):]:
        if paused():
            return 0
        outcome = await delegate(step, prior, db, cid, adapter, at)
        prior.append(outcome)
        context = dict(plan=context["plan"], started=start.isoformat(), results=list(prior))
        saved = store.update(db, cid, row, dict(source_context=context),
                             dict(action="delegated", specialist=step.specialist, status=outcome["status"]), at)
        if not saved:
            return 0
        row = saved[0]
    last = {item["specialist"]: item for item in row.get("finding", {}).get("evidence", [])}
    for item in prior:
        old = last.get(item["specialist"], {})
        if "count" in item and "count" in old:
            item["change"] = item["count"] - old["count"]
    incomplete = any(r["status"] in ("blocked", "unavailable") for r in prior)
    risks = [r["specialist"] for r in prior if r["status"] == "risk"]
    finding = dict(code="unavailable" if incomplete else "exceptions" if risks else "below_threshold",
                   attention=incomplete or bool(risks), evidence=prior,
                   step={"sales": "recover", "inventory": "restock", "collections": "collect",
                         "claims": "supplier", "goals": "review_goals"}[risks[0]]
                   if risks else ("retry" if incomplete else "monitor"))
    changes = store.checkpoint(row, finding, at)
    changes["source_context"] = {"plan": context["plan"]}
    return int(bool(store.update(db, cid, row, changes, dict(action="checked", code=finding["code"]), at)))


async def settlement_match(db, cid, adapter, claim, today):
    """Offer only a full, untouched, uniquely matching QuickBooks credit/check."""
    from app.bill_backs import core, service
    if claim["status"] not in ("sent", "approved", "part_paid") or not claim.get("sent_on"):
        return None
    sent = core.day(claim["sent_on"])
    total = store.money(claim["claimed_amount"])
    if claim.get("approved_amount") is not None and store.money(claim["approved_amount"]) != total:
        return None
    remaining = total - store.money(claim["received_amount"])
    if remaining <= 0 or not core.key(claim["supplier_ref"]):
        return None
    received = await adapter.get_supplier_money_received(sent)
    matches = service.suggested_payments(db, cid, claim, received)
    strong = [m for m in matches if m["strong"]]
    if len(strong) != 1:
        return None
    m = strong[0]
    docs = [d for d in received if d["kind"] == m["kind"] and d["id"] == m["id"]]
    if len(docs) != 1:
        return None
    doc = docs[0]
    if (not m["id"] or m["kind"] != claim["settlement_method"] or store.money(m["amount"]) != remaining
            or store.money(doc["amount"]) != remaining or not sent <= core.day(m["date"]) <= today
            or core.key(doc.get("supplier")) != core.key(claim["supplier_ref"])):
        return None
    return dict(method=m["kind"], amount=str(remaining.quantize(Decimal("0.01"))), reference=str(m["reference"]),
                received_on=str(m["date"]), quickbooks_id=str(m["id"]), supplier=claim["supplier_ref"],
                claim_number=claim["claim_number"])
