"""Email & communications API (mounted at /api/communications).

  GET    /triage                      sorted emails that matter (owner/manager)
  POST   /triage/sync                 read the connected Gmail or Outlook inbox and triage it
  POST   /triage/manual               triage a pasted email
  PATCH  /triage/{id}                 done / dismiss / correct the category
  GET    /sender-rules                company sender → category rules
  POST   /sender-rules
  DELETE /sender-rules/{id}
  POST   /attachments/extract         read an invoice, packing list, B/L, price list or depletion report
  GET    /attachments                 extraction drafts awaiting review
  POST   /attachments/{id}/review     accept / reject an extraction draft
  POST   /drafts                      draft a reply or new email (EN/ES) into the approval queue
  POST   /meeting-notes               turn pasted notes into follow-ups
  POST   /meeting-notes/upload        same, from a .txt or .pdf file
  GET    /followups
  PATCH  /followups/{id}

Tenant scope always comes from the signed-in user's token, never from the
request body. No endpoint here sends email: drafts wait in ``drafts`` and leave
only through ``POST /api/actions/approve/{id}`` (approve_actions permission,
PolicyEngine, durable gateway).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from app.actions.approval_queue import ApprovalQueue
from app.api import mail_center
from app.api.deps import get_adapter, get_db
from app.auth.rbac import require_permission
from app.communications import attachments as att
from app.communications import drafting, followups, triage
from app.connectors.google_access import failure_reason
from app.domain.contracts import ActionClass, ActionProposal
from app.domain.policy import PolicyEngine

log = logging.getLogger(__name__)
router = APIRouter(tags=["communications"])
router.include_router(mail_center.router)

# Email content is visible to owners and managers only (as in /api/inbox).
_read = require_permission("view_all")
_act = require_permission("trigger_actions")

Category = Literal["supplier_update", "order", "shipping_broker", "compliance", "customer_problem", "other"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_ai_call(task: str, company_id: Optional[str] = None, user_id: Optional[str] = None,
                max_tokens: int = 800):
    """Return an async ``prompt -> text`` callable, or None if AI is not configured.

    Callers must already have fenced any untrusted text in the prompt.
    """
    from app.config import get_settings
    settings = get_settings()
    key = getattr(settings, "anthropic_api_key", "") or ""
    if not key or key.startswith("test-"):
        return None

    async def call(prompt: str) -> str:
        from app.ai.model_router import model_for
        from app.ai.switchboard import Switchboard
        client = Switchboard(company_id, user_id)
        response = await client.messages.create(
            task=task,
            model=model_for(task), max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}],
        )
        return response.content[0].text
    return call


def _rows(result) -> list[dict]:
    return list(getattr(result, "data", None) or [])


def _sender_rules(db, company_id: str) -> list[dict]:
    try:
        return _rows(db.table("email_sender_rules").select("match_type, match_value, category")
                     .eq("company_id", company_id).execute())
    except Exception:
        log.warning("communications: sender rules unavailable; using built-in rules only")
        return []


def _triage_row(company_id: str, email: triage.IncomingEmail, result: triage.TriageResult) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "company_id": company_id,
        "provider": email.provider,
        "provider_message_id": email.provider_message_id,
        "thread_id": email.thread_id,
        "from_name": email.from_name,
        "from_email": email.from_email,
        "subject": email.subject,
        "snippet": email.body_text[:1000],
        "received_at": email.received_at,
        "attachment_names": email.attachment_names,
        "language": result.language,
        "category": result.category,
        "confidence": str(result.confidence),
        "method": result.method,
        "signals": result.signals,
        "priority": result.priority,
        "matters": result.matters,
        "suggested_action": result.suggested_action,
        "status": "open",
        "created_at": _now(),
    }


def _get_owned(db, table: str, row_id: str, company_id: str) -> dict:
    try:
        uuid.UUID(str(row_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found") from None
    rows = _rows(db.table(table).select("*").eq("id", row_id).eq("company_id", company_id).execute())
    if not rows:
        raise HTTPException(status_code=404, detail="Not found")
    return rows[0]


# ── Triage ────────────────────────────────────────────────────────────────────

_PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def _sent_at(row: dict) -> float:
    """When the email was sent, for sorting. Gmail and Outlook write dates differently."""
    text = str(row.get("received_at") or "")
    for read in (parsedate_to_datetime, lambda t: datetime.fromisoformat(t.replace("Z", "+00:00"))):
        try:
            return read(text).timestamp()
        except (ValueError, TypeError, IndexError, OverflowError):
            continue
    return 0.0


@router.get("/triage")
async def list_triage(
    category: Optional[Category] = None,
    status: Literal["open", "done", "dismissed"] = "open",
    include_all: bool = Query(False, description="Include emails that do not need attention"),
    limit: int = Query(100, ge=1, le=500),
    user: dict = Depends(_read),
    db=Depends(get_db),
):
    q = db.table("email_triage").select("*").eq("company_id", user["company_id"]).eq("status", status)
    if category:
        q = q.eq("category", category)
    if not include_all and category != "other":
        q = q.eq("matters", True)
    try:
        rows = _rows(q.order("created_at", desc=True).limit(limit).execute())
        # Emails that need nothing are not listed, so say how many there are.
        other = len(_rows(db.table("email_triage").select("id").eq("company_id", user["company_id"])
                          .eq("status", status).eq("matters", False).limit(500).execute()))
    except Exception as exc:
        log.warning("communications: triage list failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Email triage is unavailable") from None
    rows.sort(key=lambda r: (_PRIORITY_ORDER.get(r.get("priority"), 3), -_sent_at(r)))
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["category"]] = counts.get(r["category"], 0) + 1
    return {"items": rows, "counts": counts, "total": len(rows), "other": other}


def _existing_keys(db, company_id: str, emails: list[triage.IncomingEmail]) -> set[tuple[str, str]]:
    ids = [e.provider_message_id for e in emails]
    existing: set[tuple[str, str]] = set()
    if ids:
        for r in _rows(db.table("email_triage").select("provider, provider_message_id")
                       .eq("company_id", company_id).in_("provider_message_id", ids).execute()):
            existing.add((r["provider"], r["provider_message_id"]))
    return existing


def _triaged_ids(db, company_id: str, provider: str) -> set[str]:
    """The newest messages already sorted, so the mailbox need not send them again."""
    try:
        return {r["provider_message_id"] for r in _rows(
            db.table("email_triage").select("provider_message_id").eq("company_id", company_id)
            .eq("provider", provider).order("created_at", desc=True).limit(1000).execute())}
    except Exception:
        log.warning("communications: sorted-email list unavailable; reading everything")
        return set()


async def _store_triaged(db, company_id: str, emails: list[triage.IncomingEmail], use_ai: bool,
                         user_id: Optional[str] = None) -> dict:
    rules = _sender_rules(db, company_id)
    ai_call = get_ai_call("email_priority_batch", company_id, user_id) if use_ai else None
    existing = _existing_keys(db, company_id, emails)
    new = []
    for email in emails:
        if (email.provider, email.provider_message_id) in existing:
            continue   # never overwrite a user's correction or status on re-sync
        new.append(email)
        existing.add((email.provider, email.provider_message_id))
    at_once = asyncio.Semaphore(SORT_AT_ONCE)

    async def sort_one(email: triage.IncomingEmail) -> triage.TriageResult:
        async with at_once:
            return await triage.triage_email(email, rules, ai_call)

    created = []
    for email, result in zip(new, await asyncio.gather(*(sort_one(e) for e in new))):
        row = _triage_row(company_id, email, result)
        db.table("email_triage").insert(row).execute()
        created.append(row)
    return {"created": len(created), "skipped_existing": len(emails) - len(created), "items": created}


# How many emails the AI sorts at the same time.
SORT_AT_ONCE = 5
# Largest read-only window one sync will request from the mailbox.
SYNC_WINDOW_CAP = 300


class SyncRequest(BaseModel):
    max_results: int = Field(25, ge=1, le=100)
    unread_only: bool = True
    use_ai: bool = True


@router.post("/triage/sync")
async def sync_triage(body: SyncRequest, user: dict = Depends(_read), db=Depends(get_db),
                      adapter=Depends(get_adapter)):
    """Read (never send or modify) the connected mailbox and triage new messages."""
    provider_of = getattr(adapter, "email_provider", None)
    provider = provider_of() if callable(provider_of) else None
    if provider not in ("gmail", "outlook"):
        raise HTTPException(status_code=409, detail="Connect Gmail or Outlook first")
    # Neither syncing nor marking an item done changes the mailbox, so the
    # newest messages stay the same until the user reads them elsewhere. Widen
    # the read window (read-only) until it holds max_results messages that
    # are not triaged yet, the mailbox runs out, or the window cap is reached.
    window = body.max_results
    already = _triaged_ids(db, user["company_id"], provider)
    while True:
        try:
            raw = await adapter.get_emails(query="is:unread" if body.unread_only else "in:inbox",
                                           max_results=window, known_ids=already)
        except Exception as exc:
            log.warning("communications: mailbox read failed")
            if "ratelimitexceeded" in failure_reason(exc).lower():
                raise HTTPException(status_code=503, detail="Google asked Lion BI to slow down. "
                                    "Wait a minute, then check again. Nothing was changed.") from None
            raise HTTPException(status_code=503, detail="Mailbox unavailable; nothing was triaged") from None
        emails = []
        for message in raw or []:
            try:
                emails.append(triage.normalize_provider_message(provider, message))
            except ValueError:
                log.warning("communications: skipped a malformed %s message", provider)
        known = _existing_keys(db, user["company_id"], emails)
        # Messages we skipped came back empty, so they must never count as new.
        known |= {(provider, e.provider_message_id) for e in emails if e.provider_message_id in already}
        new = [e for e in emails if (e.provider, e.provider_message_id) not in known]
        mailbox_exhausted = len(raw or []) < window
        if len(new) >= body.max_results or mailbox_exhausted or window >= SYNC_WINDOW_CAP:
            break
        window = min(SYNC_WINDOW_CAP, window + body.max_results)
    emails = new[: body.max_results]
    out = await _store_triaged(db, user["company_id"], emails, body.use_ai, user.get("sub"))
    await _capture(db, user, out, adapter)
    out["provider"] = provider
    out["skipped_existing"] = len(known)
    out["more_may_remain"] = len(new) > body.max_results or (
        window >= SYNC_WINDOW_CAP and not mailbox_exhausted)
    return out


class ManualEmail(BaseModel):
    from_email: str = Field(..., max_length=320)
    from_name: str = Field("", max_length=200)
    subject: str = Field("", max_length=998)
    body: str = Field("", max_length=20_000)
    attachment_names: list[str] = Field(default_factory=list, max_length=20)
    use_ai: bool = True


@router.post("/triage/manual")
async def triage_manual(body: ManualEmail, user: dict = Depends(_read), db=Depends(get_db)):
    digest = hashlib.sha256(f"{body.from_email}\n{body.subject}\n{body.body}".encode()).hexdigest()[:40]
    email = triage.normalize_provider_message("manual", {
        "id": f"manual-{digest}", "from": body.from_name, "from_email": body.from_email,
        "subject": body.subject, "body": body.body, "attachments": body.attachment_names,
    })
    out = await _store_triaged(db, user["company_id"], [email], body.use_ai, user.get("sub"))
    if not out["items"]:
        raise HTTPException(status_code=409, detail="This email was already triaged")
    await _capture(db, user, out)
    return out["items"][0]


async def _capture(db, user, out, adapter=None):
    # Preserve interactive triage during rolling deploys. A monitor scan
    # replays recent rows if the ledger was temporarily unavailable.
    if not out["items"]:
        return
    try:
        from app.communications import center
        await center.refresh(db, user["company_id"], user["sub"], 1,
                             adapter=adapter, rows=out["items"])
    except Exception:
        log.warning("Mail action capture incomplete")
        out["actions_pending"] = True


class TriageUpdate(BaseModel):
    status: Optional[Literal["open", "done", "dismissed"]] = None
    category: Optional[Category] = None
    remember_sender: bool = False


@router.patch("/triage/{triage_id}")
async def update_triage(triage_id: str, body: TriageUpdate, user: dict = Depends(_read), db=Depends(get_db)):
    row = _get_owned(db, "email_triage", triage_id, user["company_id"])
    update: dict = {}
    if body.status:
        update.update(status=body.status, reviewed_by=user["sub"], reviewed_at=_now())
    if body.category:
        update.update(
            category=body.category, confidence="1.000", method="user",
            matters=body.category != "other",
            suggested_action=dict(triage.SUGGESTED_ACTIONS[body.category]),
            reviewed_by=user["sub"], reviewed_at=_now(),
        )
        if body.remember_sender and "@" in (row.get("from_email") or ""):
            _upsert_rule(db, user, "address", row["from_email"], body.category)
    if not update:
        raise HTTPException(status_code=422, detail="Nothing to update")
    res = _rows(db.table("email_triage").update(update).eq("id", triage_id)
                .eq("company_id", user["company_id"]).execute())
    return res[0] if res else {**row, **update}


# ── Sender rules ──────────────────────────────────────────────────────────────

class SenderRule(BaseModel):
    match_type: Literal["domain", "address"]
    match_value: str = Field(..., min_length=3, max_length=320)
    category: Category


def _upsert_rule(db, user: dict, match_type: str, value: str, category: str) -> dict:
    value = value.strip().lower().lstrip("@")
    if match_type == "address" and not drafting.valid_recipient(value):
        raise HTTPException(status_code=422, detail="Not a valid email address")
    if match_type == "domain" and ("@" in value or "." not in value or " " in value):
        raise HTTPException(status_code=422, detail="Not a valid domain")
    row = {"id": str(uuid.uuid4()), "company_id": user["company_id"], "match_type": match_type,
           "match_value": value, "category": category, "created_by": user["sub"], "created_at": _now()}
    existing = _rows(db.table("email_sender_rules").select("id").eq("company_id", user["company_id"])
                     .eq("match_type", match_type).eq("match_value", value).execute())
    if existing:
        db.table("email_sender_rules").update({"category": category}).eq("id", existing[0]["id"]) \
            .eq("company_id", user["company_id"]).execute()
        return {**row, "id": existing[0]["id"]}
    db.table("email_sender_rules").insert(row).execute()
    return row


@router.get("/sender-rules")
async def list_sender_rules(user: dict = Depends(_read), db=Depends(get_db)):
    return {"rules": _rows(db.table("email_sender_rules").select("*")
                           .eq("company_id", user["company_id"]).execute())}


@router.post("/sender-rules")
async def create_sender_rule(body: SenderRule, user: dict = Depends(_read), db=Depends(get_db)):
    return _upsert_rule(db, user, body.match_type, body.match_value, body.category)


@router.delete("/sender-rules/{rule_id}")
async def delete_sender_rule(rule_id: str, user: dict = Depends(_read), db=Depends(get_db)):
    _get_owned(db, "email_sender_rules", rule_id, user["company_id"])
    db.table("email_sender_rules").delete().eq("id", rule_id).eq("company_id", user["company_id"]).execute()
    return {"deleted": rule_id}


# ── Attachments ───────────────────────────────────────────────────────────────

async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(att.MAX_BYTES + 1)
    if len(data) > att.MAX_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 10 MB")
    return data


@router.post("/attachments/extract")
async def extract_attachment(
    file: UploadFile = File(...),
    triage_id: Optional[str] = Form(None),
    user: dict = Depends(_act),
    db=Depends(get_db),
):
    if triage_id:
        _get_owned(db, "email_triage", triage_id, user["company_id"])
    data = await _read_upload(file)
    try:
        ex = att.extract_attachment(file.filename or "attachment", data)
    except att.AttachmentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    row = {
        "id": str(uuid.uuid4()), "company_id": user["company_id"], "triage_id": triage_id or None,
        "filename": ex.filename, "content_sha256": ex.sha256, "file_type": ex.file_type,
        "doc_kind": ex.doc_kind, "classification_confidence": str(ex.classification_confidence),
        "route_module": ex.route_module, "fields": ex.fields, "provenance": ex.provenance,
        "items": ex.items, "warnings": ex.warnings, "status": "pending_review",
        "created_by": user["sub"], "created_at": _now(),
    }
    db.table("email_attachment_extractions").insert(row).execute()
    return {**row, "authorization": "none — draft for review; nothing was posted to any module"}


@router.get("/attachments")
async def list_extractions(
    status: Literal["pending_review", "accepted", "rejected"] = "pending_review",
    route_module: Optional[Literal["cost_check", "order_queue", "receiving", "none"]] = None,
    triage_id: Optional[str] = None,
    user: dict = Depends(_act),
    db=Depends(get_db),
):
    q = db.table("email_attachment_extractions").select("*").eq("company_id", user["company_id"]) \
        .eq("status", status)
    if route_module:
        q = q.eq("route_module", route_module)
    if triage_id:
        q = q.eq("triage_id", triage_id)
    return {"items": _rows(q.order("created_at", desc=True).limit(200).execute())}


class ReviewRequest(BaseModel):
    decision: Literal["accepted", "rejected"]


@router.post("/attachments/{extraction_id}/review")
async def review_extraction(extraction_id: str, body: ReviewRequest, user: dict = Depends(_read),
                            db=Depends(get_db)):
    """Record a human review. Acceptance hands the draft to its module's queue;
    it does not post inventory, costs or orders by itself."""
    row = _get_owned(db, "email_attachment_extractions", extraction_id, user["company_id"])
    if row.get("status") != "pending_review":
        return {"id": extraction_id, "status": row.get("status"), "already_processed": True}
    res = _rows(db.table("email_attachment_extractions").update({
        "status": body.decision, "reviewed_by": user["sub"], "reviewed_at": _now(),
    }).eq("id", extraction_id).eq("company_id", user["company_id"]).eq("status", "pending_review").execute())
    if not res:
        return {"id": extraction_id, "status": "not_pending", "already_processed": True}
    return {"id": extraction_id, "status": body.decision, "route_module": row.get("route_module")}


# ── Drafts (reply or new email) ───────────────────────────────────────────────

class DraftRequest(BaseModel):
    triage_id: Optional[str] = None            # reply to a triaged email
    to: Optional[str] = Field(None, max_length=320)
    subject: Optional[str] = Field(None, max_length=998)
    language: Optional[Literal["en", "es"]] = None
    instructions: str = Field("", max_length=2000)   # the user's note for a reply
    purpose: str = Field("", max_length=4000)        # what a new email should say
    body: Optional[str] = Field(None, max_length=200_000)   # user-written body (no AI)
    use_ai: bool = True


@router.post("/drafts")
async def create_email_draft(body: DraftRequest, user: dict = Depends(_act), db=Depends(get_db)):
    company_id = user["company_id"]
    source = None
    if body.triage_id:
        source = _get_owned(db, "email_triage", body.triage_id, company_id)
    if source and source.get("direction") == "sent":
        raise HTTPException(422, "Compose a new follow-up to the verified recipient")
    to = (body.to or (source or {}).get("from_email") or "").strip()
    language = body.language or ((source or {}).get("language") if (source or {}).get("language") in ("en", "es") else "en")
    if source:
        subject = body.subject if body.subject is not None else drafting.reply_subject(source.get("subject", ""), language)
        prompt = drafting.build_reply_prompt(
            language=language, original_from=f"{source.get('from_name', '')} <{source.get('from_email', '')}>",
            original_subject=source.get("subject", ""), original_body=source.get("snippet", ""),
            instructions=body.instructions)
        category = source.get("category", "other")
        recipient_name = source.get("from_name", "")
    else:
        if not body.body and not body.purpose.strip():
            raise HTTPException(status_code=422, detail="Say what the email should be about")
        subject = body.subject or ""
        prompt = drafting.build_new_email_prompt(language=language, purpose=body.purpose)
        category, recipient_name = "other", ""

    # Policy gate (draft tier): a company rule may forbid drafting external email.
    try:
        decision = await PolicyEngine(company_id, db).evaluate(ActionProposal(
            action_type="email_reply", action_class=ActionClass.DRAFT,
            description="Draft an outbound email for approval", company_id=company_id,
            requested_by=user["sub"]))
        effect = decision.effect
    except Exception:
        effect = "deny"
    if effect == "deny":
        raise HTTPException(status_code=403, detail="Your company's policy does not allow drafting this email")

    try:
        composed = await drafting.compose(
            to=to, subject=subject, language=language, prompt=prompt, fallback_category=category,
            recipient_name=recipient_name, body=body.body,
            ai_call=get_ai_call("draft_email_reply", company_id, user["sub"]) if body.use_ai else None)
    except drafting.DraftValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    content = composed.content(
        triage_id=body.triage_id,
        in_reply_to=(source or {}).get("provider_message_id"),
        provider=(source or {}).get("provider"),
    )
    draft_id = await ApprovalQueue(db).enqueue(company_id=company_id, action_type="email_reply",
                                               content=content, created_by=user["sub"])
    return {"draft_id": draft_id, "status": "pending", "content": content,
            "next_step": "Approve, edit or reject it in the approval queue; nothing is sent before approval."}


# ── Meeting notes → follow-ups ────────────────────────────────────────────────

class MeetingNotes(BaseModel):
    notes: str = Field(..., min_length=4, max_length=followups.MAX_NOTES_CHARS)
    title: str = Field("", max_length=200)
    meeting_date: Optional[date] = None
    use_ai: bool = True


async def _save_followups(db, user: dict, notes: str, title: str, meeting_date: Optional[date],
                          use_ai: bool) -> dict:
    items = followups.extract_followups(notes, meeting_date)
    ai_call = get_ai_call("detect_action_proposal", user["company_id"], user.get("sub")) if use_ai else None
    if ai_call is not None:
        items = followups.merge(items, await followups.extract_with_ai(notes, ai_call, meeting_date))
    saved = []
    for item in items:
        row = {
            "id": str(uuid.uuid4()), "company_id": user["company_id"], "source_kind": "meeting_notes",
            "source_title": title, "title": item.title, "owner_name": item.owner_name,
            "due_date": item.due_date, "status": "open", "extraction_method": item.method,
            "provenance": {"line": item.line_number, "text": item.source_text},
            "created_by": user["sub"], "created_at": _now(), "updated_at": _now(),
        }
        db.table("email_followups").insert(row).execute()
        saved.append(row)
    return {"created": len(saved), "items": saved}


@router.post("/meeting-notes")
async def meeting_notes(body: MeetingNotes, user: dict = Depends(_act), db=Depends(get_db)):
    return await _save_followups(db, user, body.notes, body.title, body.meeting_date, body.use_ai)


@router.post("/meeting-notes/upload")
async def meeting_notes_upload(
    file: UploadFile = File(...),
    title: str = Form(""),
    use_ai: bool = Form(True),
    user: dict = Depends(_act),
    db=Depends(get_db),
):
    data = await _read_upload(file)
    name = (file.filename or "").lower()
    try:
        if name.endswith(".pdf"):
            notes = att.read_file(name, data).text
        elif name.endswith((".txt", ".md")):
            notes = att._decode(data)
        else:
            raise HTTPException(status_code=422, detail="Upload a .txt, .md or .pdf file")
    except att.AttachmentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return await _save_followups(db, user, notes, title[:200] or (file.filename or "")[:200], None, use_ai)


@router.get("/followups")
async def list_followups(status: Literal["open", "done", "dismissed"] = "open",
                         user: dict = Depends(_act), db=Depends(get_db)):
    rows = _rows(db.table("email_followups").select("*").eq("company_id", user["company_id"])
                 .eq("status", status).order("created_at", desc=True).limit(500).execute())
    return {"items": rows}


class FollowupUpdate(BaseModel):
    status: Optional[Literal["open", "done", "dismissed"]] = None
    owner_name: Optional[str] = Field(None, max_length=120)
    due_date: Optional[date] = None
    title: Optional[str] = Field(None, min_length=1, max_length=500)


@router.patch("/followups/{followup_id}")
async def update_followup(followup_id: str, body: FollowupUpdate, user: dict = Depends(_act),
                          db=Depends(get_db)):
    row = _get_owned(db, "email_followups", followup_id, user["company_id"])
    update = {k: (v.isoformat() if isinstance(v, date) else v)
              for k, v in body.model_dump(exclude_none=True).items()}
    if not update:
        raise HTTPException(status_code=422, detail="Nothing to update")
    update["updated_at"] = _now()
    res = _rows(db.table("email_followups").update(update).eq("id", followup_id)
                .eq("company_id", user["company_id"]).execute())
    return res[0] if res else {**row, **update}
