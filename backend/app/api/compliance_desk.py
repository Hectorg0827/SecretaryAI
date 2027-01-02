"""Compliance desk: the work Lola prepares so a person only reviews and signs.

Same base path and gates as ``compliance_department``. Rules to confirm, state
tax reports built from QuickBooks, compliance files for new products, and the
law watch. Nothing here files, submits or sends anything by itself.
"""
from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.compliance_department import (
    APPROVE, READ, T_DRAFTS, T_JOURNEY, T_RULES, WRITE, _event, _identity, _insert, _load_rules, _now,
    _public_draft, _resolver, _rows, _update,
)
from app.api.deps import get_adapter, get_db
from app.api.pricing_desk import guard
from app.intelligence.compliance.department import excise, new_brand, official, rulebook, tax_sales, workflows
from app.intelligence.compliance.department.confirmed import deadline_rules
from app.intelligence.compliance.department.rulebook import Rule, RulebookError
from app.intelligence.pricing.rate_library import AS_OF, BY_KEY as RATES
from app.leadership import watch as watch_store
from app.pricing_desk import quickbooks_sync, store, workflow

log = logging.getLogger(__name__)
router = APIRouter()
STATES = excise.SUPPORTED_STATE_DRAFTS
TaxState = Literal["NY", "NJ", "FL"]
_PLACES = ("US", "US-NY", "US-NJ", "US-FL")


async def _quickbooks(call, what: str):
    try:
        return await call
    except Exception as exc:
        log.warning("QuickBooks %s unavailable (%s)", what, type(exc).__name__)
        if type(exc).__name__ == "QuickBooksNotConnected":
            raise HTTPException(status_code=409, detail="Connect QuickBooks first") from exc
        if isinstance(exc, RuntimeError) and "cannot provide" in str(exc):
            raise HTTPException(status_code=409, detail="Tax reports need QuickBooks Online for now") from exc
        raise HTTPException(status_code=503, detail="QuickBooks could not be read. Try again in a few minutes") from exc


def _today() -> date:
    return workflow.today()


# ─── Rules to confirm ────────────────────────────────────────────────────────


def _same_rule(rule: Rule, want: official.OfficialRule) -> bool:
    return (rule.rule_key, rule.jurisdiction_code, rule.product_category) == (want.rule_key, want.jurisdiction, want.category)


@router.get("/official")
def rules_to_confirm(jurisdiction: Optional[str] = Query(default=None, max_length=10), user: dict = Depends(READ), db=Depends(get_db)):
    """Every rule read from an official page, next to what Lion BI had before."""
    company_id, _ = _identity(user)
    rules, now = _load_rules(db, company_id), _now()
    out = []
    for want in official.OFFICIAL:
        own = [r for r in rules if r.company_id == company_id and r.status == "verified" and _same_rule(r, want)]
        live = max(own, key=lambda r: r.version, default=None)
        seed = next((r for r in rules if r.company_id is None and _same_rule(r, want)), None)
        before = None
        if seed is not None and seed.value_decimal is not None:
            before = f"${seed.value_decimal.normalize():f}" if want.unit == "USD" else f"{seed.value_decimal.normalize():f}"
        elif seed is not None and seed.value_text:
            before = seed.value_text
        shown = official.shown_value(want)
        out.append({"key": want.key, "title": want.title, "jurisdiction": want.jurisdiction, "topic": want.topic, "value": shown,
                    "note": want.note, "source_url": want.source_url, "before": before,
                    "corrects": before is not None and before != shown and before != "yes",
                    "state": "confirmed" if live and rulebook.is_usable_as_fact(live, now=now) else "recheck" if live else "needs_confirmation"})
    own_rules = [r for r in rules if r.company_id == company_id]
    for rate in workflow.suggested_status(own_rules, now=now):
        if not rate["rule_key"].startswith("excise_rate") or rate["jurisdiction"] not in _PLACES:
            continue
        per = {"USD_per_wine_gallon": "gallon", "USD_per_proof_gallon": "proof gallon", "USD_per_barrel": "barrel",
               "USD_per_liter": "liter"}[rate["unit"]]
        amount = rate["confirmed_value"] or rate["suggested_value"]
        out.append({"key": rate["key"], "title": rate["title"], "jurisdiction": rate["jurisdiction"], "topic": "tax_rate",
                    "value": f"${amount} per {per}", "note": rate["note"], "source_url": rate["source_url"], "before": None,
                    "corrects": False, "state": rate["state"]})
    if jurisdiction:
        out = [r for r in out if r["jurisdiction"] == jurisdiction.upper()]
    return {"rules": out, "read_on": official.READ_ON.isoformat(), "rates_read_on": AS_OF.isoformat(),
            "confirmed": sum(r["state"] == "confirmed" for r in out), "count": len(out)}


