"""Sales Desk data. No document URLs or raw provider payloads."""

from datetime import date
from uuid import UUID
from typing import Literal
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ConfigDict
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
from app.intelligence.field_sales import history, scope, route, retail_sites
from app.utils.audit import write_audit_event
from app.utils.company_date import company_today

router = APIRouter()


# Owners and managers see every account, as on the Accounts page. Setup stays with the owner.
_SEES_ALL = ("owner", "manager")


def access(user=Depends(get_current_user), db=Depends(get_db)):
    company, actor, role = user.get("company_id"), user.get("sub"), user.get("role")
    if not company or not actor or role not in (*_SEES_ALL, "sales_rep"):
        raise HTTPException(403, "Field access denied")
    staff = (
        db.table("users")
        .select("id,full_name")
        .eq("company_id", company)
        .eq("role", "sales_rep")
        .eq("is_active", True)
        .limit(1000)
        .execute()
        .data
        or []
    )
    names = {str(r["id"]): r.get("full_name") or "Rep" for r in staff}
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
    supplier: str = Field(default="", max_length=150)
    product: str = Field(default="", max_length=150)
    package: str = Field(default="", max_length=150)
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
            k != body.ref and v["permit"] == body.permit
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
                            for k in ("supplier", "product", "package", "image")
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
    permits = sorted(set(linked.values()))
    lookup = {}
    for i in range(0, len(permits), 40):
        try:
            for row in await licenses(
                "licensepermitid in ("
                + ",".join("'" + p + "'" for p in permits[i : i + 40])
                + ")"
            ):
                lookup[row["licensepermitid"]] = row
        except HTTPException:
            break
    accounts = []
    for key, c in customers.items():
        rep = assigned.get(key)
        license_row = lookup.get(linked.get(key), {})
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
        accounts=accounts,
        invoices=invoices,
        older=filter_billable_invoices(older),
        complete=complete,
        today=day,
        owner=role == "owner",
        staff={k: v for k, v in names.items() if k in visible},
        paths={k: v for k, v in team.items() if k in visible and role == "owner"},
    )


class Count(BaseModel):
    sku: str = Field(min_length=1, max_length=180)
    stock: int | None = Field(None, ge=0, le=1000000)
    order: int | None = Field(None, ge=0, le=1000000)


class Visit(BaseModel):
    id: UUID
    notes: str = Field(max_length=4000)
    counts: list[Count] = Field(max_length=1000)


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
        .select("created_at,data")
        .eq("company_id", ctx[0])
        .eq("account", key)
        .order("created_at", desc=True)
        .limit(15)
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
    # Three decimals is about a city block: close enough to search, not a doorstep.
    lat, lon = round(lat, 3), round(lon, 3)
    rows = await licenses(f"within_circle(georeference,{lat},{lon},1609)")
    links = {
        v["permit"]: k for k, v in ctx[4].get("license", {}).items() if v["permit"]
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
                assigned=ctx[3].get(rep, "Another rep") if rep else None,
                linked=bool(key),
                mine=rep == ctx[1],
            )
        )
    return dict(
        stops=stops,
        truncated=len(rows) == 1000,
        route=route((lat, lon), [s for s in stops if s["mine"] or not s["linked"]]),
    )
