"""Owner-scoped commands. The real JWT, billing and DB dependencies are wired in main."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from pydantic import Field
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import Request as WebRequest
from starlette.datastructures import UploadFile as FormFile

from .engine import Action, Plan, Quote, Strict, decide, expired, price, propose, record, stamp, wake
from .service import Store, briefing
from .workbook import LIMIT, apply_file, inspect_file


class Request(Strict):
    goal: str = Field(min_length=4, max_length=500)


class Confirm(Strict):
    plan: Plan
    request_id: UUID


class Revision(Strict):
    revision: int = Field(ge=1, strict=True)


class Update(Revision):
    action: Literal["pause", "resume", "edit", "check", "remove"]
    plan: Plan | None = None


class Decision(Revision):
    key: str = Field(min_length=1, max_length=90)
    action: Action
    content: str | None = Field(default=None, max_length=3000)


class Pricing(Revision):
    quote: Quote


def now():
    return datetime.now(timezone.utc)


async def bounded_workbook(request: WebRequest):
    # Limit the entire stream before the parser spools it, even for chunked or
    # inaccurately sized requests. MultiPartException closes partial files.
    maximum = LIMIT + 16_384
    length = request.headers.get("content-length", "")
    if length and (not length.isdecimal() or len(length) > 12 or int(length) > maximum):
        raise HTTPException(413, "Use a workbook under 1.5 MB")
    size = 0

    async def chunks():
        nonlocal size
        async for part in request.stream():
            size += len(part)
            if size > maximum:
                raise MultiPartException("Upload too large")
            yield part

    try:
        form = await MultiPartParser(request.headers, chunks(), max_files=1, max_fields=0).parse()
    except MultiPartException:
        if size > maximum:
            raise HTTPException(413, "Use a workbook under 1.5 MB") from None
        raise HTTPException(422, "Upload one workbook") from None
    try:
        workbook = form.get("workbook")
        if not isinstance(workbook, FormFile):
            raise HTTPException(422, "Upload one workbook")
        yield workbook
    finally:
        await form.close()


def live(row, at):
    plan = Plan.model_validate(row["plan"])
    if row["paused"] or expired(plan, at):
        raise HTTPException(409, "Resume or extend the watch first")
    wake(row["data"], at)
    return plan


def router_for(identity, database, settings):
    def access(response: Response, actor: dict = Depends(identity), db=Depends(database)):
        response.headers["Cache-Control"] = "private, no-store"
        return Store(db, actor, settings())

    router = APIRouter()

    @router.get("")
    def inbox(store: Store = Depends(access)):
        store.permit("read")
        return briefing(store.all(), now())

    @router.post("/preview")
    def preview(body: Request, store: Store = Depends(access)):
        store.permit("read")
        return propose(body.goal)

    @router.post("")
    def create(body: Confirm, store: Store = Depends(access)):
        row = store.create(body.plan, body.request_id, now())
        return {"id": row["id"], "revision": row["revision"]}

    @router.post("/{wid}/manage")
    def manage(wid: UUID, body: Update, store: Store = Depends(access)):
        row = store.one(wid, body.revision)
        store.permit(body.action, draft=body.action != "remove")
        at = now()
        if body.action == "remove":
            store.commit(row, remove=True)
            return {"removed": True}
        if body.action == "edit":
            if not body.plan or expired(body.plan, at):
                raise HTTPException(422, "Review the assignment and end date")
            new = body.plan.model_dump(mode="json")
            if any(row["plan"][k] != new[k] for k in ("topic", "state", "focus")):
                raise HTTPException(409, "Start a new watch for a different scope")
            row["plan"] = new
        elif body.action == "pause":
            row["paused"] = True
        else:
            if body.action == "resume":
                row["paused"] = False
            live(row, at)
        if not row["paused"]:
            row["due_at"] = stamp(at)
        record(row["data"], at, body.action)
        return {"revision": store.commit(row)["revision"]}

    @router.post("/{wid}/quote")
    def quote(wid: UUID, body: Pricing, store: Store = Depends(access)):
        at = now()
        row = store.one(wid, body.revision)
        plan = live(row, at)
        if plan.topic != "pricing":
            raise HTTPException(409, "Use a pricing watch")
        store.permit("quote", True)
        price(row["data"], plan, body.quote, at)
        row["data"]["checked_at"] = stamp(at)
        row["data"]["coverage"]["Quote"] = dict(status="Quote checked", success=stamp(at))
        return {"revision": store.commit(row)["revision"]}

    @router.post("/{wid}/file")
    def file(wid: UUID, revision: int, store: Store = Depends(access),
             workbook: UploadFile = Depends(bounded_workbook)):
        at = now()
        row = store.one(wid, revision)
        plan = live(row, at)
        if plan.topic != "notices" or plan.state != "NJ":
            raise HTTPException(409, "Text preflight is only available for New Jersey notices")
        store.permit("file", True)
        if workbook.size is not None and workbook.size > LIMIT:
            raise HTTPException(413, "Use a workbook under 1.5 MB")
        try:
            result = inspect_file(workbook.file.read(LIMIT + 1), workbook.filename or "")
        except Exception:
            raise HTTPException(422, "Use a values-only XLSX or UTF-8 CSV with headers and data, up to 5,000 rows.") from None
        apply_file(row["data"], result, at)
        return {"revision": store.commit(row)["revision"]}

    @router.post("/{wid}/decide")
    def decision(wid: UUID, body: Decision, store: Store = Depends(access)):
        at = now()
        row = store.one(wid, body.revision)
        plan = live(row, at)
        store.permit(body.action, True)
        try:
            decide(row["data"], plan, body.key, body.action, at, body.content)
        except KeyError:
            raise HTTPException(404, "Finding unavailable") from None
        except ValueError:
            raise HTTPException(409, "Action unavailable for this finding") from None
        return {"revision": store.commit(row)["revision"]}

    return router