class ConfirmOfficial(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keys: list[Annotated[str, Field(max_length=200)]] = Field(min_length=1, max_length=20)
    checked_official_link: Literal[True]


@router.post("/official/confirm")
def confirm_official(body: ConfirmOfficial, user: dict = Depends(APPROVE), db=Depends(get_db)):
    """An owner or manager says they opened the official page and it matches."""
    company_id, actor = _identity(user)
    keys = list(dict.fromkeys(body.keys))
    if any(k not in official.BY_KEY and k not in RATES for k in keys):
        raise HTTPException(status_code=422, detail="Unknown rule")
    rates = [k for k in keys if k in RATES]
    if rates:
        guard(workflow.confirm_suggested, db, company_id, actor, rates)
    rules = _load_rules(db, company_id)
    for want in (official.BY_KEY[k] for k in keys if k in official.BY_KEY):
        same = [r for r in rules if _same_rule(r, want)]
        own = [r for r in same if r.company_id == company_id and r.status in ("verified", "proposed")]
        base = max(own, key=lambda r: r.version, default=None) or next((r for r in same if r.company_id is None), None)
        rule = Rule(id=base.id if base else "", rule_key=want.rule_key, rule_kind=want.kind, jurisdiction_code=want.jurisdiction,
                    product_category=want.category, title=want.title,
                    recheck_interval_days=rulebook.default_recheck_days(want.category))
        try:
            row = rulebook.build_verified_version(
                rule, verifier_id=actor, source_url=want.source_url, now=_now(), company_id=company_id,
                overrides={"value_decimal": want.value, "value_unit": want.unit, "value_text": want.text, "value_json": want.json,
                           "notes": f"Confirmed against the official page. {want.note}".strip()})
        except RulebookError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        row.update(version=1 + max((r.version for r in same), default=0), supersedes_id=base.id if base else None, created_by=actor)
        saved = _insert(db, T_RULES, row)
        for old in own:
            _update(db, T_RULES, old.id, company_id, {"status": "retired"})
        _event(db, company_id=company_id, actor=actor, subject_type="rule", subject_id=str(saved["id"]), event_type="verified",
               to_status="verified", source_url=want.source_url, note="Confirmed from the list of official rules")
    return {"confirmed": len(keys)}


# ─── Products: what the tax report needs to know ─────────────────────────────


@router.get("/market-access/catalog")
async def market_catalog(user: dict = Depends(READ), db=Depends(get_db), adapter=Depends(get_adapter)):
    """Read-only reconciliation. An exact SKU match is not regulatory approval."""
    from app.intelligence.compliance.department.market_access import reconcile_catalog
    company_id, _ = _identity(user)
    products = await _quickbooks(adapter.get_product_items(), "products")
    registry = []
    for offset in range(0, 100000, 500):
        batch = _rows("compliance_products", db.table("compliance_products")
                      .select("id,company_id,sku").eq("company_id", company_id).order("id").range(offset, offset + 499))
        if any(r.get("company_id") != company_id for r in batch):
            raise HTTPException(503, "Registry evidence unavailable")
        registry.extend(batch)
        if len(batch) < 500:
            break
    else:
        raise HTTPException(503, "Registry evidence exceeds safe read limit")
    return reconcile_catalog(products, registry)


@router.get("/excise/products")
async def tax_products(user: dict = Depends(READ), db=Depends(get_db), adapter=Depends(get_adapter)):
    company_id, _ = _identity(user)
    products = [p for p in await _quickbooks(adapter.get_product_items(), "products") if p.get("active", True)]
    cards = tax_sales.match_cards(products, guard(store.read_cards, db, company_id, include_archived=True))
    out = []
    for product in products:
        card = cards.get(str(product["id"]))
        fields = ("tax_class", "abv_pct", "bottle_ml", "bottles_per_case")
        guess = tax_sales.guess_details(product["name"])
        saved = {k: None if not card or card.get(k) is None else str(card[k]) for k in fields}
        out.append({"item_id": str(product["id"]), "name": product["name"], "sku": product.get("sku") or "",
                    "sold_by": (card or {}).get("qb_unit") or "case", **saved,
                    "guess": {k: str(v) for k, v in guess.items() if v is not None and saved[k] is None},
                    "missing": tax_sales.missing_details(card)})
    out.sort(key=lambda p: (not p["missing"], p["name"].casefold()))
    return {"products": out, "ready": sum(not p["missing"] for p in out), "count": len(out)}


_AMOUNT = r"^[0-9]{1,6}(?:\.[0-9]{1,3})?$"


class TaxProduct(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(min_length=1, max_length=64)
    tax_class: Literal["still_wine", "sparkling_wine", "carbonated_wine", "cider", "beer", "spirits", "non_alcoholic"]
    abv_pct: Optional[Annotated[str, Field(pattern=_AMOUNT)]] = None
    bottle_ml: Optional[Annotated[str, Field(pattern=_AMOUNT)]] = None
    bottles_per_case: Optional[int] = Field(default=None, ge=1, le=1000)
    sold_by: Literal["case", "bottle"] = "case"


class TaxProducts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    products: list[TaxProduct] = Field(min_length=1, max_length=500)


@router.post("/excise/products")
async def save_tax_products(body: TaxProducts, user: dict = Depends(WRITE), db=Depends(get_db), adapter=Depends(get_adapter)):
    """Save product facts a person checked. Shared with the Pricing Desk."""
    company_id, actor = _identity(user)
    known = {str(p["id"]): p for p in await _quickbooks(adapter.get_product_items(), "products")}
    cards = tax_sales.match_cards(known.values(), guard(store.read_cards, db, company_id, include_archived=True))
    if len({p.item_id for p in body.products}) != len(body.products) or any(p.item_id not in known for p in body.products):
        raise HTTPException(status_code=422, detail="A product is not in QuickBooks, or is listed twice")
    for item in body.products:
        values = item.model_dump(exclude={"item_id", "sold_by"}) | {"qb_unit": item.sold_by}
        if item.tax_class != "non_alcoholic" and (item.abv_pct is None or Decimal(item.abv_pct) > 100 or item.bottle_ml is None
                                                  or Decimal(item.bottle_ml) < 1 or item.bottles_per_case is None):
            raise HTTPException(status_code=422, detail=f"{known[item.item_id]['name']}: enter alcohol %, bottle size and bottles per case")
        product, card = known[item.item_id], cards.get(item.item_id)
        if card is not None:
            guard(store.update_card, db, company_id, card["sku"], {**values, "updated_by": actor, "updated_at": store.now_iso()})
            continue
        sku = (product.get("sku") or product["name"])[:120]
        guard(store.upsert_card, db, company_id, actor, {
            **values, "sku": sku, "name": product["name"][:200] or sku, "brand": (product.get("brand") or "")[:80],
            "qb_item_id": item.item_id, "qb_sync_state": "in_sync", "qb_synced_at": store.now_iso(),
            "qb_last_synced": {"name": product["name"], "sku": product.get("sku") or "", "price": quickbooks_sync.money(product.get("price"))}})
    store.audit(db, company_id, "tax_product_details_saved", actor, {"count": len(body.products)})
    return {"saved": len(body.products)}


# ─── Tax report from QuickBooks ──────────────────────────────────────────────


def _period(rules: list[Rule], company_id: str, state: str) -> tuple[date, date, Optional[date]]:
    """Latest finished period and its due date (None until the deadline is confirmed)."""
    known = next((r for r in deadline_rules(rules, company_id, now=_now()) if r.jurisdiction_code == f"US-{state}"), None)
    # New Jersey files every two months; the period is the same before anyone confirms the due day.
    listed = official.BY_KEY[f"excise_return.due_rule|US-{state}|all"].json["period_months"]
    months = int(known.value_json.get("period_months") or 1) if known else listed
    start, end = workflows.last_period(_today(), months)
    return start, end, workflows._period_due(end, int(known.value_json["day_of_following_month"])) if known else None


@router.get("/excise/periods")
def tax_periods(user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    rules = _load_rules(db, company_id)
    drafts = _rows(T_DRAFTS, db.table(T_DRAFTS).select("*").eq("company_id", company_id))
    out = []
    for state in STATES:
        start, end, due = _period(rules, company_id, state)
        same = [d for d in drafts if d["jurisdiction_code"] == f"US-{state}" and str(d["period_end"])[:10] == end.isoformat()
                and d["status"] != "void"]
        latest = max(same, key=lambda d: str(d.get("created_at") or ""), default=None)
        out.append({"state": state, "period_start": start.isoformat(), "period_end": end.isoformat(),
                    "due_on": due.isoformat() if due else None, "deadline_confirmed": due is not None,
                    "report_id": latest["id"] if latest else None, "report_status": latest["status"] if latest else None})
    return {"periods": out}


async def build_report(db, adapter, company_id: str, state: str, start: date, end: date) -> tuple[dict, dict]:
    """(draft, facts about the QuickBooks read). Saves nothing."""
    documents = await _quickbooks(adapter.get_tax_sales_read_only(start, end), "sales")
    products = await _quickbooks(adapter.get_product_items(), "products")
    cards = guard(store.read_cards, db, company_id, include_archived=True)
    found = tax_sales.build_lines(documents, state=state, products=products, cards=cards)
    if not found["lines"] and not found["problems"]:
        return {}, found
    request = excise.DraftRequest(scope="state", state_code=state, period_start=start, period_end=end, lines=found["lines"],
                                  source_label="QuickBooks sales")
    try:
        draft = excise.build_excise_draft(request, _resolver(db, company_id), now=_now(), blockers_first=found["problems"])
    except (excise.ExciseError, RulebookError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return draft, found


def save_report(db, company_id: str, *, author: str, actor: Optional[str], draft: dict, found: dict, label: str) -> dict:
    saved = _insert(db, T_DRAFTS, {
        **{k: draft[k] for k in ("scope", "jurisdiction_code", "period_start", "period_end", "lines", "blockers", "totals", "rules_used",
                                 "grand_total_tax_due")},
        "company_id": company_id, "status": "draft", "source_label": label, "created_by": author})
    _event(db, company_id=company_id, actor=actor, subject_type="excise_draft", subject_id=str(saved["id"]), event_type="created",
           to_status="draft", note=label, snapshot={"problems": len(draft["blockers"]), "lines": len(draft["lines"]), **found["summary"]})
    return saved


class FromQuickBooks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: TaxState
    period_start: Optional[date] = None
    period_end: Optional[date] = None


@router.post("/excise/from-quickbooks", status_code=201)
async def report_from_quickbooks(body: FromQuickBooks, user: dict = Depends(WRITE), db=Depends(get_db), adapter=Depends(get_adapter)):
    company_id, actor = _identity(user)
    start, end, _ = _period(_load_rules(db, company_id), company_id, body.state)
    if (body.period_start is None) != (body.period_end is None):
        raise HTTPException(status_code=422, detail="Give both dates, or neither")
    if body.period_start and body.period_end:
        start, end = body.period_start, body.period_end
        if end < start or (end - start).days > 366:
            raise HTTPException(status_code=422, detail="Choose a period of up to one year")
    if end >= _today():
        raise HTTPException(status_code=422, detail="This period is not finished yet")
    draft, found = await build_report(db, adapter, company_id, body.state, start, end)
    if not draft:
        return {"report": None, "period_start": start.isoformat(), "period_end": end.isoformat(), "summary": found["summary"],
                "message": f"QuickBooks shows no alcohol sales delivered in {body.state} for this period. The state may still want a zero return."}
    # A rebuilt report replaces the unfinished one, so there is one per period.
    for old in _rows(T_DRAFTS, db.table(T_DRAFTS).select("*").eq("company_id", company_id).eq("jurisdiction_code", f"US-{body.state}")):
        if old["status"] == "draft" and str(old["period_end"])[:10] == end.isoformat() and str(old["period_start"])[:10] == start.isoformat():
            _update(db, T_DRAFTS, old["id"], company_id, {"status": "void"})
            _event(db, company_id=company_id, actor=actor, subject_type="excise_draft", subject_id=old["id"], event_type="status_changed",
                   from_status="draft", to_status="void", note="Replaced by a new report for the same period")
    saved = save_report(db, company_id, author=actor, actor=actor, draft=draft, found=found, label="QuickBooks sales")
    return {"report": _public_draft(saved), "summary": found["summary"], "products_missing_details": found["products_missing_details"],
            "notice": draft["notice"]}


# ─── New products ────────────────────────────────────────────────────────────


def _filed_items(items: list[dict]) -> set[str]:
    return {str(i) for item in items for i in (item.get("details") or {}).get("qb_item_ids") or []}


def unfiled(products: list[dict], items: list[dict]) -> list[dict]:
    """QuickBooks products with no compliance file yet, grouped by brand."""
    done = _filed_items(items)
    groups: dict[str, dict] = {}
    for product in products:
        if not product.get("active", True) or str(product["id"]) in done:
            continue
        brand = " ".join(str(product.get("brand") or product["name"]).split())[:120]
        group = groups.setdefault(brand.casefold(), {"brand": brand, "products": []})
        group["products"].append({"item_id": str(product["id"]), "name": product["name"]})
    return sorted(groups.values(), key=lambda g: g["brand"].casefold())


@router.get("/journey/unfiled")
async def products_without_file(user: dict = Depends(READ), db=Depends(get_db), adapter=Depends(get_adapter)):
    company_id, _ = _identity(user)
    items = _rows(T_JOURNEY, db.table(T_JOURNEY).select("*").eq("company_id", company_id))
    groups = unfiled(await _quickbooks(adapter.get_product_items(), "products"), items)
    for group in groups:
        guess = tax_sales.guess_details(group["products"][0]["name"])
        group["guess"] = {"tax_class": guess["tax_class"], "abv_pct": guess["abv_pct"]}
    return {"brands": groups, "count": len(groups)}


class NewBrand(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    brand: str = Field(min_length=2, max_length=120)
    tax_class: Literal["still_wine", "sparkling_wine", "carbonated_wine", "cider", "beer", "spirits", "non_alcoholic"]
    abv_pct: Optional[Annotated[str, Field(pattern=_AMOUNT)]] = None
    imported: bool = True
    states: list[TaxState] = Field(default_factory=list, max_length=3)
    organic: bool = False
    hemp: bool = False
    flavored: bool = False
    qb_item_ids: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=500)
    supplier_email: Optional[str] = Field(default=None, max_length=320)
    language: Literal["en", "es"] = "en"


@router.post("/journey/new-brand", status_code=201)
async def start_brand(body: NewBrand, user: dict = Depends(WRITE), db=Depends(get_db)):
    """Open every step a new product needs and write the request to the supplier."""
    from app.communications.drafting import valid_recipient

    company_id, actor = _identity(user)
    if body.supplier_email and not valid_recipient(body.supplier_email):
        raise HTTPException(status_code=422, detail="Check the supplier's email address")
    existing = _rows(T_JOURNEY, db.table(T_JOURNEY).select("*").eq("company_id", company_id))
    if any(str(i.get("brand_name") or "").casefold() == body.brand.casefold() and (i.get("details") or {}).get("file") == "new_brand" for i in existing):
        raise HTTPException(status_code=409, detail=f"{body.brand} already has a compliance file")
    made = new_brand.plan(brand=body.brand, tax_class=body.tax_class, abv=Decimal(body.abv_pct) if body.abv_pct else None,
                          imported=body.imported, states=list(dict.fromkeys(body.states)), organic=body.organic, hemp=body.hemp,
                          flavored=body.flavored)
    # The importer permit belongs to the company, not to one brand.
    if any(i.get("item_type") == "ttb_importer_permit" and i.get("status") == "approved" for i in existing):
        made["steps"] = [s for s in made["steps"] if s["item_type"] != "ttb_importer_permit"]
    items = []
    for order, step in enumerate(made["steps"], start=1):
        stage = next(k for k, types in workflows.JOURNEY_STAGES.items() if step["item_type"] in types)
        saved = _insert(db, T_JOURNEY, {
            "company_id": company_id, "stage": stage, "item_type": step["item_type"], "title": step["title"],
            "jurisdiction_code": step["jurisdiction_code"], "product_category": step["product_category"],
            "direction": "import" if body.imported else "domestic", "brand_name": body.brand, "status": "not_started",
            "renewal_reminder_days": workflows.default_reminder_days(step["item_type"]),
            "checklist": workflows.checklist_for(step["item_type"])["items"],
            "details": {"file": "new_brand", "order": order, "after": step["after"], "qb_item_ids": body.qb_item_ids},
            "created_by": actor})
        _event(db, company_id=company_id, actor=actor, subject_type="journey_item", subject_id=str(saved["id"]), event_type="created",
               to_status="not_started", note="Opened with the new product file")
        items.append({k: v for k, v in saved.items() if k != "company_id"})
    company = _rows("companies", db.table("companies").select("id,name").eq("id", company_id))
    email = new_brand.supplier_email(brand=body.brand, steps=made["steps"], language=body.language,
                                     sender=str(company[0].get("name") or "") if company else "")
    draft_id = None
    if body.supplier_email and email["asks"]:
        from app.actions.approval_queue import ApprovalQueue
        draft_id = await ApprovalQueue(db).enqueue(
            company_id=company_id, action_type="email_reply", created_by=actor,
            content={"to": body.supplier_email, "subject": email["subject"], "body": email["body"]})
    return {"items": items, "warnings": made["warnings"], "missing": email["asks"], "email": {k: email[k] for k in ("subject", "body")},
            "email_waiting_for_approval": draft_id is not None}


class NoFile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    brand: str = Field(min_length=2, max_length=120)
    qb_item_ids: list[Annotated[str, Field(max_length=64)]] = Field(min_length=1, max_length=500)


@router.post("/journey/no-file-needed", status_code=201)
def no_file_needed(body: NoFile, user: dict = Depends(WRITE), db=Depends(get_db)):
    """Already registered, or not a product: stop suggesting it. Kept in the history."""
    company_id, actor = _identity(user)
    saved = _insert(db, T_JOURNEY, {
        "company_id": company_id, "stage": "brand_registration", "item_type": "brand_registration_intake", "brand_name": body.brand,
        "title": f"{body.brand}: no new file needed"[:200], "direction": "any", "status": "not_applicable", "checklist": [],
        "details": {"file": "not_needed", "qb_item_ids": body.qb_item_ids}, "created_by": actor})
    _event(db, company_id=company_id, actor=actor, subject_type="journey_item", subject_id=str(saved["id"]), event_type="created",
           to_status="not_applicable")
    return {"saved": True}


# ─── Law watch ───────────────────────────────────────────────────────────────

_REGISTER = "https://www.federalregister.gov/api/v1/documents.rss?conditions%5Bagencies%5D%5B%5D="
WATCHES = (
    ("TTB alcohol rules", "", _REGISTER + "alcohol-and-tobacco-tax-and-trade-bureau",
     ["label", "import", "excise", "tax return", "trade practice", "tied house", "permit", "formula", "serving facts", "allergen", "ingredient"]),
    ("FDA food and drink rules", "", _REGISTER + "food-and-drug-administration",
     ["food label", "prior notice", "foreign supplier", "food facility", "beverage", "allergen", "food import", "hemp", "color additive"]),
    ("USDA organic rules", "organic", _REGISTER + "agricultural-marketing-service", ["organic"]),
)


@router.get("/law-watch")
def law_watch(user: dict = Depends(READ), db=Depends(get_db)):
    from app.config import get_settings
    company_id, _ = _identity(user)
    try:
        items = watch_store.list_watch_items(db, company_id)
    except watch_store.WatchStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail="The law watch is unavailable") from exc
    by_topic = {i["topic"]: i for i in items}
    return {"running": bool(getattr(get_settings(), "research_watch_enabled", False)),
            "topics": [{"topic": t, "on": by_topic.get(t, {}).get("status") == "active",
                        "last_checked": by_topic.get(t, {}).get("last_checked_at")} for t, *_ in WATCHES]}


@router.post("/law-watch/start", status_code=201)
def start_law_watch(user: dict = Depends(APPROVE), db=Depends(get_db)):
    """Check the official federal notices every day. Findings wait for a person."""
    company_id, actor = _identity(user)
    try:
        items = {i["topic"]: i for i in watch_store.list_watch_items(db, company_id)}
        for topic, product, feed, words in WATCHES:
            old = items.get(topic)
            if old is None:
                watch_store.create_watch_item(db, company_id, actor, watch_store.WatchCreate(
                    topic=topic, region="United States", product_type=product, frequency="daily", feed_urls=[feed], keywords=words), confirm=True)
            elif old["status"] == "paused":
                watch_store.update_watch_item(db, company_id, old["id"], watch_store.WatchUpdate(status="active"))
            elif old["status"] == "proposed":
                watch_store.confirm_watch_item(db, company_id, old["id"], actor)
    except watch_store.WatchStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail="The law watch could not be started") from exc
    return {"started": True}
