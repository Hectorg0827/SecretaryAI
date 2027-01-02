"""Sales Desk data. No document URLs or raw provider payloads."""

from datetime import date
import os
import re
from uuid import UUID
from typing import Literal
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, ConfigDict, model_validator
from app.api.accounts import (
    _assignments,
    _field,
    _order_row,
    _invoice_row,
    _finite_amount,
    filter_billable_invoices,
)
from app.api.deps import get_adapter, get_db
from app.auth.rbac import get_current_user
from app.intelligence import prospecting as discovery
from app.intelligence.team_performance import reporting_reps
from app.intelligence.field_sales import history, scope, route, retail_sites, observed_motion
from app.utils.audit import write_audit_event
from app.utils.company_date import company_today

router = APIRouter()


def prospecting_enabled():
    return os.getenv("FIELD_PROSPECTING_ENABLED", "").strip().lower() == "true"


def require_prospecting():
    if not prospecting_enabled():
        raise HTTPException(404, "Prospecting unavailable")


# Owners and managers see every account, as on the Accounts page. Setup stays with the owner.
_SEES_ALL = ("owner", "manager")


def access(user=Depends(get_current_user), db=Depends(get_db)):
    company, actor, role = user.get("company_id"), user.get("sub"), user.get("role")
    if not company or not actor or role not in (*_SEES_ALL, "sales_rep"):
        raise HTTPException(403, "Field access denied")
    names = {}
    offset = 0
    while True:
        staff = (
            db.table("users").select("id,full_name")
            .eq("company_id", company).eq("role", "sales_rep").eq("is_active", True)
            .order("id").range(offset, offset + 999).execute().data or []
        )
        if not staff:
            break
        for row in staff:
            key = str(row["id"])
            if key in names:
                raise HTTPException(503, "Roster changed during loading. Refresh to retry.")
            names[key] = row.get("full_name") or "Rep"
        offset += len(staff)
        if len(staff) < 1000:
            break
    settings = {}
    for start in range(0, 100000, 1000):
        rows = (
            db.table("field_settings")
            .select("kind,ref,data")
            .eq("company_id", company)
            .order("kind")
            .order("ref")
            .range(start, start + 999)
            .execute()
            .data
            or []
        )
        for row in rows:
            settings.setdefault(row["kind"], {})[row["ref"]] = row["data"]
        if len(rows) < 1000:
            break
    team = settings.get("team", {}).get("structure", {}).get("paths", {})
    visible = scope(actor, role, team, names)
    if role not in _SEES_ALL and not visible:
        raise HTTPException(403, "Inactive representative")
    return (
        company,
        actor,
        role,
        names,
        settings,
        team,
        visible,
        _assignments(db, company),
    )


def allowed(ctx, key):
    return ctx[2] in _SEES_ALL or ctx[7].get(key) in ctx[6]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["team", "license", "product"]
    ref: str = Field(min_length=1, max_length=150)
    paths: dict[str, tuple[str, str]] = Field(default_factory=dict, max_length=1000)
    permit: str = Field(default="", pattern=r"^[A-Za-z0-9-]{0,40}$")
    license_state: Literal["NY", "NJ"] = "NY"
    supplier: str = Field(default="", max_length=150)
    product: str = Field(default="", max_length=150)
    package: str = Field(default="", max_length=150)
    units_per_case: int | None = Field(default=None, ge=1, le=1000)
    image: str = Field(
        default="", pattern=r"^(|/products/[A-Za-z0-9_-]+\.(webp|png|jpg))$"
    )


