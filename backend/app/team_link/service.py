"""Team Link service: requests, shares, suggestions, settings and sweeps.

Every function takes the *verified* actor row (re-read from `users`, scoped
to the JWT company) and filters every query by that company. Both sides of
every exchange are logged to the append-only `team_link_events` table and to
`audit_events`. The owner view and audit metadata carry topic, status, time,
and a SHA-256 + length of what was shared, never the question or answer text.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from app.team_link.policy import (
    AutoRule, CompanyPolicy, Preferences, decide_auto_answer, parse_ts, validate_topic_list,
)
from app.team_link.prepare import MAX_DRAFT_CHARS, prepare_answer
from app.team_link.topics import (
    ROLE_LABELS, ROLE_PRIORITY, TOPICS, detect_topic, get_topic, role_can_see,
)
from app.team_link.triggers import TriggerHit
from app.utils.audit import write_audit_event

NOT_AVAILABLE = "Sorry, that information isn't available right now."
OPEN_STATUSES = ("pending", "waiting_busy")
_USER_COLUMNS = "id,company_id,role,full_name,name,is_active"


class TeamLinkError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _rows(result) -> list[dict]:
    data = getattr(result, "data", None)
    return data if isinstance(data, list) else []


def display_name(row: Optional[dict]) -> str:
    row = row or {}
    return str(row.get("full_name") or row.get("name") or "A teammate").strip()[:80]


def role_label(role: Optional[str]) -> str:
    return ROLE_LABELS.get(str(role), "team")


# ─── Identity ────────────────────────────────────────────────────────────────

def verify_actor(db, user: dict) -> dict:
    """Re-read the caller from the database; JWT roles can be stale."""
    user_id, company_id = user.get("sub"), user.get("company_id")
    if not user_id or not company_id:
        raise TeamLinkError(401, "Not signed in")
    rows = _rows(
        db.table("users").select(_USER_COLUMNS)
        .eq("id", str(user_id)).eq("company_id", str(company_id)).limit(2).execute()
    )
    if len(rows) != 1 or rows[0].get("is_active") is not True:
        raise TeamLinkError(403, "Your account is not active")
    return rows[0]


def _teammate(db, company_id: str, user_id: str) -> Optional[dict]:
    rows = _rows(
        db.table("users").select(_USER_COLUMNS)
        .eq("id", str(user_id)).eq("company_id", company_id).limit(2).execute()
    )
    if len(rows) != 1 or rows[0].get("is_active") is not True:
        return None
    return rows[0]


def _team(db, company_id: str) -> list[dict]:
    rows = _rows(db.table("users").select(_USER_COLUMNS).eq("company_id", company_id).execute())
    return [r for r in rows if r.get("is_active") is True and r.get("company_id") == company_id]


# ─── Settings loaders ────────────────────────────────────────────────────────

def load_company_policy(db, company_id: str) -> CompanyPolicy:
    rows = _rows(db.table("team_link_company_policy").select("*").eq("company_id", company_id).limit(1).execute())
    return CompanyPolicy.from_row(rows[0] if rows else None)


def load_preferences(db, company_id: str, user_id: str) -> Preferences:
    rows = _rows(
        db.table("team_link_preferences").select("*")
        .eq("company_id", company_id).eq("user_id", user_id).limit(1).execute()
    )
    return Preferences.from_row(rows[0] if rows else None)


def _load_rules(db, company_id: str, owner_id: str) -> list[dict]:
    return _rows(
        db.table("team_link_auto_rules").select("*")
        .eq("company_id", company_id).eq("owner_user_id", owner_id).execute()
    )


# ─── Logging ─────────────────────────────────────────────────────────────────

def _answer_fingerprint(answer: Optional[str]) -> dict:
    if answer is None:
        return {}
    return {
        "shared_answer_sha256": hashlib.sha256(answer.encode("utf-8")).hexdigest(),
        "shared_answer_chars": len(answer),
    }


def _log(db, *, company_id: str, event: str, actor_id: Optional[str], request: Optional[dict] = None,
         topic: Optional[str] = None, answer: Optional[str] = None, metadata: Optional[dict] = None) -> None:
    row: dict[str, Any] = {
        "company_id": company_id,
        "event": event,
        "actor_user_id": actor_id,
        "topic": topic or (request or {}).get("topic"),
        "metadata": metadata or {},
    }
    if request:
        row["request_id"] = request["id"]
        row["requester_user_id"] = request["requester_user_id"]
        row["responder_user_id"] = request["responder_user_id"]
    row.update(_answer_fingerprint(answer))
    db.table("team_link_events").insert(row).execute()
    write_audit_event(
        db, company_id=company_id, event_type=f"team_link_{event}", actor_id=actor_id,
        action_class="read" if event in {"created", "prepared", "reminded", "held_busy"} else "draft",
        capability="team_link", path_used="api",
        approved_by=actor_id if event in {"accepted", "edited", "auto_answered", "suggestion_shared"} else None,
        metadata={k: v for k, v in row.items() if k not in {"metadata", "company_id"}} | (metadata or {}),
    )


# ─── Routing: who has it? ────────────────────────────────────────────────────

def _verified_record_owner(db, company_id: str, record_ref: dict) -> Optional[str]:
    if (record_ref or {}).get("type") != "account" or not record_ref.get("id"):
        return None
    try:
        rows = _rows(
            db.table("accounts").select("id,assigned_rep_id")
            .eq("company_id", company_id).eq("id", str(record_ref["id"])).limit(1).execute()
        )
    except Exception:
        return None
    return str(rows[0]["assigned_rep_id"]) if rows and rows[0].get("assigned_rep_id") else None


def find_holders(db, actor: dict, topic: str, record_ref: Optional[dict] = None,
                 policy: Optional[CompanyPolicy] = None) -> list[dict]:
    """Teammates whose role may see the topic, who have not made it private."""
    company_id = actor["company_id"]
    policy = policy or load_company_policy(db, company_id)
    if policy.topic_blocked(topic):
        return []
    t = get_topic(topic)
    owner_id = _verified_record_owner(db, company_id, record_ref or {})
    order = ROLE_PRIORITY.get(topic, ())
    out = []
    for person in _team(db, company_id):
        if person["id"] == actor["id"] or person.get("role") not in t.holder_roles:
            continue
        if load_preferences(db, company_id, person["id"]).is_private(topic):
            continue
        out.append(person)

    def rank(p: dict):
        role_rank = order.index(p["role"]) if p["role"] in order else len(order)
        return (0 if p["id"] == owner_id else 1, role_rank, display_name(p).lower())
    return sorted(out, key=rank)


def suggest(db, actor: dict, question: str, record_ref: Optional[dict] = None,
            topic: Optional[str] = None) -> dict:
    topic = topic or detect_topic(question)
    t = get_topic(topic)
    policy = load_company_policy(db, actor["company_id"])
    can_self = role_can_see(actor["role"], topic) and topic != "general"
    candidates = [] if can_self else find_holders(db, actor, topic, record_ref, policy)[:3]
    return {
        "topic": topic,
        "topic_label": t.label,
        "can_answer_yourself": can_self,
        "blocked": policy.topic_blocked(topic),
        "candidates": [
            {
                "user_id": c["id"],
                "display_name": display_name(c),
                "role_label": role_label(c.get("role")),
                "prompt": f"Ask {display_name(c)} ({role_label(c.get('role'))})?",
            }
            for c in candidates
        ],
    }


# ─── Request flow ────────────────────────────────────────────────────────────

def _get_request(db, company_id: str, request_id: str) -> dict:
    rows = _rows(
        db.table("team_link_requests").select("*")
        .eq("company_id", company_id).eq("id", str(request_id)).limit(1).execute()
    )
    if not rows:
        raise TeamLinkError(404, "Request not found")
    return rows[0]


def _transition(db, request: dict, changes: dict) -> dict:
    """Compare-and-set on status so two taps can never both win."""
    changes = dict(changes, updated_at=_iso(utcnow()))
    rows = _rows(
        db.table("team_link_requests").update(changes)
        .eq("company_id", request["company_id"]).eq("id", request["id"])
        .eq("status", request["status"]).execute()
    )
    if not rows:
        raise TeamLinkError(409, "This request was already handled")
    return rows[0]


def _deliver(db, request: dict, *, answer: str, decision: str, actor_id: str, now: datetime) -> dict:
    updated = _transition(db, request, {
        "status": "delivered", "final_answer": answer, "decision": decision,
        "decided_by": actor_id, "decided_at": _iso(now), "delivered_at": _iso(now),
    })
    _log(db, company_id=request["company_id"], event=decision if decision != "auto_answered" else "auto_answered",
         actor_id=actor_id, request=request, answer=answer)
    _log(db, company_id=request["company_id"], event="delivered", actor_id=actor_id, request=request, answer=answer)
    return updated


async def create_request(db, actor: dict, *, responder_id: str, question: str, topic: Optional[str] = None,
                         record_ref: Optional[dict] = None, urgency: str = "normal",
                         trigger_kind: Optional[str] = None, adapter: Any = None,
                         now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    company_id = actor["company_id"]
    question = (question or "").strip()
    if not question or len(question) > 2000:
        raise TeamLinkError(422, "Please write a short question")
    topic = topic or detect_topic(question)
    if topic not in TOPICS:
        raise TeamLinkError(422, "Unknown topic")
    policy = load_company_policy(db, company_id)
    if policy.topic_blocked(topic):
        raise TeamLinkError(403, "This topic can't be requested through Team Link")
    holders = {h["id"]: h for h in find_holders(db, actor, topic, record_ref, policy)}
    responder = holders.get(str(responder_id))
    if responder is None:
        # Same answer whether the person does not exist, cannot see this
        # data, or made the topic private: never reveal which.
        raise TeamLinkError(404, "That teammate can't take this request")
    prefs = load_preferences(db, company_id, responder["id"])
    busy = prefs.is_busy(now)
    row = {
        "company_id": company_id, "kind": "ask", "audience": "internal",
        "requester_user_id": actor["id"], "responder_user_id": responder["id"],
        "topic": topic, "question": question, "record_ref": record_ref or {},
        "urgency": urgency if urgency in {"normal", "urgent"} else "normal",
        "trigger_kind": trigger_kind,
        "status": "waiting_busy" if busy else "pending",
        "expires_at": _iso(now + timedelta(hours=policy.expiry_hours)),
    }
    created = _rows(db.table("team_link_requests").insert(row).execute())
    if not created:
        raise TeamLinkError(503, "Team Link is unavailable")
    request = created[0]
    _log(db, company_id=company_id, event="created", actor_id=actor["id"], request=request,
         metadata={"urgency": row["urgency"], "trigger_kind": trigger_kind})
    if busy:
        _log(db, company_id=company_id, event="held_busy", actor_id=None, request=request)

    rules = [AutoRule(r.get("requester_user_id"), r.get("topic"), bool(r.get("enabled")))
             for r in _load_rules(db, company_id, responder["id"])]
    decision = decide_auto_answer(topic=topic, requester_user_id=actor["id"],
                                  company=policy, prefs=prefs, rules=rules)
    if decision.auto and adapter is not None:
        prepared = await prepare_answer(responder=responder, topic=topic, question=question,
                                        adapter=adapter, db=db)
        if prepared.draft:
            request = _transition(db, request, {
                "draft_answer": prepared.draft, "draft_sources": prepared.sources,
                "draft_prepared_at": _iso(now),
            })
            request = _deliver(db, request, answer=prepared.draft, decision="auto_answered",
                               actor_id=responder["id"], now=now)
            request["_auto_rule"] = decision.reason
    return request


async def prepare(db, actor: dict, request_id: str, *, adapter: Any) -> dict:
    request = _get_request(db, actor["company_id"], request_id)
    if request["responder_user_id"] != actor["id"]:
        raise TeamLinkError(404, "Request not found")
    if request["status"] not in OPEN_STATUSES:
        raise TeamLinkError(409, "This request was already handled")
    prepared = await prepare_answer(responder=actor, topic=request["topic"],
                                    question=request["question"], adapter=adapter, db=db)
    updated = _transition(db, request, {
        "draft_answer": prepared.draft, "draft_sources": prepared.sources,
        "draft_prepared_at": _iso(utcnow()),
    })
    _log(db, company_id=actor["company_id"], event="prepared", actor_id=actor["id"], request=request,
         metadata={"has_draft": bool(prepared.draft)})
    return updated


def decide(db, actor: dict, request_id: str, *, action: str, answer: Optional[str] = None,
           now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    request = _get_request(db, actor["company_id"], request_id)
    if request["responder_user_id"] != actor["id"]:
        raise TeamLinkError(404, "Request not found")
    if request["status"] not in OPEN_STATUSES:
        raise TeamLinkError(409, "This request was already handled")
    if parse_ts(request["expires_at"]) <= now:
        _expire(db, request, now)
        raise TeamLinkError(409, "This request has expired")
    if action == "decline":
        updated = _transition(db, request, {
            "status": "declined", "decision": "declined", "decided_by": actor["id"],
            "decided_at": _iso(now), "final_answer": None,
        })
        _log(db, company_id=actor["company_id"], event="declined", actor_id=actor["id"], request=request)
        return updated
    if action == "accept":
        text = (request.get("draft_answer") or "").strip()
        if not text:
            raise TeamLinkError(409, "There is no prepared answer to accept. Edit to write one.")
        return _deliver(db, request, answer=text, decision="accepted", actor_id=actor["id"], now=now)
    if action == "edit":
        text = (answer or "").strip()
        if not text or len(text) > MAX_DRAFT_CHARS:
            raise TeamLinkError(422, "Please write the answer to send")
        return _deliver(db, request, answer=text, decision="edited", actor_id=actor["id"], now=now)
    raise TeamLinkError(422, "Unknown action")


def cancel(db, actor: dict, request_id: str) -> dict:
    request = _get_request(db, actor["company_id"], request_id)
    if request["requester_user_id"] != actor["id"]:
        raise TeamLinkError(404, "Request not found")
    if request["status"] not in OPEN_STATUSES:
        raise TeamLinkError(409, "This request was already handled")
    updated = _transition(db, request, {"status": "cancelled"})
    _log(db, company_id=actor["company_id"], event="cancelled", actor_id=actor["id"], request=request)
    return updated


# ─── Share flow & suggestions ────────────────────────────────────────────────

def create_share(db, actor: dict, *, recipient_id: str, topic: str, answer: str,
                 suggestion_id: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """The data owner taps Share on the exact (optionally edited) preview."""
    now = now or utcnow()
    company_id = actor["company_id"]
    if topic not in TOPICS:
        raise TeamLinkError(422, "Unknown topic")
    text = (answer or "").strip()
    if not text or len(text) > MAX_DRAFT_CHARS:
        raise TeamLinkError(422, "Please write what to share")
    policy = load_company_policy(db, company_id)
    if policy.topic_blocked(topic) or not role_can_see(actor["role"], topic):
        raise TeamLinkError(403, "You can't share this topic through Team Link")
    recipient = _teammate(db, company_id, recipient_id)
    if recipient is None or recipient["id"] == actor["id"]:
        raise TeamLinkError(404, "Teammate not found")
    suggestion = None
    if suggestion_id:
        suggestion = _get_suggestion(db, actor, suggestion_id)
        if suggestion["recipient_user_id"] != recipient["id"] or suggestion["topic"] != topic:
            raise TeamLinkError(422, "This suggestion is for a different teammate or topic")
    row = {
        "company_id": company_id, "kind": "share", "audience": "internal",
        "requester_user_id": recipient["id"], "responder_user_id": actor["id"],
        "topic": topic, "question": f"{display_name(actor)} shared {get_topic(topic).label}",
        "trigger_kind": (suggestion or {}).get("trigger_kind"),
        "status": "pending", "expires_at": _iso(now + timedelta(hours=policy.expiry_hours)),
        "draft_answer": text,
    }
    created = _rows(db.table("team_link_requests").insert(row).execute())
    if not created:
        raise TeamLinkError(503, "Team Link is unavailable")
    request = created[0]
    _log(db, company_id=company_id, event="created", actor_id=actor["id"], request=request,
         metadata={"kind": "share"})
    delivered = _deliver(db, request, answer=text, decision="accepted", actor_id=actor["id"], now=now)
    if suggestion:
        _rows(db.table("team_link_suggestions").update({
            "status": "shared", "decided_at": _iso(now), "request_id": request["id"],
        }).eq("company_id", company_id).eq("id", suggestion["id"]).eq("status", "open").execute())
        _log(db, company_id=company_id, event="suggestion_shared", actor_id=actor["id"], request=request)
    return delivered


def _get_suggestion(db, actor: dict, suggestion_id: str) -> dict:
    rows = _rows(
        db.table("team_link_suggestions").select("*")
        .eq("company_id", actor["company_id"]).eq("id", str(suggestion_id))
        .eq("holder_user_id", actor["id"]).limit(1).execute()
    )
    if not rows:
        raise TeamLinkError(404, "Suggestion not found")
    if rows[0].get("status") != "open":
        raise TeamLinkError(409, "This suggestion was already handled")
    return rows[0]


def dismiss_suggestion(db, actor: dict, suggestion_id: str) -> dict:
    suggestion = _get_suggestion(db, actor, suggestion_id)
    rows = _rows(db.table("team_link_suggestions").update({
        "status": "dismissed", "decided_at": _iso(utcnow()),
    }).eq("company_id", actor["company_id"]).eq("id", suggestion["id"]).eq("status", "open").execute())
    _log(db, company_id=actor["company_id"], event="suggestion_dismissed", actor_id=actor["id"],
         topic=suggestion["topic"], metadata={"trigger_kind": suggestion["trigger_kind"]})
    return rows[0] if rows else suggestion


def record_suggestions(db, company_id: str, hits: Iterable[TriggerHit]) -> int:
    """Store trigger hits that pass privacy and role checks. Returns how many were stored."""
    policy = load_company_policy(db, company_id)
    stored = 0
    for hit in hits:
        if hit.topic not in TOPICS or policy.topic_blocked(hit.topic):
            continue
        holder = _teammate(db, company_id, hit.holder_user_id)
        recipient = _teammate(db, company_id, hit.recipient_user_id)
        if holder is None or recipient is None or holder["id"] == recipient["id"]:
            continue
        if not role_can_see(holder["role"], hit.topic):
            continue
        if load_preferences(db, company_id, holder["id"]).is_private(hit.topic):
            continue  # private topics are never offered
        existing = _rows(
            db.table("team_link_suggestions").select("id")
            .eq("company_id", company_id).eq("dedupe_key", hit.dedupe_key).limit(1).execute()
        )
        if existing:
            continue
        db.table("team_link_suggestions").insert({
            "company_id": company_id, "holder_user_id": holder["id"], "recipient_user_id": recipient["id"],
            "trigger_kind": hit.trigger_kind, "topic": hit.topic, "prompt": hit.prompt[:500],
            "dedupe_key": hit.dedupe_key[:200],
        }).execute()
        stored += 1
    return stored


# ─── Views ───────────────────────────────────────────────────────────────────

def _names(db, company_id: str) -> dict[str, dict]:
    return {p["id"]: p for p in _rows(db.table("users").select(_USER_COLUMNS).eq("company_id", company_id).execute())}


def _requester_view(r: dict, names: dict) -> dict:
    status = r["status"]
    answer = None
    if status == "delivered":
        answer = r.get("final_answer")
    elif status in {"declined", "expired"}:
        answer = NOT_AVAILABLE
    responder = names.get(r["responder_user_id"])
    return {
        "id": r["id"], "kind": r["kind"], "topic": r["topic"], "topic_label": get_topic(r["topic"]).label,
        "question": r["question"] if r["kind"] == "ask" else None,
        "with": {"display_name": display_name(responder), "role_label": role_label((responder or {}).get("role"))},
        # Busy mode and the exact refusal reason are the responder's business.
        "status": {"waiting_busy": "pending", "declined": "not_available", "expired": "not_available"}.get(status, status),
        "answer": answer,
        "auto_answered": r.get("decision") == "auto_answered",
        "created_at": r["created_at"], "delivered_at": r.get("delivered_at"),
        "seen": bool(r.get("requester_seen_at")),
    }


def _responder_view(r: dict, names: dict) -> dict:
    requester = names.get(r["requester_user_id"])
    return {
        "id": r["id"], "kind": r["kind"], "topic": r["topic"], "topic_label": get_topic(r["topic"]).label,
        "question": r["question"], "urgency": r["urgency"], "status": r["status"],
        "from": {"display_name": display_name(requester), "role_label": role_label((requester or {}).get("role"))},
        "draft_answer": r.get("draft_answer"), "draft_sources": r.get("draft_sources") or [],
        "draft_prepared_at": r.get("draft_prepared_at"),
        "final_answer": r.get("final_answer"), "decision": r.get("decision"),
        "created_at": r["created_at"], "expires_at": r["expires_at"],
        "reminded": bool(r.get("reminder_sent_at")), "trigger_kind": r.get("trigger_kind"),
    }


def list_incoming(db, actor: dict, limit: int = 50) -> dict:
    company_id = actor["company_id"]
    # Open work is fetched on its own, so a long handled history can never
    # push an outstanding request out of the inbox.
    open_rows = _rows(
        db.table("team_link_requests").select("*")
        .eq("company_id", company_id).eq("responder_user_id", actor["id"])
        .in_("status", list(OPEN_STATUSES))
        .order("created_at", desc=True).limit(500).execute()
    )
    history = _rows(
        db.table("team_link_requests").select("*")
        .eq("company_id", company_id).eq("responder_user_id", actor["id"])
        .in_("status", ["delivered", "declined", "expired", "cancelled"])
        .order("created_at", desc=True).limit(limit).execute()
    )
    rows = open_rows + history
    names = _names(db, company_id)
    escalations = _rows(
        db.table("team_link_requests").select("id,topic,requester_user_id,responder_user_id,created_at,status")
        .eq("company_id", company_id).eq("escalated_to", actor["id"]).in_("status", list(OPEN_STATUSES))
        .limit(limit).execute()
    )
    return {
        "pending": [_responder_view(r, names) for r in rows if r["status"] == "pending"],
        "waiting_busy": [_responder_view(r, names) for r in rows if r["status"] == "waiting_busy"],
        "handled": [_responder_view(r, names) for r in rows if r["status"] not in OPEN_STATUSES],
        # Escalation targets learn who is waiting on whom, never the content.
        "escalations": [
            {"id": e["id"], "topic_label": get_topic(e["topic"]).label, "created_at": e["created_at"],
             "requester": display_name(names.get(e["requester_user_id"])),
             "responder": display_name(names.get(e["responder_user_id"]))}
            for e in escalations
        ],
    }


def list_outgoing(db, actor: dict, limit: int = 50) -> list[dict]:
    rows = _rows(
        db.table("team_link_requests").select("*")
        .eq("company_id", actor["company_id"]).eq("requester_user_id", actor["id"])
        .order("created_at", desc=True).limit(limit).execute()
    )
    names = _names(db, actor["company_id"])
    return [_requester_view(r, names) for r in rows]


def unseen_feed(db, actor: dict, limit: int = 20) -> list[dict]:
    """Delivered answers and polite refusals the requester has not opened yet."""
    rows = _rows(
        db.table("team_link_requests").select("*")
        .eq("company_id", actor["company_id"]).eq("requester_user_id", actor["id"])
        .in_("status", ["delivered", "declined", "expired"]).is_("requester_seen_at", "null")
        .order("updated_at", desc=True).limit(limit).execute()
    )
    names = _names(db, actor["company_id"])
    return [_requester_view(r, names) for r in rows]


def mark_seen(db, actor: dict, request_id: str) -> None:
    db.table("team_link_requests").update({"requester_seen_at": _iso(utcnow())}) \
        .eq("company_id", actor["company_id"]).eq("id", str(request_id)) \
        .eq("requester_user_id", actor["id"]).execute()


def list_suggestions(db, actor: dict) -> list[dict]:
    rows = _rows(
        db.table("team_link_suggestions").select("*")
        .eq("company_id", actor["company_id"]).eq("holder_user_id", actor["id"]).eq("status", "open")
        .order("created_at", desc=True).limit(50).execute()
    )
    names = _names(db, actor["company_id"])
    return [
        {"id": s["id"], "topic": s["topic"], "topic_label": get_topic(s["topic"]).label,
         "prompt": s["prompt"], "trigger_kind": s["trigger_kind"], "recipient_user_id": s["recipient_user_id"],
         "recipient": display_name(names.get(s["recipient_user_id"])), "created_at": s["created_at"]}
        for s in rows if s["topic"] in TOPICS
    ]


def auto_recap(db, actor: dict, now: Optional[datetime] = None) -> list[dict]:
    now = now or utcnow()
    rows = _rows(
        db.table("team_link_requests").select("*")
        .eq("company_id", actor["company_id"]).eq("responder_user_id", actor["id"])
        .eq("decision", "auto_answered").gte("delivered_at", _iso(now - timedelta(hours=24)))
        .order("delivered_at", desc=True).limit(200).execute()
    )
    names = _names(db, actor["company_id"])
    return [_responder_view(r, names) for r in rows]


def owner_shared_view(db, actor: dict, limit: int = 200) -> list[dict]:
    """What was shared, by whom, when — no questions, answers or private details."""
    if actor.get("role") != "owner":
        raise TeamLinkError(403, "Only the owner can see the company sharing log")
    rows = _rows(
        db.table("team_link_events")
        .select("id,event,topic,actor_user_id,requester_user_id,responder_user_id,shared_answer_chars,created_at")
        .eq("company_id", actor["company_id"]).in_("event", ["accepted", "edited", "auto_answered", "declined", "expired"])
        .order("created_at", desc=True).limit(limit).execute()
    )
    names = _names(db, actor["company_id"])
    out = []
    for e in rows:
        topic = e.get("topic") or "general"
        sensitive = topic in TOPICS and get_topic(topic).hard_private
        out.append({
            "id": e["id"], "event": e["event"],
            "topic_label": "private topic" if sensitive else get_topic(topic).label if topic in TOPICS else "general question",
            "shared_by": display_name(names.get(e.get("responder_user_id"))),
            "shared_with": display_name(names.get(e.get("requester_user_id"))),
            "approved_by": display_name(names.get(e.get("actor_user_id"))) if e["event"] != "expired" else None,
            "answer_chars": e.get("shared_answer_chars"),
            "created_at": e["created_at"],
        })
    return out


# ─── Settings ────────────────────────────────────────────────────────────────

def get_settings_view(db, actor: dict) -> dict:
    company_id = actor["company_id"]
    prefs = load_preferences(db, company_id, actor["id"])
    policy = load_company_policy(db, company_id)
    names = _names(db, company_id)
    return {
        "busy_mode": prefs.busy_mode,
        "busy_until": prefs.busy_until.isoformat() if prefs.busy_until else None,
        "private_topics": list(prefs.private_topics),
        "always_ask_topics": list(prefs.always_ask_topics),
        "auto_answer_enabled": prefs.auto_answer_enabled,
        "rules": [
            {"id": r["id"], "requester_user_id": r.get("requester_user_id"),
             "requester": display_name(names.get(r["requester_user_id"])) if r.get("requester_user_id") else None,
             "topic": r.get("topic"), "enabled": bool(r.get("enabled"))}
            for r in _load_rules(db, company_id, actor["id"])
        ],
        "company": {
            "never_auto_topics": list(policy.never_auto_topics),
            "blocked_topics": list(policy.blocked_topics),
            "expiry_hours": policy.expiry_hours,
            "escalation_enabled": policy.escalation_enabled,
            "escalation_after_hours": policy.escalation_after_hours,
            "escalation_user_id": policy.escalation_user_id,
        },
        "topics": [{"key": k, "label": t.label, "sensitive": t.sensitive, "hard_private": t.hard_private}
                   for k, t in TOPICS.items()],
        "teammates": [{"user_id": p["id"], "display_name": display_name(p), "role_label": role_label(p.get("role"))}
                      for p in _team(db, company_id) if p["id"] != actor["id"]],
    }


def update_preferences(db, actor: dict, changes: dict) -> dict:
    company_id = actor["company_id"]
    current = load_preferences(db, company_id, actor["id"])
    row = {
        "company_id": company_id, "user_id": actor["id"],
        "busy_mode": current.busy_mode,
        "busy_until": current.busy_until.isoformat() if current.busy_until else None,
        "private_topics": list(current.private_topics),
        "always_ask_topics": list(current.always_ask_topics),
        "auto_answer_enabled": current.auto_answer_enabled,
        "updated_at": _iso(utcnow()),
    }
    for key in ("private_topics", "always_ask_topics"):
        if key in changes and changes[key] is not None:
            try:
                row[key] = validate_topic_list(changes[key])
            except ValueError:
                raise TeamLinkError(422, "Unknown topic") from None
    for key in ("busy_mode", "auto_answer_enabled"):
        if changes.get(key) is not None:
            row[key] = bool(changes[key])
    if "busy_until" in changes:
        row["busy_until"] = changes["busy_until"].isoformat() if changes["busy_until"] else None
    db.table("team_link_preferences").upsert(row, on_conflict="company_id,user_id").execute()
    if current.busy_mode and not row["busy_mode"]:
        release_busy(db, company_id, actor["id"])
    write_audit_event(db, company_id=company_id, event_type="team_link_preferences_updated",
                      actor_id=actor["id"], action_class="draft", capability="team_link", path_used="api",
                      metadata={"fields": sorted(k for k in changes if changes[k] is not None)})
    return get_settings_view(db, actor)


def release_busy(db, company_id: str, user_id: str) -> None:
    db.table("team_link_requests").update({"status": "pending", "updated_at": _iso(utcnow())}) \
        .eq("company_id", company_id).eq("responder_user_id", user_id).eq("status", "waiting_busy").execute()


def add_rule(db, actor: dict, *, requester_id: Optional[str], topic: Optional[str]) -> dict:
    company_id = actor["company_id"]
    if not requester_id and not topic:
        raise TeamLinkError(422, "Pick a person, a topic, or both")
    if topic is not None:
        if topic not in TOPICS:
            raise TeamLinkError(422, "Unknown topic")
        if get_topic(topic).hard_private or topic in load_company_policy(db, company_id).never_auto_topics:
            raise TeamLinkError(403, "Your company does not allow automatic answers on this topic")
        if not role_can_see(actor["role"], topic):
            raise TeamLinkError(403, "You don't hold this kind of data")
    if requester_id is not None:
        person = _teammate(db, company_id, requester_id)
        if person is None or person["id"] == actor["id"]:
            raise TeamLinkError(404, "Teammate not found")
    existing = [r for r in _load_rules(db, company_id, actor["id"])
                if r.get("requester_user_id") == requester_id and r.get("topic") == topic]
    if existing:
        rows = _rows(db.table("team_link_auto_rules").update({"enabled": True})
                     .eq("company_id", company_id).eq("id", existing[0]["id"]).execute())
    else:
        rows = _rows(db.table("team_link_auto_rules").insert({
            "company_id": company_id, "owner_user_id": actor["id"],
            "requester_user_id": requester_id, "topic": topic, "enabled": True,
        }).execute())
    write_audit_event(db, company_id=company_id, event_type="team_link_auto_rule_enabled", actor_id=actor["id"],
                      action_class="draft", capability="team_link", path_used="api",
                      metadata={"requester_user_id": requester_id, "topic": topic})
    return rows[0] if rows else {}


def _ensure_off_scope(db, actor: dict, *, requester_id: Optional[str], topic: Optional[str]) -> None:
    """Persist a disabled person-wide / topic-wide rule as an override.

    decide_auto_answer treats it as "never for this person/topic", so a
    broader enabled rule cannot immediately re-authorize what was turned off.
    """
    company_id = actor["company_id"]
    if requester_id is not None:
        person = _teammate(db, company_id, requester_id)
        if person is None or person["id"] == actor["id"]:
            raise TeamLinkError(404, "Teammate not found")
    exists = [r for r in _load_rules(db, company_id, actor["id"])
              if r.get("requester_user_id") == requester_id and r.get("topic") == topic]
    if not exists:
        db.table("team_link_auto_rules").insert({
            "company_id": company_id, "owner_user_id": actor["id"],
            "requester_user_id": requester_id, "topic": topic, "enabled": False,
        }).execute()


def turn_off_auto(db, actor: dict, *, scope: str, value: Optional[str] = None) -> dict:
    """One-tap off: all, one person, one topic, or one rule."""
    company_id = actor["company_id"]
    q = db.table("team_link_auto_rules").update({"enabled": False}) \
        .eq("company_id", company_id).eq("owner_user_id", actor["id"])
    if scope == "all":
        update_preferences(db, actor, {"auto_answer_enabled": False})
        q.execute()
    elif scope == "person" and value:
        q.eq("requester_user_id", value).execute()
        _ensure_off_scope(db, actor, requester_id=value, topic=None)
    elif scope == "topic" and value:
        if value not in TOPICS:
            raise TeamLinkError(422, "Unknown topic")
        q.eq("topic", value).execute()
        _ensure_off_scope(db, actor, requester_id=None, topic=value)
    elif scope == "rule" and value:
        q.eq("id", value).execute()
    else:
        raise TeamLinkError(422, "Choose what to turn off")
    write_audit_event(db, company_id=company_id, event_type="team_link_auto_answer_off", actor_id=actor["id"],
                      action_class="draft", capability="team_link", path_used="api",
                      metadata={"scope": scope, "value": value})
    return get_settings_view(db, actor)


def update_company_policy(db, actor: dict, changes: dict) -> dict:
    if actor.get("role") != "owner":
        raise TeamLinkError(403, "Only the owner can change company limits")
    company_id = actor["company_id"]
    current = load_company_policy(db, company_id)
    row = {
        "company_id": company_id,
        "never_auto_topics": list(current.never_auto_topics),
        "blocked_topics": list(current.blocked_topics),
        "expiry_hours": current.expiry_hours,
        "escalation_enabled": current.escalation_enabled,
        "escalation_after_hours": current.escalation_after_hours,
        "escalation_user_id": current.escalation_user_id,
        "updated_by": actor["id"], "updated_at": _iso(utcnow()),
    }
    for key in ("never_auto_topics", "blocked_topics"):
        if changes.get(key) is not None:
            try:
                values = validate_topic_list(changes[key])
            except ValueError:
                raise TeamLinkError(422, "Unknown topic") from None
            # Hard-private topics stay limited no matter what.
            row[key] = sorted(set(values) | {"pay", "personal"})
    for key in ("expiry_hours", "escalation_after_hours"):
        if changes.get(key) is not None:
            row[key] = int(changes[key])
    if changes.get("escalation_enabled") is not None:
        row["escalation_enabled"] = bool(changes["escalation_enabled"])
    if "escalation_user_id" in changes:
        target = changes["escalation_user_id"]
        if target:
            person = _teammate(db, company_id, target)
            if person is None or person.get("role") not in {"owner", "manager"}:
                raise TeamLinkError(422, "Escalations go to an active owner or manager")
        row["escalation_user_id"] = target or None
    db.table("team_link_company_policy").upsert(row, on_conflict="company_id").execute()
    write_audit_event(db, company_id=company_id, event_type="team_link_company_policy_updated",
                      actor_id=actor["id"], action_class="commit", capability="team_link", path_used="api",
                      metadata={"fields": sorted(changes)})
    return get_settings_view(db, actor)


# ─── Sweep: expiry, one reminder, escalation, busy release ───────────────────

def _expire(db, request: dict, now: datetime) -> None:
    try:
        _transition(db, request, {"status": "expired", "decided_at": _iso(now)})
    except TeamLinkError:
        return
    _log(db, company_id=request["company_id"], event="expired", actor_id=None, request=request)


def sweep(db, now: Optional[datetime] = None) -> dict:
    """Run by the scheduler with the service role. Idempotent."""
    now = now or utcnow()
    counts = {"expired": 0, "reminded": 0, "escalated": 0, "released": 0}
    rows = _rows(db.table("team_link_requests").select("*").in_("status", list(OPEN_STATUSES)).limit(1000).execute())
    policies: dict[str, CompanyPolicy] = {}
    for r in rows:
        company_id = r["company_id"]
        created, expires = parse_ts(r["created_at"]), parse_ts(r["expires_at"])
        if expires <= now:
            _expire(db, r, now)
            counts["expired"] += 1
            continue
        if r["status"] == "waiting_busy":
            if not load_preferences(db, company_id, r["responder_user_id"]).is_busy(now):
                try:
                    r = _transition(db, r, {"status": "pending"})
                    counts["released"] += 1
                except TeamLinkError:
                    continue
        if not r.get("reminder_sent_at") and now >= created + (expires - created) / 2:
            rows_upd = _rows(db.table("team_link_requests").update({"reminder_sent_at": _iso(now)})
                             .eq("company_id", company_id).eq("id", r["id"]).is_("reminder_sent_at", "null").execute())
            if rows_upd:
                _log(db, company_id=company_id, event="reminded", actor_id=None, request=r)
                counts["reminded"] += 1
        policy = policies.setdefault(company_id, load_company_policy(db, company_id))
        if (r.get("urgency") == "urgent" and not r.get("escalated_to") and policy.escalation_enabled
                and policy.escalation_user_id
                and policy.escalation_user_id not in {r["requester_user_id"], r["responder_user_id"]}
                and now >= created + timedelta(hours=policy.escalation_after_hours)
                and _teammate(db, company_id, policy.escalation_user_id) is not None):
            rows_upd = _rows(db.table("team_link_requests").update({
                "escalated_to": policy.escalation_user_id, "escalated_at": _iso(now),
            }).eq("company_id", company_id).eq("id", r["id"]).is_("escalated_to", "null").execute())
            if rows_upd:
                _log(db, company_id=company_id, event="escalated", actor_id=None, request=r,
                     metadata={"escalated_to": policy.escalation_user_id})
                counts["escalated"] += 1
    return counts
