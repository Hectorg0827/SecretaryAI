"""Team workspace API: tasks, company knowledge base, onboarding checklists,
office templates, role-based Lola home and Lola's team answers.

Tenant isolation: every query filters by the authenticated company_id taken
from the signed session (never from the request body), and the caller's
current role/active bit is re-read from the database on each request so a
stale JWT cannot keep removed privileges. Tables also have RLS (see
backend/supabase/migrations/20261221110100_team_workspace.sql).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.deps import get_db
from app.auth.rbac import ROLE_PERMISSIONS, require_permission
from app.intelligence.hr import checklists
from app.intelligence.team import knowledge, office, role_home, tasks as task_rules

router = APIRouter()
log = logging.getLogger(__name__)

_TASK_COLUMNS = ("id,company_id,title,details,assigned_to,created_by,source,source_ref,status,"
                 "priority,due_at,remind_at,last_reminded_at,follow_up_of,completed_at,"
                 "created_at,updated_at")
_DOC_COLUMNS = "id,company_id,title,body,category,visible_roles,archived_at,created_at,updated_at"
_TEMPLATE_ROLES = Literal[
    "manager", "sales_rep", "back_office", "viewer", "warehouse", "compliance", "accounting",
    "finance_controller", "ar_specialist", "ap_specialist", "pricing_billbacks",
]
_VISIBLE_ROLE = Literal[
    "sales_rep", "back_office", "viewer", "warehouse", "compliance", "accounting",
]


# ── identity ─────────────────────────────────────────────────────────────
def _actor(db, user: dict) -> dict:
    """Re-read the caller from the database: same company, same role, active."""
    identity, company, role = user.get("sub"), user.get("company_id"), user.get("role")
    if not identity or not company or not role:
        raise HTTPException(status_code=403, detail="Workspace not authorized")
    try:
        rows = (db.table("users").select("id,company_id,role,is_active")
                .eq("id", identity).eq("company_id", company).limit(2).execute().data)
    except Exception:
        raise HTTPException(status_code=503, detail="Workspace authorization unavailable") from None
    if (len(rows or []) != 1 or rows[0].get("role") != role
            or rows[0].get("is_active") is not True):
        raise HTTPException(status_code=403, detail="Workspace not authorized")
    perms = ROLE_PERMISSIONS.get(role, set())
    return {"id": identity, "company_id": company, "role": role,
            "is_manager": "manage_team_tasks" in perms,
            "can_manage_knowledge": "manage_knowledge" in perms}


def _require_manager(actor: dict) -> None:
    if not actor["is_manager"]:
        raise HTTPException(status_code=403, detail="Only an owner or manager can do this")


def _rows(query, what: str) -> list[dict]:
    try:
        data = query.execute().data
    except Exception:
        log.warning("Workspace read unavailable (%s)", what)
        raise HTTPException(status_code=503, detail=f"{what} unavailable") from None
    if not isinstance(data, list):
        raise HTTPException(status_code=503, detail=f"{what} unavailable")
    return data


def _write(query, what: str) -> list[dict]:
    try:
        data = query.execute().data
    except Exception:
        log.warning("Workspace write failed (%s)", what)
        raise HTTPException(status_code=409, detail=f"{what} could not be saved") from None
    if not data:
        raise HTTPException(status_code=409, detail=f"{what} changed; refresh and retry")
    return data


def _can_use_workspace(role: str | None) -> bool:
    """Viewers and finance-only staff cannot open tasks or checklists, so
    work must never be assigned to them."""
    return "use_team_workspace" in ROLE_PERMISSIONS.get(role or "", set())


def _company_member(db, company_id: str, user_id: str) -> dict:
    """An active member of this company who can use the team workspace."""
    rows = _rows(db.table("users").select("id,full_name,role,is_active")
                 .eq("id", user_id).eq("company_id", company_id).limit(2), "Team member lookup")
    if len(rows) != 1 or rows[0].get("is_active") is not True:
        raise HTTPException(status_code=404, detail="Team member not found")
    if not _can_use_workspace(rows[0].get("role")):
        raise HTTPException(status_code=422,
                            detail="This person's role cannot use tasks or checklists")
    return rows[0]


def _audit(db, actor: dict, event: str, metadata: dict) -> None:
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=actor["company_id"], event_type=event,
                          actor_id=actor["id"], capability="team_workspace",
                          path_used="api", metadata=metadata)
    except Exception:
        log.warning("Workspace audit event unavailable")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        raise HTTPException(status_code=422, detail="Times must include a timezone")
    return value.isoformat()


def _event(db, actor_id: str | None, company_id: str, task_id: str, kind: str, note: str = "") -> None:
    try:
        db.table("team_task_events").insert({
            "company_id": company_id, "task_id": task_id, "event_type": kind,
            "actor_id": actor_id, "note": note[:2000],
        }).execute()
    except Exception:
        log.warning("Task history event could not be recorded")


# ── tasks ────────────────────────────────────────────────────────────────
class CreateTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    details: str = Field(default="", max_length=4000)
    assigned_to: UUID | None = None
    priority: Literal["low", "normal", "high"] = "normal"
    due_at: datetime | None = None
    remind_at: datetime | None = None
    follow_up_of: UUID | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Title is required")
        return value


class AlertTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alert_ref: str = Field(min_length=3, max_length=200, pattern=r"^[A-Za-z0-9_.:\-/]+$")
    title: str = Field(min_length=1, max_length=200)
    details: str = Field(default="", max_length=4000)
    assigned_to: UUID
    priority: Literal["low", "normal", "high"] = "normal"
    due_at: datetime | None = None


class UpdateTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["open", "in_progress", "done", "cancelled"] | None = None
    assigned_to: UUID | None = None
    due_at: datetime | None = None
    remind_at: datetime | None = None
    priority: Literal["low", "normal", "high"] | None = None
    note: str = Field(default="", max_length=2000)


def _load_task(db, actor: dict, task_id: UUID) -> dict:
    rows = _rows(db.table("team_tasks").select(_TASK_COLUMNS)
                 .eq("id", str(task_id)).eq("company_id", actor["company_id"]).limit(2), "Task")
    if len(rows) != 1 or not task_rules.can_view(rows[0], user_id=actor["id"],
                                                 is_manager=actor["is_manager"]):
        raise HTTPException(status_code=404, detail="Task not found")
    return rows[0]


def _my_tasks(db, actor: dict, status: str | None = None) -> list[dict]:
    found: dict[str, dict] = {}
    for column in ("assigned_to", "created_by"):
        query = (db.table("team_tasks").select(_TASK_COLUMNS)
                 .eq("company_id", actor["company_id"]).eq(column, actor["id"]))
        if status:
            query = query.eq("status", status)
        for row in _rows(query.order("due_at").limit(200), "Tasks"):
            found[str(row["id"])] = row
    return sorted(found.values(), key=lambda t: (t.get("due_at") is None, t.get("due_at") or ""))


@router.get("/tasks")
async def list_tasks(
    response: Response,
    scope: Literal["mine", "team"] = "mine",
    status: Literal["open", "in_progress", "done", "cancelled"] | None = None,
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    response.headers["Cache-Control"] = "private, no-store"
    actor = _actor(db, user)
    if scope == "team":
        _require_manager(actor)
        query = db.table("team_tasks").select(_TASK_COLUMNS).eq("company_id", actor["company_id"])
        if status:
            query = query.eq("status", status)
        rows = _rows(query.order("due_at").limit(500), "Tasks")
    else:
        rows = _my_tasks(db, actor, status)
    return {"scope": scope, "tasks": rows, "summary": task_rules.summarize(rows, now=_now())}


@router.post("/tasks", status_code=201)
async def create_task(
    body: CreateTask,
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    assignee = str(body.assigned_to) if body.assigned_to else actor["id"]
    if assignee != actor["id"]:
        _require_manager(actor)
    _company_member(db, actor["company_id"], assignee)
    parent = _load_task(db, actor, body.follow_up_of) if body.follow_up_of else None
    remind_at = body.remind_at or task_rules.default_remind_at(body.due_at)
    row = _write(db.table("team_tasks").insert({
        "company_id": actor["company_id"], "title": body.title, "details": body.details,
        "assigned_to": assignee, "created_by": actor["id"], "source": "person",
        "priority": body.priority, "due_at": _iso(body.due_at), "remind_at": _iso(remind_at),
        "follow_up_of": str(parent["id"]) if parent else None,
    }), "Task")[0]
    _event(db, actor["id"], actor["company_id"], row["id"],
           "follow_up" if parent else "created",
           f"Follow-up of {parent['id']}" if parent else "")
    return row


@router.post("/tasks/from-alert", status_code=201)
async def create_task_from_alert(
    body: AlertTask,
    user: dict = Depends(require_permission("manage_team_tasks")),
    db=Depends(get_db),
):
    """Turn a Lola alert into a task. Idempotent per live alert reference.
    A person (owner/manager) confirms; Lola never assigns work on her own."""
    actor = _actor(db, user)
    _require_manager(actor)
    _company_member(db, actor["company_id"], str(body.assigned_to))
    existing = _rows(db.table("team_tasks").select(_TASK_COLUMNS)
                     .eq("company_id", actor["company_id"]).eq("source", "lola_alert")
                     .eq("source_ref", body.alert_ref).in_("status", ["open", "in_progress"])
                     .limit(1), "Tasks")
    if existing:
        return {**existing[0], "already_exists": True}
    row = _write(db.table("team_tasks").insert({
        "company_id": actor["company_id"], "title": body.title.strip(), "details": body.details,
        "assigned_to": str(body.assigned_to), "created_by": actor["id"], "source": "lola_alert",
        "source_ref": body.alert_ref, "priority": body.priority, "due_at": _iso(body.due_at),
        "remind_at": _iso(task_rules.default_remind_at(body.due_at)),
    }), "Task")[0]
    _event(db, actor["id"], actor["company_id"], row["id"], "created", f"From Lola alert {body.alert_ref}")
    return {**row, "already_exists": False}


@router.patch("/tasks/{task_id}")
async def update_task(
    task_id: UUID, body: UpdateTask,
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    task = _load_task(db, actor, task_id)
    if not task_rules.can_update_status(task, user_id=actor["id"], is_manager=actor["is_manager"]):
        raise HTTPException(status_code=403, detail="Only the assignee or a manager can change this task")
    changes: dict = {}
    events: list[tuple[str, str]] = []
    if body.status is not None:
        try:
            task_rules.check_transition(task["status"], body.status, is_manager=actor["is_manager"])
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except task_rules.TaskRuleError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        changes["status"] = body.status
        changes["completed_at"] = _now().isoformat() if body.status == "done" else None
        events.append(("status_changed", f"{task['status']} → {body.status}"))
    if body.assigned_to is not None and str(body.assigned_to) != task["assigned_to"]:
        _require_manager(actor)
        _company_member(db, actor["company_id"], str(body.assigned_to))
        changes["assigned_to"] = str(body.assigned_to)
        events.append(("reassigned", ""))
    if body.due_at is not None or body.remind_at is not None or body.priority is not None:
        if not actor["is_manager"] and task.get("created_by") != actor["id"]:
            raise HTTPException(status_code=403, detail="Only the task creator or a manager can reschedule")
        if body.due_at is not None:
            changes["due_at"] = _iso(body.due_at)
            changes["remind_at"] = _iso(body.remind_at or task_rules.default_remind_at(body.due_at))
        elif body.remind_at is not None:
            changes["remind_at"] = _iso(body.remind_at)
        if body.priority is not None:
            changes["priority"] = body.priority
        changes["last_reminded_at"] = None
    if not changes and not body.note:
        raise HTTPException(status_code=422, detail="Nothing to change")
    row = task
    if changes:
        changes["updated_at"] = _now().isoformat()
        row = _write(db.table("team_tasks").update(changes)
                     .eq("id", str(task_id)).eq("company_id", actor["company_id"])
                     .eq("status", task["status"]), "Task")[0]
    for kind, note in events:
        _event(db, actor["id"], actor["company_id"], str(task_id), kind, note)
    if body.note:
        _event(db, actor["id"], actor["company_id"], str(task_id), "note", body.note)
    return row


@router.get("/tasks/{task_id}/events")
async def task_events(
    task_id: UUID,
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    _load_task(db, actor, task_id)
    rows = _rows(db.table("team_task_events").select("id,event_type,actor_id,note,created_at")
                 .eq("company_id", actor["company_id"]).eq("task_id", str(task_id))
                 .order("created_at").limit(200), "Task history")
    return {"events": rows}


@router.get("/people")
async def assignable_people(
    user: dict = Depends(require_permission("manage_team_tasks")),
    db=Depends(get_db),
):
    """Active members of the caller's company who can use tasks."""
    actor = _actor(db, user)
    _require_manager(actor)
    rows = _rows(db.table("users").select("id,full_name,role,is_active")
                 .eq("company_id", actor["company_id"]).eq("is_active", True).limit(200), "People")
    return {"people": [{"id": r["id"], "full_name": r.get("full_name") or "", "role": r["role"]}
                       for r in rows if _can_use_workspace(r.get("role"))]}


