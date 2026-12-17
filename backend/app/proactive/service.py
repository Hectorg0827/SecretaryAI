"""Scoped persistence, delivery and worker lifecycle for one opt-in user."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta
from uuid import UUID, uuid5

from fastapi import HTTPException

from app.domain.contracts import ActionClass, ActionProposal
from app.domain.policy import PolicyEngine
from .engine import (
    Plan, expired, follow_up_quote, initial, next_briefing, next_scan, record, stamp, wake,
)
from .research import PublicReader, sources, stock, index_changes

TABLE = "lola_watches"
ROLES = {"owner", "manager"}


def enabled(cfg) -> bool:
    ref = getattr(cfg, "secretaryai_expected_supabase_project_ref", "").strip()
    return (getattr(cfg, "lola_watches_enabled", False) is True
            and getattr(cfg, "secretaryai_deployment_env", "") == "staging"
            and bool(getattr(cfg, "lola_watch_company_id", ""))
            and bool(ref) and ref != "xerktvdgjvjozvckjyfp")


def in_pilot(cfg, company):
    return enabled(cfg) and bool(company) and cfg.lola_watch_company_id == company


def active_actor(db, company, uid, expected=None):
    try:
        rows = (db.table("users").select("id,company_id,role,is_active")
                .eq("company_id", company).eq("id", uid).limit(2).execute().data)
    except Exception:
        raise HTTPException(503, "Identity check unavailable") from None
    if (not company or not uid or len(rows or []) != 1 or rows[0].get("id") != uid
            or rows[0].get("company_id") != company or rows[0].get("is_active") is not True
            or rows[0].get("role") not in ROLES or (expected and rows[0]["role"] != expected)):
        raise HTTPException(403, "Active owner or manager required")
    return dict(company_id=company, sub=uid, role=rows[0]["role"])


class Store:
    """Use inside synchronous FastAPI endpoints and Celery, never an async event loop."""
    def __init__(self, db, actor, cfg):
        if not in_pilot(cfg, actor.get("company_id")) or actor.get("role") not in ROLES:
            raise HTTPException(403, "Private watches unavailable")
        self.db, self.actor, self.cfg = db, actor, cfg
        self.company, self.uid = actor.get("company_id"), actor.get("sub")
        self.check()

    def check(self):
        active_actor(self.db, self.company, self.uid, self.actor["role"])

    def permit(self, action, draft=False):
        proposal = ActionProposal(
            action_type="lola_watch_" + action,
            action_class=ActionClass.DRAFT if draft else ActionClass.READ,
            description="Private watch · internal only", company_id=self.company, requested_by=self.uid,
        )
        decision = asyncio.run(PolicyEngine(self.company, self.db).evaluate(proposal))
        if decision.effect != "allow":
            raise HTTPException(403, "Watch action blocked by company policy")

    def scoped(self, query):
        return query.eq("company_id", self.company).eq("user_id", self.uid)

    def all(self):
        rows = self.scoped(self.db.table(TABLE).select("*")).order("created_at").limit(12).execute().data
        if not isinstance(rows, list) or any(r["company_id"] != self.company or r["user_id"] != self.uid for r in rows):
            raise HTTPException(503, "Private watch list unavailable")
        return rows

    def one(self, wid, revision):
        rows = self.scoped(self.db.table(TABLE).select("*")).eq("id", str(wid)).limit(1).execute().data
        if (not rows or rows[0]["company_id"] != self.company or rows[0]["user_id"] != self.uid
                or rows[0]["id"] != str(wid)):
            raise HTTPException(404, "Watch not found")
        if rows[0]["revision"] != revision:
            raise HTTPException(409, "Watch changed. Refresh and review the latest version.")
        return deepcopy(rows[0])

    def create(self, plan: Plan, request_id: UUID, now: datetime):
        self.permit("create", True)
        wid = str(uuid5(request_id, f"{self.company}/{self.uid}"))
        existing = self.all()
        config = plan.model_dump(mode="json")
        for row in existing:
            if row["id"] == wid and row["plan"] != config:
                raise HTTPException(409, "This request has already been used")
            if row["id"] == wid or row["plan"] == config:
                return row
        slots = set(range(1, 13)) - {r["slot"] for r in existing}
        if not slots:
            raise HTTPException(409, "Remove a watch to add another. Pilot limit is 12.")
        if expired(plan, now):
            raise HTTPException(422, "Choose a future end date")
        data = initial()
        record(data, now, "watch confirmed")
        row = dict(id=wid, company_id=self.company, user_id=self.uid, slot=min(slots), revision=1,
                   plan=config, data=data, paused=False, due_at=stamp(now), created_at=stamp(now))
        try:
            result = self.db.table(TABLE).insert(row).execute().data
        except Exception:
            raise HTTPException(503, "Could not confirm the save. Refresh before retrying.") from None
        if not result or result[0].get("id") != wid:
            raise HTTPException(503, "Watch save unconfirmed")
        return result[0]

    def commit(self, row, remove=False):
        self.check()
        table = self.db.table(TABLE)
        if remove:
            query = table.delete()
        else:
            patch = {key: row[key] for key in ("plan", "data", "due_at", "paused")}
            query = table.update(dict(patch, revision=row["revision"] + 1))
        result = (self.scoped(query).eq("id", row["id"]).eq("revision", row["revision"])
                  .execute().data)
        if len(result or []) != 1:
            raise HTTPException(409, "Concurrent change. Refresh to see the latest version.")
        return result[0]


def briefing(rows, now):
    """Return only this person's state. Never write to feed_events or shared briefing email."""
    watches, queue = [], []
    for row in rows:
        public = {k: deepcopy(row[k]) for k in ("id", "revision", "plan", "paused", "data", "due_at")}
        data, plan = public["data"], Plan.model_validate(public["plan"])
        data.pop("baselines", None)
        public["stopped"] = expired(plan, now)
        public["sources"] = sources(plan)
        if not public["paused"] and not public["stopped"]:
            wake(data, now)
            for i in data["items"]:
                if i["status"] != "open" or datetime.fromisoformat(i["visible_at"]) > now:
                    continue
                if i.get("review_only") and not i["urgent"] and not i["rating"] and not i["draft"]:
                    continue
                weight = i.get("priority", 0) + max(-2, min(2, data["bias"].get(i["kind"], 0)))
                queue.append((i["urgent"], weight, i["created_at"], row["id"], i["key"]))
        watches.append(public)
    urgent = sum(int(entry[0]) for entry in queue)
    ranked = sorted(queue, reverse=True)
    return dict(watches=watches, briefing=[dict(watch_id=w, key=k) for _, _, _, w, k in ranked[:urgent+3]],
                extra=max(0, len(queue)-urgent-3), as_of=stamp(now))


