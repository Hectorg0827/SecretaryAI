"""Scoped persistence, delivery and worker lifecycle for one opt-in user."""
from __future__ import annotations

import asyncio
import os
import re
from copy import deepcopy
from datetime import datetime, timedelta
from uuid import UUID, uuid5

from fastapi import HTTPException

from app.domain.contracts import ActionClass, ActionProposal
from app.domain.policy import PolicyEngine, PolicySourceUnavailable
from .engine import (
    Plan, expired, follow_up_quote, initial, next_briefing, next_scan, record, stamp, wake,
)
from .research import PublicReader, sources, stock, index_changes

ROLES = {"owner", "manager"}
# Settings checks that the API and SQL URLs agree with the configured ref.
# A matching pair can still point at a real deployment mislabeled "staging".
NON_PILOT_PROJECTS = frozenset({
    "fbozcejrrfgnufstadli",  # production
    "xerktvdgjvjozvckjyfp",  # shared staging
    "gpeytsazslopipmplixe", "toujmmvlgktprabjbccq",  # reserved projects
    "djfcginvavwuyfxxlyjv", "keopiqwmcrftydjvztev", "ontqkqgofkghsdgtqwsm",
})


def enabled(cfg) -> bool:
    ref = getattr(cfg, "secretaryai_expected_supabase_project_ref", "").strip()
    return (getattr(cfg, "lola_watches_enabled", False) is True
            and getattr(cfg, "secretaryai_deployment_env", "") == "staging"
            and os.getenv("RAILWAY_ENVIRONMENT_NAME") == "staging"
            and bool(getattr(cfg, "lola_watch_company_id", ""))
            and re.fullmatch(r"[a-z0-9]{20}", ref) is not None
            and ref not in NON_PILOT_PROJECTS)


def in_pilot(cfg, company):
    return enabled(cfg) and bool(company) and cfg.lola_watch_company_id == company


def watch_rows(db, cfg, actor, op, wid=None, revision=None, **values):
    """No direct table grants. SQL rechecks the deployment and owner on every operation."""
    try:
        result = db.rpc("lola_watch_access", dict(
            p_project=cfg.secretaryai_expected_supabase_project_ref.strip(),
            p_company=cfg.lola_watch_company_id, p_actor=actor, p_op=op,
            p_id=wid, p_revision=revision, p_values=values,
        )).execute().data
        if not isinstance(result, list):
            raise ValueError("Unexpected response")
        return result
    except Exception:
        raise HTTPException(503, "Private watch storage unavailable. Refresh before retrying.") from None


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
        tier = ActionClass.DRAFT if draft else ActionClass.READ
        proposal = ActionProposal(
            action_type="lola_watch_" + action,
            capability="lola_watch_" + action,
            action_class=ActionClass.DESTRUCTIVE if action == "remove" else tier,
            description="Private watch · internal only", company_id=self.company, requested_by=self.uid,
        )
        try:
            decision = asyncio.run(PolicyEngine(self.company, self.db).evaluate(proposal))
        except PolicySourceUnavailable:
            raise HTTPException(503, "Company policy unavailable") from None
        if decision.effect != "allow":
            raise HTTPException(403, "Watch action blocked by company policy")

    def all(self):
        rows = watch_rows(self.db, self.cfg, self.uid, "list")
        if not isinstance(rows, list) or any(r["company_id"] != self.company or r["user_id"] != self.uid for r in rows):
            raise HTTPException(503, "Private watch list unavailable")
        return rows

    def one(self, wid, revision):
        rows = watch_rows(self.db, self.cfg, self.uid, "get", str(wid))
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
        result = watch_rows(self.db, self.cfg, self.uid, "create", wid,
                            slot=min(slots), plan=config, data=data, due_at=stamp(now))
        if not result or result[0].get("id") != wid:
            raise HTTPException(503, "Watch save unconfirmed")
        return result[0]

    def commit(self, row, remove=False):
        self.check()
        patch = {} if remove else {key: row[key] for key in ("plan", "data", "due_at", "paused")}
        result = watch_rows(self.db, self.cfg, self.uid, "remove" if remove else "save",
                            row["id"], row["revision"], **patch)
        if len(result) != 1 or result[0].get("id") != row["id"]:
            raise HTTPException(409, "Concurrent change. Refresh to see the latest version.")
        return result[0]


def briefing(rows, now):
    """Return only this person's state. Never write to feed_events or shared briefing email."""
    watches, queue = [], []
    for row in rows:
        public = {k: deepcopy(row[k]) for k in ("id", "revision", "plan", "paused", "data", "due_at")}
        data, plan = public["data"], Plan.model_validate(public["plan"])
        data.pop("baselines", None)
        data["items"] = [i for i in data["items"] if datetime.fromisoformat(i["visible_at"]) <= now]
        public["stopped"] = expired(plan, now)
        public["sources"] = sources(plan)
        if not public["paused"] and not public["stopped"]:
            wake(data, now)
            for i in data["items"]:
                if i["status"] != "open":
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
            failures = True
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
    store.commit(row)
    return not failures


def run_due(db, cfg, now, subscription, reader=None, prioritizer=None):
    """Discover due keys only. Reacquire each watch under its active owner."""
    if not enabled(cfg):
        return {"disabled": True}
    rows = watch_rows(db, cfg, None, "due", before=stamp(now))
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
            complete = scan(store, row, now, reader, prioritize=rank)
            counts["checked" if complete else "unavailable"] += 1
        except Exception:
            # No tenant data in broker receipts. Move denied/failed keys out of the hot batch.
            counts["unavailable"] += 1
            try:
                watch_rows(db, cfg, key["user_id"], "retry", key["id"], key["revision"],
                           due_at=stamp(now + timedelta(hours=1)))
            except Exception:
                continue
    return counts