@router.get("/schedule")
async def schedule_suggestions(
    days: int = Query(default=5, ge=1, le=10),
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    """Suggested work blocks for my open tasks. Not booked on any calendar."""
    actor = _actor(db, user)
    mine = [t for t in _my_tasks(db, actor) if t.get("assigned_to") == actor["id"]]
    return {"suggestions": office.suggest_schedule(mine, today=_now().date(), days=days),
            "note": "Suggestions only; nothing was added to a calendar."}


# ── knowledge base ───────────────────────────────────────────────────────
class KnowledgeDoc(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=50000)
    category: Literal["process", "company_rule", "policy", "how_to"] = "process"
    visible_roles: list[_VISIBLE_ROLE] = Field(default_factory=list, max_length=6)


class KnowledgeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=50000)
    category: Literal["process", "company_rule", "policy", "how_to"] | None = None
    visible_roles: list[_VISIBLE_ROLE] | None = Field(default=None, max_length=6)
    archived: bool | None = None


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=2, max_length=500)


def _visible_docs(db, actor: dict, category: str | None = None) -> list[dict]:
    query = (db.table("knowledge_docs").select(_DOC_COLUMNS)
             .eq("company_id", actor["company_id"]).is_("archived_at", "null"))
    if category:
        query = query.eq("category", category)
    rows = _rows(query.order("title").limit(500), "Knowledge base")
    return [d for d in rows if knowledge.visible_to(d, actor["role"])]