def scan(store: Store, row, now, reader, *, manual=False, prioritize=None):
    data, plan = row["data"], Plan.model_validate(row["plan"])
    if row["paused"] or expired(plan, now):
        raise HTTPException(409, "This watch has stopped")
    store.permit("research")
    wake(data, now)
    local_slot = next_briefing(plan, now)
    visible = now if manual or local_slot - now > timedelta(minutes=20) else local_slot
    failures = False
    for name in sources(plan):
        previous = data["coverage"].get(name, {})
        if getattr(reader, "enabled", True) is False:
            data["coverage"][name] = dict(status="Source unavailable · public research is off",
                                          success=previous.get("success"))
            continue
        candidate = deepcopy(data)
        try:
            status = index_changes(candidate, plan, name, reader, now, visible, prioritize)
            data = candidate
            partial = "unavailable" in status.lower()
            failures |= partial
            data["coverage"][name] = dict(status=status, success=previous.get("success") if partial else stamp(now))
        except Exception:
            failures = True
            data["coverage"][name] = dict(status="Check unavailable. Earlier findings retained.",
                                          success=previous.get("success"))
    if plan.topic == "inventory":
        candidate = deepcopy(data)
        try:
            status = stock(candidate, store.db, store.company, plan, now, visible)
            data = candidate
            data["coverage"]["Inventory"] = dict(status=status, success=stamp(now))
        except Exception:
            failures = True
            prior = data["coverage"].get("Inventory", {})
            data["coverage"]["Inventory"] = dict(status="Snapshot missing, stale or incomplete",
                                                 success=prior.get("success"))
    if plan.topic == "pricing":
        quote = data["quote"]
        if not quote:
            data["coverage"]["Quote"] = dict(status="Waiting for your first quote", success=None)
        else:
            status = follow_up_quote(data, plan, now, visible)
            data["coverage"]["Quote"] = dict(status=status, success=quote["as_of"])
    data["checked_at"] = stamp(now)
    record(data, now, "coverage gap" if failures else "checked")
    row["data"] = data
    due = next_scan(plan, now)
    if failures or plan.topic == "inventory":
        due = min(due, stamp(now + timedelta(hours=1)))
    row["due_at"] = due
    return store.commit(row)


def run_due(db, cfg, now, subscription, reader=None, prioritizer=None):
    """Discover due keys only. Reacquire each watch under its active owner."""
    if not enabled(cfg):
        return {"disabled": True}
    query = db.table(TABLE).select("company_id,user_id,id,revision")
    query = query.eq("company_id", cfg.lola_watch_company_id)
    rows = query.eq("paused", False).lte("due_at", stamp(now)).order("due_at").limit(40).execute().data
    reader = reader or PublicReader(cfg.lola_public_research_enabled)
    counts = {"checked": 0, "stopped": 0, "unavailable": 0}
    for key in rows:
        if not in_pilot(cfg, key.get("company_id")):
            counts["unavailable"] += 1
            continue
        try:
            user = active_actor(db, key["company_id"], key["user_id"])
            subscription(user=user, db=db)
            store = Store(db, user, cfg)
            row = store.one(key["id"], key["revision"])
            if expired(Plan.model_validate(row["plan"]), now):
                row["paused"] = True
                record(row["data"], now, "end date reached")
                store.commit(row)
                counts["stopped"] += 1
                continue
            rank = prioritizer(store, row) if prioritizer else None
            scan(store, row, now, reader, prioritize=rank)
            counts["checked"] += 1
        except Exception:
            # No tenant data in broker receipts. Move denied/failed keys out of the hot batch.
            counts["unavailable"] += 1
            try:
                q = db.table(TABLE).update({"due_at": stamp(now + timedelta(hours=1)),
                                            "revision": key["revision"] + 1})
                for column in ("company_id", "user_id", "id", "revision"):
                    q = q.eq(column, key[column])
                q.execute()
            except Exception:
                continue
    return counts