@router.post("/settings")
def configure(body: Settings, ctx=Depends(access), db=Depends(get_db)):
    company, actor, role, names, settings, *_ = ctx
    if role != "owner":
        raise HTTPException(403, "Owner required")
    if body.kind == "team":
        levels = [
            set(body.paths),
            {s for s, d in body.paths.values()},
            {d for s, d in body.paths.values()},
        ]
        if (
            body.ref != "structure"
            or sum(map(len, levels)) != len(set.union(*levels))
            or not set.union(*levels).issubset(names)
        ):
            raise HTTPException(422, "Choose distinct active people for each level")
        if len(dict(body.paths.values())) != len(set(body.paths.values())):
            raise HTTPException(422, "Each supervisor needs one district manager")
    if (
        body.kind == "license"
        and body.permit
        and any(
            k != body.ref and v["permit"] == body.permit and v.get("license_state", "NY") == body.license_state
            for k, v in settings.get("license", {}).items()
        )
    ):
        raise HTTPException(409, "License already linked")
    db.table("field_settings").upsert(
        dict(
            company_id=company,
            kind=body.kind,
            ref=body.ref,
            data=body.model_dump(mode="json", exclude={"ref", "kind"}),
        ),
        on_conflict="company_id,kind,ref",
    ).execute()
    write_audit_event(
        db,
        company_id=company,
        event_type="field_sales_settings",
        actor_id=actor,
        metadata={"kind": body.kind, "ref": body.ref},
    )
    return {"saved": True}


async def licenses(where):
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            response = await client.get(
                "https://data.ny.gov/resource/9s3h-dpkz.json",
                params={"$where": where, "$limit": 1000, "$order": "licensepermitid"},
            )
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "NY license lookup unavailable") from exc


async def records(adapter, ctx):
    """Accounts this person may see, with a year of invoices. Unreadable data is an outage."""
    try:
        return await _records(adapter, ctx)
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise HTTPException(
            503, "Some invoices could not be read, so nothing is shown"
        ) from exc


async def _records(adapter, ctx):
    customers = {
        str(_field(c, "qb_id")): c
        for c in await adapter.get_all_customers()
        if _field(c, "qb_id")
        and allowed(ctx, str(_field(c, "qb_id")))
    }
    invoices = []
    if customers:
        for inv in await adapter.get_orders_last_n_days(365):
            if _field(inv, "customer_id") not in customers:
                continue
            if (_field(inv, "currency") or "USD") != "USD":
                raise HTTPException(422, "Mixed currencies unsupported in field sales")
            row = _invoice_row(inv)
            detail = _order_row(inv)
            lines = []
            for item in row["items"]:

                def value(field):
                    v = _field(item, field)
                    return (
                        str(_finite_amount(v, field=field, signed=True))
                        if v is not None
                        else None
                    )

                sku = str(_field(item, "item_id") or "")
                meta = ctx[4].get("product", {}).get(sku, {})
                lines.append(
                    dict(
                        sku=sku,
                        name=_field(item, "name") or sku,
                        quantity=value("quantity"),
                        price=value("unit_price"),
                        amount=value("amount"),
                        **{
                            k: meta.get(k)
                            for k in ("supplier", "product", "package", "image", "units_per_case")
                        },
                    )
                )
            invoices.append(
                dict(
                    detail,
                    lines=lines,
                    customer=row["customer_id"],
                    number=_field(inv, "number"),
                )
            )
    return customers, sorted(
        filter_billable_invoices(invoices),
        key=lambda i: i["invoice_date"],
        reverse=True,
    )