@router.get("/knowledge")
async def list_knowledge(
    category: Literal["process", "company_rule", "policy", "how_to"] | None = None,
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    return {"documents": _visible_docs(db, actor, category),
            "can_edit": actor["can_manage_knowledge"]}


@router.post("/knowledge", status_code=201)
async def create_knowledge(
    body: KnowledgeDoc,
    user: dict = Depends(require_permission("manage_knowledge")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    row = _write(db.table("knowledge_docs").insert({
        "company_id": actor["company_id"], "title": body.title.strip(), "body": body.body,
        "category": body.category, "visible_roles": sorted(set(body.visible_roles)),
        "created_by": actor["id"], "updated_by": actor["id"],
    }), "Document")[0]
    _audit(db, actor, "knowledge_doc_created", {"doc_id": row["id"], "category": body.category})
    return row


@router.patch("/knowledge/{doc_id}")
async def update_knowledge(
    doc_id: UUID, body: KnowledgeUpdate,
    user: dict = Depends(require_permission("manage_knowledge")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    changes = {k: v for k, v in body.model_dump(exclude={"archived"}).items() if v is not None}
    if "visible_roles" in changes:
        changes["visible_roles"] = sorted(set(changes["visible_roles"]))
    if body.archived is not None:
        changes["archived_at"] = _now().isoformat() if body.archived else None
    if not changes:
        raise HTTPException(status_code=422, detail="Nothing to change")
    changes.update(updated_by=actor["id"], updated_at=_now().isoformat())
    row = _write(db.table("knowledge_docs").update(changes)
                 .eq("id", str(doc_id)).eq("company_id", actor["company_id"]), "Document")[0]
    _audit(db, actor, "knowledge_doc_updated", {"doc_id": str(doc_id), "fields": sorted(changes)})
    return row


@router.post("/knowledge/ask")
async def ask_knowledge(
    body: Question,
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    return knowledge.answer(_visible_docs(db, actor), body.question, role=actor["role"])


# ── onboarding ───────────────────────────────────────────────────────────
class TemplateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: _TEMPLATE_ROLES
    title: str = Field(min_length=1, max_length=200)
    items: list[dict] = Field(min_length=1, max_length=100)


class AssignBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    start_date: date
    template_id: UUID | None = None


@router.get("/onboarding/defaults/{role}")
async def onboarding_defaults(
    role: _TEMPLATE_ROLES,
    user: dict = Depends(require_permission("manage_team_tasks")),
    db=Depends(get_db),
):
    _require_manager(_actor(db, user))
    return {"role": role, "items": checklists.default_items(role)}


@router.get("/onboarding/templates")
async def onboarding_templates(
    user: dict = Depends(require_permission("manage_team_tasks")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    _require_manager(actor)
    rows = _rows(db.table("onboarding_templates").select("id,role,title,items,is_active,created_at")
                 .eq("company_id", actor["company_id"]).eq("is_active", True).limit(50), "Templates")
    return {"templates": rows}


@router.post("/onboarding/templates", status_code=201)
async def save_onboarding_template(
    body: TemplateBody,
    user: dict = Depends(require_permission("manage_team_tasks")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    _require_manager(actor)
    try:
        items = checklists.validate_items(body.items)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    # One active template per role: retire the previous one (kept for history).
    _rows(db.table("onboarding_templates").update({"is_active": False, "updated_at": _now().isoformat()})
          .eq("company_id", actor["company_id"]).eq("role", body.role).eq("is_active", True),
          "Templates")
    row = _write(db.table("onboarding_templates").insert({
        "company_id": actor["company_id"], "role": body.role, "title": body.title.strip(),
        "items": items, "created_by": actor["id"],
    }), "Template")[0]
    _audit(db, actor, "onboarding_template_saved", {"template_id": row["id"], "role": body.role})
    return row


@router.post("/onboarding/assignments", status_code=201)
async def assign_onboarding(
    body: AssignBody,
    user: dict = Depends(require_permission("manage_team_tasks")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    _require_manager(actor)
    hire = _company_member(db, actor["company_id"], str(body.user_id))
    query = (db.table("onboarding_templates").select("id,role,items")
             .eq("company_id", actor["company_id"]).eq("is_active", True))
    query = (query.eq("id", str(body.template_id)) if body.template_id
             else query.eq("role", hire["role"]))
    templates = _rows(query.limit(2), "Templates")
    if len(templates) != 1:
        raise HTTPException(status_code=404, detail="No active checklist template for this person's role")
    row = _write(db.table("onboarding_assignments").insert({
        "company_id": actor["company_id"], "user_id": str(body.user_id),
        "template_id": templates[0]["id"], "items": templates[0]["items"],
        "start_date": body.start_date.isoformat(), "assigned_by": actor["id"],
    }), "Checklist assignment")[0]
    _audit(db, actor, "onboarding_assigned", {"assignment_id": row["id"], "user_id": str(body.user_id)})
    return row


def _progress(db, actor: dict, assignments: list[dict]) -> list[dict]:
    if not assignments:
        return []
    completions = _rows(db.table("onboarding_item_completions")
                        .select("company_id,assignment_id,item_key,completed_at")
                        .eq("company_id", actor["company_id"])
                        .in_("assignment_id", [str(a["id"]) for a in assignments]).limit(5000),
                        "Checklist progress")
    today = _now().date()
    return [checklists.progress(actor["company_id"], a, completions, as_of=today) for a in assignments]


_ASSIGNMENT_COLUMNS = "id,company_id,user_id,template_id,items,start_date,created_at"


@router.get("/onboarding/me")
async def my_onboarding(
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    assignments = _rows(db.table("onboarding_assignments").select(_ASSIGNMENT_COLUMNS)
                        .eq("company_id", actor["company_id"]).eq("user_id", actor["id"])
                        .limit(20), "Checklists")
    return {"checklists": _progress(db, actor, assignments),
            "company_rules": _visible_docs(db, actor, "company_rule")}


@router.get("/onboarding/team")
async def team_onboarding(
    user: dict = Depends(require_permission("manage_team_tasks")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    _require_manager(actor)
    assignments = _rows(db.table("onboarding_assignments").select(_ASSIGNMENT_COLUMNS)
                        .eq("company_id", actor["company_id"]).limit(200), "Checklists")
    return {"checklists": _progress(db, actor, assignments)}


@router.post("/onboarding/assignments/{assignment_id}/items/{item_key}/complete", status_code=201)
async def complete_onboarding_item(
    assignment_id: UUID, item_key: str,
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    rows = _rows(db.table("onboarding_assignments").select(_ASSIGNMENT_COLUMNS)
                 .eq("id", str(assignment_id)).eq("company_id", actor["company_id"]).limit(2),
                 "Checklist")
    if len(rows) != 1 or (rows[0]["user_id"] != actor["id"] and not actor["is_manager"]):
        raise HTTPException(status_code=404, detail="Checklist not found")
    if item_key not in {item["key"] for item in rows[0]["items"]}:
        raise HTTPException(status_code=404, detail="Checklist item not found")
    _write(db.table("onboarding_item_completions").insert({
        "company_id": actor["company_id"], "assignment_id": str(assignment_id),
        "item_key": item_key, "completed_by": actor["id"], "completed_at": _now().isoformat(),
    }), "Checklist item")
    return _progress(db, actor, rows)[0]


# ── office templates ─────────────────────────────────────────────────────
class OfficeTemplateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["letter", "form", "checklist", "email"] = "form"
    body: str = Field(min_length=1, max_length=20000)
    visible_roles: list[_VISIBLE_ROLE] = Field(default_factory=list, max_length=6)


class RenderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, str] = Field(default_factory=dict, max_length=50)


def _visible_office_templates(db, actor: dict) -> list[dict]:
    rows = _rows(db.table("office_templates")
                 .select("id,name,kind,body,visible_roles,archived_at,created_at")
                 .eq("company_id", actor["company_id"]).is_("archived_at", "null")
                 .order("name").limit(200), "Templates")
    return [{**t, "placeholders": office.placeholders(t["body"])}
            for t in rows if knowledge.visible_to(t, actor["role"])]


@router.get("/office/templates")
async def list_office_templates(
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    return {"templates": _visible_office_templates(db, actor),
            "can_edit": actor["can_manage_knowledge"]}


@router.post("/office/templates", status_code=201)
async def create_office_template(
    body: OfficeTemplateBody,
    user: dict = Depends(require_permission("manage_knowledge")),
    db=Depends(get_db),
):
    actor = _actor(db, user)
    row = _write(db.table("office_templates").insert({
        "company_id": actor["company_id"], "name": body.name.strip(), "kind": body.kind,
        "body": body.body, "visible_roles": sorted(set(body.visible_roles)),
        "created_by": actor["id"],
    }), "Template")[0]
    _audit(db, actor, "office_template_created", {"template_id": row["id"]})
    return row


@router.post("/office/templates/{template_id}/render")
async def render_office_template(
    template_id: UUID, body: RenderBody,
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    """Fill a template for the user to copy. Nothing is sent or stored."""
    actor = _actor(db, user)
    match = [t for t in _visible_office_templates(db, actor) if str(t["id"]) == str(template_id)]
    if not match:
        raise HTTPException(status_code=404, detail="Template not found")
    try:
        return office.render(match[0]["body"], body.values)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


# ── role home + Lola team answers ────────────────────────────────────────
def _section(fn, *args) -> dict:
    try:
        return fn(*args)
    except HTTPException as exc:
        if exc.status_code == 403:
            raise
        return {"status": "unavailable", "note": "This data could not be loaded right now."}
    except Exception:
        log.warning("Role home section unavailable")
        return {"status": "unavailable", "note": "This data could not be loaded right now."}


def _my_accounts(db, actor: dict) -> dict:
    rows = _rows(db.table("accounts")
                 .select("id,name,territory,health_status,last_order_date")
                 .eq("company_id", actor["company_id"]).eq("assigned_rep_id", actor["id"])
                 .order("name").limit(200), "Accounts")
    return {"status": "observed", "accounts": rows, "count": len(rows),
            "note": "Only accounts assigned to you. Balances are not shown for this role."}


def _inbound(db, actor: dict) -> dict:
    orders = _rows(db.table("purchasing_orders")
                   .select("id,po_number,supplier_ref,status,approved_at")
                   .eq("company_id", actor["company_id"])
                   .in_("status", ["approved", "partially_received"])
                   .order("approved_at").limit(100), "Inbound orders")
    staged = _rows(db.table("staged_warehouse_receipts")
                   .select("id,po_id,receipt_key,status,created_at")
                   .eq("company_id", actor["company_id"]).eq("status", "pending")
                   .order("created_at").limit(100), "Pending receipts")
    return {"status": "observed", "inbound_orders": orders, "pending_receipts": staged,
            "note": "Approved purchase orders awaiting receipt and receipts waiting for approval."}


def _compliance_calendar(db, actor: dict) -> dict:
    rows = _rows(db.table("report_snapshots").select("payload,generated_at")
                 .eq("company_id", actor["company_id"]).eq("report_type", "compliance_alerts")
                 .limit(1), "Compliance calendar")
    if not rows or not isinstance(rows[0].get("payload"), dict):
        return {"status": "not_assessed", "items": [],
                "note": "No compliance calendar has been generated yet."}
    keep = ("item_name", "alert_type", "priority", "state_code", "expiry_date", "days_until")
    alerts = [a for a in rows[0]["payload"].get("alerts", []) if isinstance(a, dict)]
    items = sorted(({k: a.get(k) for k in keep} for a in alerts),
                   key=lambda a: (a["days_until"] is None, a["days_until"] or 0))
    return {"status": "observed", "as_of": rows[0].get("generated_at"), "items": items[:100],
            "note": "From stored licence, permit and registration dates. Regulatory filing "
                    "deadlines still need human verification."}


def _ar_ap(db, actor: dict) -> dict:
    from app.config import get_settings
    from app.utils.deployment import deployed_environment
    if not deployed_environment(get_settings()):
        return {"status": "not_assessed", "note": "The finance workspace is not enabled here yet."}
    from app.api.finance_workspace import build_finance_workspace
    from app.scheduler.dashboard_snapshot import read_snapshot
    snapshot = read_snapshot(db, actor["company_id"], "dashboard_summary")
    if not snapshot:
        return {"status": "not_assessed", "note": "No finance snapshot yet."}
    try:
        workspace = build_finance_workspace(role="accounting", snapshot=snapshot)
    except ValueError:
        # Older than a day (for example at a weekend) or unusable: say so.
        return {"status": "not_assessed", "note": "The latest finance snapshot is out of date."}
    return {"status": "observed", "as_of": workspace["snapshot_generated_at"],
            "sections": {k: workspace["sections"][k] for k in ("ar", "ap") if k in workspace["sections"]},
            "note": "Document counts only; balances are not reconciled."}


_SCOPED_SECTIONS = {
    "assigned_accounts": ("my_accounts", _my_accounts),
    "inbound_receipts": ("inbound", _inbound),
    "compliance_calendar": ("compliance_calendar", _compliance_calendar),
    "ar_ap_counts": ("ar_ap", _ar_ap),
}


@router.get("/home")
async def role_home_view(
    response: Response,
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    response.headers["Cache-Control"] = "private, no-store"
    actor = _actor(db, user)
    config = role_home.home_config(actor["role"])
    if config is None:
        raise HTTPException(status_code=403, detail="No team home for this role")
    mine = _my_tasks(db, actor)
    data: dict = {"my_tasks": {"summary": task_rules.summarize(mine, now=_now()),
                               "next": [t for t in mine if t["status"] in task_rules.LIVE_STATUSES][:5]}}
    scoped = _SCOPED_SECTIONS.get(config["data_scope"])
    if scoped:
        name, loader = scoped
        data[name] = _section(loader, db, actor)
    if "team_tasks" in config["sections"]:
        team = _rows(db.table("team_tasks").select(_TASK_COLUMNS)
                     .eq("company_id", actor["company_id"]).in_("status", ["open", "in_progress"])
                     .limit(500), "Tasks")
        data["team_tasks"] = {"summary": task_rules.summarize(team, now=_now())}
    return {"config": config, "data": data}


@router.post("/lola/ask")
async def lola_team_answer(
    body: Question,
    user: dict = Depends(require_permission("use_team_workspace")),
    db=Depends(get_db),
):
    """Lola's answer for team questions: only the company's own documents the
    caller may see, with citations. No guessing when nothing matches."""
    actor = _actor(db, user)
    result = knowledge.answer(_visible_docs(db, actor), body.question, role=actor["role"])
    return {**result, "scope": role_home.lola_scope_note(actor["role"])}