@router.get("/desk")
async def desk(
    ctx=Depends(access), adapter=Depends(get_adapter), db=Depends(get_db)
):
    company, actor, role, names, settings, team, visible, assigned = ctx
    day = company_today(db, company)
    customers, invoices = await records(adapter, ctx)
    complete = True
    try:
        unpaid = await adapter.get_open_invoice_summaries()
    except (RuntimeError, AttributeError, NotImplementedError, httpx.HTTPError):
        complete = False
        unpaid = []
    known = {(i["customer"], i["id"]) for i in invoices}
    older = []
    for inv in unpaid:
        customer = _field(inv, "customer_id")
        if customer not in customers:
            continue
        if (_field(inv, "currency") or "USD") != "USD":
            raise HTTPException(422, "Mixed currencies unsupported in field sales")
        detail = _order_row(inv)
        if (customer, detail["id"]) not in known:
            older.append(
                dict(
                    detail,
                    customer=customer,
                    lines=[],
                    number=_field(inv, "number"),
                    line_items_observed=False,
                )
            )
    linked = {
        k: v["permit"]
        for k, v in settings.get("license", {}).items()
        if k in customers and v["permit"]
    }
    market_by_account = {k: v.get("license_state", "NY")
                         for k, v in settings.get("license", {}).items() if k in linked}
    permits = sorted({p for k, p in linked.items() if market_by_account[k] == "NY"})
    lookup = {}
    for i in range(0, len(permits), 40):
        try:
            for row in await licenses(
                "licensepermitid in ("
                + ",".join("'" + p + "'" for p in permits[i : i + 40])
                + ")"
            ):
                lookup[("NY", row["licensepermitid"])] = row
        except HTTPException:
            break
    nj_permits = sorted({p for k, p in linked.items() if market_by_account[k] == "NJ"})
    if nj_permits:
        try:
            stamp, _ = _nj_snapshot(db, day)
            if stamp:
                for i in range(0, len(nj_permits), 40):
                    rows = (db.table("field_nj_licenses").select("permit,license_type,expiry")
                            .eq("source_date", stamp).in_("permit", nj_permits[i:i+40]).execute().data or [])
                    for row in rows:
                        lookup[("NJ", row["permit"])] = {"description": row["license_type"], "expirationdate": row["expiry"]}
        except Exception:
            pass  # Missing/stale NJ source stays unknown, not active.
    accounts = []
    for key, c in customers.items():
        rep = assigned.get(key)
        license_row = lookup.get((market_by_account.get(key), linked.get(key)), {})
        expiry = (license_row.get("expirationdate") or "")[:10]
        accounts.append(
            dict(
                id=key,
                name=_field(c, "name"),
                phone=_field(c, "phone"),
                email=_field(c, "email"),
                balance=_field(c, "balance"),
                rep=rep,
                mine=actor == rep,
                permit=linked.get(key),
                license_state=market_by_account.get(key, "NY"),
                license_type=license_row.get("description"),
                expiry=expiry,
                days=(date.fromisoformat(expiry) - day).days if expiry else None,
            )
        )
    grouped = {}
    for invoice in invoices:
        grouped.setdefault(invoice["customer"], []).append(invoice)
    for account in accounts:
        own = grouped.get(account["id"], [])
        account["products"] = history(own, day)
        account["partial"] = any(not i["line_items_observed"] for i in own)
    return dict(
        prospecting_enabled=prospecting_enabled(),
        team_performance=bool(reporting_reps(ctx)),
        accounts=accounts,
        invoices=invoices,
        older=filter_billable_invoices(older),
        complete=complete,
        today=day,
        owner=role == "owner",
        sets_goals=role in _SEES_ALL,
        staff={k: v for k, v in names.items() if k in visible},
        paths={k: v for k, v in team.items() if k in visible and role == "owner"},
    )


class Count(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str = Field(min_length=1, max_length=180)
    stock: int | None = Field(None, ge=0, le=1000000)
    order: int | None = Field(None, ge=0, le=1000000)
    shelf_units: int | None = Field(None, ge=0, le=1000000)
    backroom_units: int | None = Field(None, ge=0, le=1000000)
    display_units: int | None = Field(None, ge=0, le=1000000)
    received_units: int | None = Field(None, ge=0, le=1000000)
    adjustment_units: int | None = Field(None, ge=-1000000, le=1000000)
    previous_count_id: UUID | None = None
    interval_verified: bool = False

    @model_validator(mode="after")
    def require_interval_evidence(self):
        if self.interval_verified and any(v is None for v in (
            self.shelf_units, self.backroom_units, self.display_units,
            self.received_units, self.adjustment_units, self.previous_count_id,
        )):
            raise ValueError("Verify all count zones, receipts, adjustments and the previous count")
        return self


class Visit(BaseModel):
    id: UUID
    notes: str = Field(max_length=4000)
    follow_up: str = Field(default="", max_length=500)
    follow_up_done: UUID | None = None  # the earlier visit whose follow-up this one closes
    counts: list[Count] = Field(max_length=1000)

    @model_validator(mode="after")
    def unique_skus(self):
        if len({c.sku for c in self.counts}) != len(self.counts):
            raise ValueError("Count each product only once per visit")
        return self


@router.post("/visit/{key}")
def save(key: str, body: Visit, ctx=Depends(access), db=Depends(get_db)):
    if ctx[2] != "sales_rep" or ctx[7].get(key) != ctx[1]:
        raise HTTPException(403, "Only the assigned representative can record a visit")
    # The screen keeps one id per visit, so pressing Save again never adds a copy.
    db.table("field_visits").upsert(
        dict(
            company_id=ctx[0],
            id=str(body.id),
            account=key,
            author=ctx[1],
            data=body.model_dump(mode="json", exclude={"id"}),
        ),
        on_conflict="company_id,id",
        ignore_duplicates=True,
    ).execute()
    return {"saved": True}


@router.get("/visit/{key}")
def visits(key: str, ctx=Depends(access), db=Depends(get_db)):
    if not allowed(ctx, key):
        raise HTTPException(404, "Account unavailable")
    return (
        db.table("field_visits")
        .select("id,created_at,data")
        .eq("company_id", ctx[0])
        .eq("account", key)
        .order("created_at", desc=True)
        .order("id", desc=True)
        .limit(60)
        .execute()
        .data
        or []
    )


@router.get("/nearby")
async def nearby(
    lat: float = Query(ge=-90, le=90),
    lon: float = Query(ge=-180, le=180),
    ctx=Depends(access),
    db=Depends(get_db),
):
    require_prospecting()
    # Three decimals is about a city block: close enough to search, not a doorstep.
    lat, lon = round(lat, 3), round(lon, 3)
    rows = await licenses(f"within_circle(georeference,{lat},{lon},1609)")
    links = {
        v["permit"]: k for k, v in ctx[4].get("license", {}).items() if v["permit"] and v.get("license_state", "NY") == "NY"
    }
    stops = []
    for row in retail_sites(rows, links, company_today(db, ctx[0])):
        point = row["georeference"]["coordinates"]
        permit = row["licensepermitid"]
        key = links.get(permit)
        rep = ctx[7].get(key)
        stops.append(
            dict(
                point=point[::-1],
                category=row["description"],
                permit=permit,
                name=row.get("dba") or row.get("legalname"),
                address=row.get("actualaddressofpremises"),
                account=key if key and allowed(ctx, key) else None,
                assigned=(ctx[3].get(rep) if allowed(ctx, key) else "Another rep") if rep else None,
                linked=bool(key),
                mine=rep == ctx[1],
            )
        )
    return dict(
        stops=stops,
        truncated=len(rows) == 1000,
        route=route((lat, lon), [s for s in stops if s["mine"] or not s["linked"]]),
    )


@router.get("/movement/{key}")
def movement(key: str, ctx=Depends(access), db=Depends(get_db)):
    """A measurement is visible only in the same scope as the underlying visits."""
    return observed_motion(visits(key, ctx, db))


async def _field_books(key, ctx, db, adapter):
    from app.order_entry.collect import Books
    if not allowed(ctx, key):
        raise HTTPException(404, "Account unavailable")
    books = await Books.load(db, ctx[0], adapter)
    customer = next((c for c in books.customers if str(c["id"]) == key), None)
    if customer is None:
        raise HTTPException(404, "Account unavailable")
    # Even if catalog matching falls back to names, never match another customer.
    books.customers = [customer]
    return books, customer


async def _field_stock(adapter):
    """Accounting on-hand, not a reservation or available-to-promise calculation."""
    from app.intelligence.sales_ops.common import dec
    try:
        result = {}
        for i in await adapter.get_inventory_merged():
            key = str(i.get("qb_id") or "")
            qty = dec(i.get("total_qty"))
            if key and qty is not None and qty >= 0 and not i.get("reconciliation_required"):
                result[key] = qty if key not in result else None
        return result
    except Exception:
        return {}


@router.get("/catalog/{key}")
async def field_catalog(key: str, ctx=Depends(access), db=Depends(get_db), adapter=Depends(get_adapter)):
    from app.intelligence.sales_ops.order_match import our_price
    from app.api.sales_ops.orders import _load_registry
    from app.intelligence.compliance.department.operational_controls import eligibility
    books, customer = await _field_books(key, ctx, db, adapter)
    state = str(customer.get("state") or "")
    checks = eligibility(db, ctx[0], key, state, books.catalog.items, books.today, _load_registry)
    stock = await _field_stock(adapter)
    settings = ctx[4].get("product", {})
    return {"products": [
        dict(id=item["id"], sku=item["sku"], name=item["name"],
             package=settings.get(item["id"], {}).get("package"),
             image=settings.get(item["id"], {}).get("image"),
             units_per_case=settings.get(item["id"], {}).get("units_per_case"),
             case_price=our_price(item, key, books.book, books.today),
             distributor_on_hand=stock.get(item["id"]), compliance=check)
        for item, check in zip(books.catalog.items, checks["lines"])
    ]}


class FieldOrderLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(min_length=1, max_length=40)
    cases: int = Field(gt=0, le=1000000)


class FieldOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    lines: list[FieldOrderLine] = Field(min_length=1, max_length=200)
    requested_date: date | None = None
    send: bool = False

    @model_validator(mode="after")
    def distinct_products(self):
        if len({line.item_id for line in self.lines}) != len(self.lines):
            raise ValueError("Combine quantities for the same product")
        return self


@router.post("/order/{key}")
async def field_order(key: str, body: FieldOrder, ctx=Depends(access), db=Depends(get_db), adapter=Depends(get_adapter)):
    """Request the full quantity, including shortages; never allocates or writes to QuickBooks."""
    from app.order_entry import collect, store, field_dispatch
    if ctx[2] != "sales_rep" or ctx[7].get(key) != ctx[1]:
        raise HTTPException(403, "Only the assigned representative can request an order")
    company, actor = ctx[:2]
    try:
        dispatch = field_dispatch.route(store.read_settings(db, company))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    books, customer = await _field_books(key, ctx, db, adapter)
    stock = await _field_stock(adapter)
    lines, choices, snapshot, warnings = [], {"customer_id": key, "lines": {}}, [], []
    for n, line in enumerate(body.lines):
        item = books.catalog.by_id.get(line.item_id)
        if not item:
            raise HTTPException(422, "A selected product is no longer sellable. Refresh the catalog.")
        lines.append(dict(qty=str(line.cases), text=item["name"], sku=item["sku"], unit="case", unit_price=None))
        choices["lines"][str(n)] = {"item_id": item["id"]}
        on_hand = stock.get(item["id"])
        shortage = max(0, line.cases - on_hand) if on_hand is not None else None
        snapshot.append(dict(item_id=item["id"], requested_cases=line.cases,
                             on_hand=str(on_hand) if on_hand is not None else None,
                             potential_backorder=str(shortage) if shortage is not None else None))
        if shortage is None:
            warnings.append(f'{item["name"]}: distributor on-hand unknown; confirm availability')
        elif shortage > 0:
            warnings.append(f'{item["name"]}: {shortage} cases potentially backordered; full request retained')
    asked = dict(customer=customer["name"], customer_id=key, place="", email="", lines=lines,
                 field_stock_snapshot=snapshot, field_dispatch=dispatch)
    match = books.match(asked, choices)
    if match["customer"]["customer_id"] != key or len(match["lines"]) != len(body.lines) or any(
        l.get("item_id") != wanted.item_id or l.get("qty") is None
        for l, wanted in zip(match["lines"], body.lines)
    ):
        raise HTTPException(409, "Order no longer matches the selected account and products")
    from app.api.sales_ops.orders import _load_registry
    from app.intelligence.compliance.department.operational_controls import eligibility
    checks = eligibility(db, company, key, match["customer"]["state"], lines, books.today, _load_registry,
                         on=max(books.today, body.requested_date) if body.requested_date else books.today)
    asked["field_compliance"] = checks
    for item, check in zip(lines, checks["lines"]):
        if check["status"] != "ok":
            warnings.append(f'{item["text"]}: compliance {"hold" if check["status"] == "problem" else "verification required"}; request is not shipment clearance')
    asked["field_customer_address"] = match["customer"].get("address") or ""
    asked["field_rep_name"] = ctx[3].get(actor) or "Assigned representative"
    if not body.send:
        return {"sent": False, "match": match, "stock": snapshot, "warnings": warnings, "compliance": checks, "route": dispatch["mode"],
                "email_held": dispatch["mode"] == "email" and checks["verdict"] != "ok"}
    source_ref = f"field:{actor}:{body.id}"
    record = dict(company_id=company, source="rep", source_ref=source_ref, status="needs_review",
                  asked=asked, match_choices=choices, requested_date=body.requested_date.isoformat() if body.requested_date else None,
                  raw_excerpt="", notes="Field visit order. On-hand snapshot is not an allocation; confirm actual fulfillment.",
                  intake_warnings=warnings, created_by=actor, assigned_rep_id=actor,
                  check_back="confirmed", check_back_at=store.now_iso(), **collect.match_fields(match))
    try:
        written = store.rows(db.table("order_queue").upsert(record,
            on_conflict="company_id,source,source_ref", ignore_duplicates=True).execute())
        if not written:
            old = store.rows(db.table("order_queue").select("id,source_ref,account_ref,account_name,assigned_rep_id,asked,requested_date,status,entry_state")
                             .eq("company_id", company).eq("source", "rep").eq("source_ref", source_ref).execute())
            if not old or old[0]["account_ref"] != key or str(old[0]["assigned_rep_id"]) != actor:
                raise HTTPException(409, "This request reference is already in use")
            if old[0]["asked"]["lines"] != lines or old[0].get("requested_date") != record["requested_date"]:
                raise HTTPException(409, "This request was already sent with different details")
            record = old[0]
            dispatch = field_dispatch.order_route(record)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Order could not be saved. Retry the same request.") from exc
    if written:
        write_audit_event(db, company_id=company, actor_id=actor, event_type="field_order_requested",
                          metadata={"account": key, "source_ref": source_ref, "lines": len(lines)})
    if dispatch["mode"] == "email" and checks["verdict"] == "ok":
        try:
            if record.get("status") != "cancelled" and record.get("entry_state") not in ("entered", "by_hand", "sending"):
                field_dispatch.prepare_email(db, company, actor, record)
        except Exception as exc:
            raise HTTPException(503, "Order request saved, but the email draft was not confirmed. Retry the same request or ask Sales Desk to prepare the email.") from exc
    return {"sent": True, "duplicate": not written, "match": match, "stock": snapshot, "warnings": warnings,
            "route": dispatch["mode"], "compliance": checks, "email_held": dispatch["mode"] == "email" and checks["verdict"] != "ok"}


# Discovery uses the entire company's address index only for matching and peer
# aggregation. It never returns private records outside the rep's assignment.


def _nj_snapshot(db, today):
    rows = (db.table("field_nj_snapshots").select("source_date")
            .lte("source_date", today.isoformat()).order("source_date", desc=True)
            .limit(1).execute().data or [])
    if not rows:
        return None, "No verified NJ monthly registry imported"
    stamp = discovery.day(rows[0]["source_date"])
    if not stamp or (today-stamp).days > 45:
        return None, "NJ monthly registry is stale; refresh required"
    return stamp.isoformat(), None


def _nj_sites(rows, today):
    return [
        {"state": "NJ", "permit": r["permit"], "name": r["name"],
         "street": r["street"], "city": r["city"], "zip": r["zip"],
         "category": r["category"], "license_type": r["license_type"],
         "expiry": r["expiry"], "point": [float(r["lat"]), float(r["lon"])],
         "source_date": r["source_date"]}
        for r in rows if discovery.day(r["expiry"]) and discovery.day(r["expiry"]) >= today
    ]


@router.get("/prospects")
async def prospect_list(
    response: Response,
    lat: float = Query(ge=38, le=46),
    lon: float = Query(ge=-80, le=-71),
    radius: int = Query(default=2, ge=1, le=5),
    ctx=Depends(access), db=Depends(get_db), adapter=Depends(get_adapter),
):
    response.headers["Cache-Control"] = "private, no-store"
    require_prospecting()
    today = company_today(db, ctx[0])
    lat, lon = round(lat, 3), round(lon, 3)
    # Search both registries, including across the state boundary.
    sites, sources = [], {}
    try:
        ny = await licenses(f"within_circle(georeference,{lat},{lon},{radius*1609.344})")
        sites.extend(s for row in ny if (s := discovery.ny_site(row, today)))
        sources["NY"] = {"status": "limited" if len(ny) >= 1000 else "available",
                         "as_of": None, "note": "Official active-license feed; confirm status before visit."}
    except HTTPException:
        sources["NY"] = {"status": "unavailable", "as_of": None, "note": "NY license feed unavailable"}
    try:
        stamp, reason = _nj_snapshot(db, today)
        if stamp:
            # Conservative bounding box; exact radius applied after retrieval.
            rows = (db.table("field_nj_licenses").select("*").eq("source_date", stamp)
                    .gte("lat", lat-radius/60).lte("lat", lat+radius/60)
                    .gte("lon", lon-radius/44).lte("lon", lon+radius/44)
                    .gte("expiry", today.isoformat()).order("permit").limit(1000).execute().data or [])
            sites.extend(_nj_sites(rows, today))
            sources["NJ"] = {"status": "limited" if len(rows) >= 1000 else "available",
                             "as_of": stamp, "note": "Official monthly report; geocoded subset, verify active status before visit."}
        else:
            sources["NJ"] = {"status": "unavailable", "as_of": None, "note": reason}
    except Exception:
        sources["NJ"] = {"status": "unavailable", "as_of": None, "note": "NJ registry unavailable"}
    # Reconcile across the entire tenant, not just a representative's customers.
    customers = await adapter.get_customer_addresses()
    all_customers = await adapter.get_all_customers()
    checked = {str(c.get("id")) for c in customers if c.get("id")}
    # Desktop includes inactive customers in its master list but not address index.
    # Screen all known names (including old accounts), then flag incomplete address coverage.
    missing = [c for c in all_customers if str(_field(c, "qb_id")) not in checked]
    # An indexed customer already has a verified name/address; a missing master-list
    # name is only blocking when the account cannot be identified in either source.
    if any(not discovery.norm(_field(c, "name")) for c in missing) or any(not discovery.norm(c.get("name")) for c in customers):
        return {"sources": sources, "items": [], "reason": "Company customer matching is incomplete; no prospects shown."}
    address_gap = bool(missing) or any(not all((c.get("street"), c.get("zip"), c.get("state"))) for c in customers)
    # Screen master-list aliases too, including historical customers, without
    # falsely marking an indexed customer as missing its address.
    customers = [*customers, *({"name": _field(c, "name")} for c in all_customers if discovery.norm(_field(c, "name")))]
    linked = {(v.get("license_state", "NY"), v["permit"]) for v in ctx[4].get("license", {}).values() if v.get("permit")}
    result = discovery.candidates(sites, customers, linked, lat, lon, radius)
    return {"sources": sources, "items": result,
            "matching_warning": "Some current or historical customer records lack complete delivery addresses; confirm duplicate status." if address_gap else None,
            "reason": None if result else "No unmatched licensed prospects in the available source coverage."}


@router.get("/opportunities/{key}")
async def placement_opportunities(
    key: str, response: Response, ctx=Depends(access), db=Depends(get_db), adapter=Depends(get_adapter)
):
    response.headers["Cache-Control"] = "private, no-store"
    require_prospecting()
    # Only the assigned rep can query a target; no arbitrary cohort filters.
    if ctx[7].get(key) != ctx[1]:
        raise HTTPException(404, "Assigned account not found")
    today = company_today(db, ctx[0])
    customers = {str(c["id"]): c for c in await adapter.get_customer_addresses() if c.get("id")}
    target = customers.get(key)
    if not target:
        return {"reason": "Account address unavailable.", "items": []}
    market, zip_code = discovery.state(target.get("state")), discovery.postal(target.get("zip"))
    links = ctx[4].get("license", {})
    target_permit = links.get(key, {}).get("permit")
    if not market or not zip_code or not target_permit or links.get(key, {}).get("license_state", "NY") != market:
        return {"reason": "Verified state, ZIP and linked license are required.", "items": []}
    eligible = {k: rep for k, rep in ctx[7].items()
                if rep != ctx[1] and rep in ctx[3] and k in customers
                and discovery.state(customers[k].get("state")) == market
                and discovery.postal(customers[k].get("zip")) == zip_code
                and links.get(k, {}).get("permit") and links[k].get("license_state", "NY") == market}
    permits = sorted({target_permit, *(links[k]["permit"] for k in eligible)})
    # Never silently sample a large cohort; suppress instead.
    if len(permits) > 1000 or any(not isinstance(p, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,40}", p) for p in permits):
        return {"reason": "License cohort cannot be verified.", "items": []}
    found = {}
    try:
        if market == "NY":
            for start in range(0, len(permits), 40):
                where = "licensepermitid in (" + ",".join("'" + p + "'" for p in permits[start:start+40]) + ")"
                for row in await licenses(where):
                    site = discovery.ny_site(row, today)
                    if site:
                        found[site["permit"]] = site
        else:
            stamp, _ = _nj_snapshot(db, today)
            if not stamp:
                return {"reason": "Current NJ registry required to compare licenses.", "items": []}
            for start in range(0, len(permits), 40):
                rows = (db.table("field_nj_licenses").select("*").eq("source_date", stamp)
                        .in_("permit", permits[start:start+40]).execute().data or [])
                found.update({s["permit"]: s for s in _nj_sites(rows, today)})
    except Exception:
        return {"reason": "Current license evidence unavailable.", "items": []}
    target_site = found.get(target_permit)
    if not target_site or target_site["zip"] != zip_code:
        return {"reason": "Target license could not be verified for this ZIP.", "items": []}
    # Exact license type (not merely package/on-premise) limits unsuitable matches.
    peers = {}
    for k, rep in eligible.items():
        site = found.get(links[k]["permit"])
        if (site and site["zip"] == zip_code and site["permit"] != target_permit
                and site["license_type"] == target_site["license_type"]):
            peers[k] = rep
    # Distinct premises, not multiple QB customer records for one business.
    dedup = {}
    for k in sorted(peers):
        site = found[links[k]["permit"]]
        premise = discovery.address(site["street"])
        if premise != discovery.address(target_site["street"]):
            dedup.setdefault(premise, k)
    peers = {k: peers[k] for k in dedup.values()}
    if len(peers) < discovery.MIN_PEERS or len(set(peers.values())) < 2:
        return {"reason": "Not enough comparable licensed accounts in this ZIP.", "items": []}
    return discovery.opportunities(key, peers, await adapter.get_orders_last_n_days(365),
                                   await adapter.get_order_catalog(), today)
