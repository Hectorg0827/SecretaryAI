"""Company goals: storage, validation and progress from real sales data.

A goal is stored as ``proposed`` (for example when Lola drafts it from a
conversation) and becomes ``active`` only when a person confirms it.

Progress for a sales-target goal is computed from QuickBooks invoice lines:
brand = owner/manager brand override, else the QuickBooks parent/category
hint (same rule as the sales report); state = the customer's QuickBooks
billing state. Nothing is estimated: lines without a brand, or customers
without a state, are counted and reported, never guessed.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.intelligence.net_sales import OTHER_ITEM_ID, detailed_sales
from app.intelligence.sales_report import EXCLUDED_STATUSES

log = logging.getLogger(__name__)

TABLE = "owner_goals"
CENT = Decimal("0.01")
HUNDRED = Decimal("100")
GOAL_STATUSES = ("proposed", "active", "achieved", "missed", "archived")
OPEN_STATUSES = ("proposed", "active")
MAX_BLOCKERS = 25
_STATE = re.compile(r"^[A-Z]{2}$")
_COLUMNS = (
    "id,company_id,title,description,goal_type,metric,target_value,currency,period_start,"
    "deadline,brands,states,blockers,status,created_via,created_by,confirmed_by,confirmed_at,"
    "created_at,updated_at"
)


class GoalNotFound(LookupError):
    pass


class GoalStoreUnavailable(RuntimeError):
    pass


# ─── Validation ───────────────────────────────────────────────────────────────

def _clean_list(values: list[str] | None, *, limit: int, max_len: int) -> list[str]:
    seen: list[str] = []
    for raw in values or []:
        text = " ".join(str(raw).split())[:max_len]
        if text and text.casefold() not in {s.casefold() for s in seen}:
            seen.append(text)
    if len(seen) > limit:
        raise ValueError(f"At most {limit} values allowed")
    return seen


def _clean_states(values: list[str] | None) -> list[str]:
    states = [s.upper() for s in _clean_list(values, limit=60, max_len=40)]
    bad = [s for s in states if not _STATE.fullmatch(s)]
    if bad:
        raise ValueError("States must be two-letter codes, for example NJ")
    return states


class GoalFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    goal_type: Literal["sales_target", "launch", "other"] = "other"
    metric: Optional[Literal["net_sales", "cases"]] = None
    target_value: Optional[Decimal] = Field(default=None, gt=0, max_digits=18, decimal_places=2)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    period_start: Optional[date] = None
    deadline: Optional[date] = None
    brands: list[str] = Field(default_factory=list)
    states: list[str] = Field(default_factory=list)

    @field_validator("brands")
    @classmethod
    def _brands(cls, value: list[str]) -> list[str]:
        return _clean_list(value, limit=20, max_len=80)

    @field_validator("states")
    @classmethod
    def _states(cls, value: list[str]) -> list[str]:
        return _clean_states(value)

    @model_validator(mode="after")
    def _consistent(self) -> "GoalFields":
        if (self.metric is None) != (self.target_value is None):
            raise ValueError("A target needs both a metric and a target value")
        if self.period_start and self.deadline and self.deadline < self.period_start:
            raise ValueError("The deadline must be on or after the start date")
        if self.goal_type == "sales_target" and self.metric is None:
            raise ValueError("A sales target needs a metric and a target value")
        return self


class GoalCreate(GoalFields):
    pass


class GoalUpdate(BaseModel):
    """Partial update; any field left out is unchanged."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    deadline: Optional[date] = None
    period_start: Optional[date] = None
    target_value: Optional[Decimal] = Field(default=None, gt=0, max_digits=18, decimal_places=2)
    brands: Optional[list[str]] = None
    states: Optional[list[str]] = None
    status: Optional[Literal["active", "achieved", "missed", "archived"]] = None

    @field_validator("brands")
    @classmethod
    def _brands(cls, value):
        return None if value is None else _clean_list(value, limit=20, max_len=80)

    @field_validator("states")
    @classmethod
    def _states(cls, value):
        return None if value is None else _clean_states(value)


class BlockerIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=300)


# ─── Storage (every query filtered by company_id) ─────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rows(result) -> list[dict]:
    data = getattr(result, "data", None)
    if not isinstance(data, list):
        raise GoalStoreUnavailable("Goal storage returned no result")
    return [r for r in data if isinstance(r, dict)]


def _serialize_fields(fields: dict) -> dict:
    out = {}
    for key, value in fields.items():
        if isinstance(value, Decimal):
            out[key] = str(value)
        elif isinstance(value, date):
            out[key] = value.isoformat()
        else:
            out[key] = value
    return out


def list_goals(db, company_id: str, *, include_archived: bool = False) -> list[dict]:
    try:
        query = db.table(TABLE).select(_COLUMNS).eq("company_id", company_id)
        if not include_archived:
            query = query.in_("status", ["proposed", "active", "achieved", "missed"])
        rows = _rows(query.order("created_at", desc=True).limit(200).execute())
    except GoalStoreUnavailable:
        raise
    except Exception as exc:
        log.warning("Goal storage unavailable")
        raise GoalStoreUnavailable("Goal storage unavailable") from exc
    return [r for r in rows if r.get("company_id") == company_id]


def get_goal(db, company_id: str, goal_id: str) -> dict:
    try:
        rows = _rows(
            db.table(TABLE).select(_COLUMNS).eq("company_id", company_id).eq("id", goal_id)
            .limit(1).execute()
        )
    except GoalStoreUnavailable:
        raise
    except Exception as exc:
        raise GoalStoreUnavailable("Goal storage unavailable") from exc
    if not rows or rows[0].get("company_id") != company_id:
        raise GoalNotFound(goal_id)
    return rows[0]


def create_goal(db, company_id: str, user_id: str | None, body: GoalCreate, *,
                created_via: str = "web", confirm: bool = False) -> dict:
    """Insert a goal. Web forms confirm at once; chat proposals do not."""
    now = _now()
    record = {
        **_serialize_fields(body.model_dump()),
        "company_id": company_id,
        "created_by": user_id,
        "created_via": created_via,
        "blockers": [],
        "status": "active" if confirm else "proposed",
        "confirmed_by": user_id if confirm else None,
        "confirmed_at": now if confirm else None,
        "created_at": now,
        "updated_at": now,
    }
    try:
        rows = _rows(db.table(TABLE).insert(record).execute())
    except GoalStoreUnavailable:
        raise
    except Exception as exc:
        raise GoalStoreUnavailable("Goal could not be saved") from exc
    if len(rows) != 1 or rows[0].get("company_id") != company_id:
        raise GoalStoreUnavailable("Goal save not confirmed")
    return rows[0]


def _update(db, company_id: str, goal_id: str, changes: dict) -> dict:
    changes = {**changes, "updated_at": _now()}
    try:
        rows = _rows(
            db.table(TABLE).update(changes).eq("company_id", company_id).eq("id", goal_id).execute()
        )
    except GoalStoreUnavailable:
        raise
    except Exception as exc:
        raise GoalStoreUnavailable("Goal could not be updated") from exc
    if len(rows) != 1 or rows[0].get("company_id") != company_id:
        raise GoalNotFound(goal_id)
    from app.leadership.assignments import wake
    wake(db, company_id, "goal", goal_id)
    return rows[0]


def update_goal(db, company_id: str, goal_id: str, body: GoalUpdate) -> dict:
    current = get_goal(db, company_id, goal_id)
    changes = _serialize_fields(body.model_dump(exclude_unset=True))
    if not changes:
        return current
    if changes.get("status") and current.get("status") == "proposed" and changes["status"] != "archived":
        raise ValueError("Confirm a proposed goal before changing its status")
    start = changes.get("period_start", current.get("period_start"))
    end = changes.get("deadline", current.get("deadline"))
    if start and end and str(end) < str(start):
        raise ValueError("The deadline must be on or after the start date")
    if "target_value" in changes and not current.get("metric"):
        raise ValueError("This goal has no metric; create a sales target goal instead")
    return _update(db, company_id, goal_id, changes)


def confirm_goal(db, company_id: str, goal_id: str, user_id: str | None) -> dict:
    current = get_goal(db, company_id, goal_id)
    if current.get("status") != "proposed":
        raise ValueError("Only a proposed goal can be confirmed")
    now = _now()
    return _update(db, company_id, goal_id,
                   {"status": "active", "confirmed_by": user_id, "confirmed_at": now})


def add_blocker(db, company_id: str, goal_id: str, text: str, user_id: str | None) -> dict:
    current = get_goal(db, company_id, goal_id)
    blockers = list(current.get("blockers") or [])
    if len(blockers) >= MAX_BLOCKERS:
        raise ValueError(f"At most {MAX_BLOCKERS} blockers per goal")
    blockers.append({"text": text, "added_at": _now(), "added_by": user_id, "resolved": False})
    return _update(db, company_id, goal_id, {"blockers": blockers})


def resolve_blocker(db, company_id: str, goal_id: str, index: int) -> dict:
    current = get_goal(db, company_id, goal_id)
    blockers = list(current.get("blockers") or [])
    if not 0 <= index < len(blockers) or not isinstance(blockers[index], dict):
        raise ValueError("Blocker not found")
    blockers[index] = {**blockers[index], "resolved": True, "resolved_at": _now()}
    return _update(db, company_id, goal_id, {"blockers": blockers})


# ─── Progress from real sales data ────────────────────────────────────────────

def _dec(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def _field(row: Any, name: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def goal_window(goal: dict, today: date) -> tuple[date, date]:
    """[start, end] of the measured period; end never passes today."""
    deadline = _as_date(goal.get("deadline"))
    start = _as_date(goal.get("period_start"))
    if start is None:
        anchor = deadline or today
        start = date(anchor.year, 1, 1)
    end = min(deadline, today) if deadline else today
    return start, end


@dataclass
class SalesInputs:
    """Read-only inputs shared by every goal in one progress run."""
    invoices: list
    items: dict[str, dict]
    brand_overrides: dict[str, str | None]
    customer_states: dict[str, str | None]
    as_of: str
    source: str = "quickbooks"
    errors: list[str] = field(default_factory=list)
    # Earliest invoice date that was read; None means the full window was read.
    loaded_start: Optional[date] = None


def product_brand(item_id: str, items: dict[str, dict], overrides: dict[str, str | None]) -> str:
    override = overrides.get(item_id)
    if override:
        return str(override)
    info = items.get(item_id) or {}
    return str(info.get("brand") or "")


def compute_goal_progress(goal: dict, inputs: SalesInputs | None, *, today: date) -> dict:
    """Progress for one goal. Launch/other goals report first sale if linked."""
    start, end = goal_window(goal, today)
    deadline = _as_date(goal.get("deadline"))
    base = {
        "goal_id": goal.get("id"),
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "deadline": deadline.isoformat() if deadline else None,
        "days_left": (deadline - today).days if deadline else None,
        "open_blockers": sum(
            1 for b in goal.get("blockers") or [] if isinstance(b, dict) and not b.get("resolved")
        ),
    }
    if start > today:
        return {**base, "state": "scheduled", "window": {"start": start.isoformat(), "end": None},
                "explanation": "Measurement begins on the scheduled start date."}
    if inputs is None:
        return {**base, "state": "unavailable",
                "explanation": "Sales data could not be read; progress is not shown rather than guessed."}
    if inputs.loaded_start is not None and start < inputs.loaded_start:
        return {**base, "state": "unavailable",
                "explanation": (f"This goal's period starts before {inputs.loaded_start.isoformat()}, the "
                                "earliest sales Lion BI reads for goals; progress is not shown rather "
                                "than understated.")}

    brands = {b.casefold() for b in goal.get("brands") or []}
    states = {s.upper() for s in goal.get("states") or []}
    total_sales = Decimal("0")
    total_cases = Decimal("0")
    first_sale: date | None = None
    quality = {"invoices_used": 0, "lines_without_brand": 0, "customers_without_state": 0,
               "lines_skipped": 0}
    no_state_customers: set[str] = set()
    seen: set[str] = set()
    for invoice in inputs.invoices:
        inv_id = str(_field(invoice, "qb_id") or _field(invoice, "id") or "")
        day = _as_date(_field(invoice, "date"))
        status = str(_field(invoice, "status") or "").strip().lower()
        if not inv_id or inv_id in seen or day is None or not start <= day <= end:
            continue
        if status in EXCLUDED_STATUSES:
            continue
        seen.add(inv_id)
        customer = str(_field(invoice, "customer_id") or "")
        if states:
            cust_state = (inputs.customer_states.get(customer) or "").strip().upper()
            if not cust_state:
                no_state_customers.add(customer)
                continue
            if cust_state not in states:
                continue
        used = False
        for line in _field(invoice, "line_items") or []:
            if not isinstance(line, dict):
                quality["lines_skipped"] += 1
                continue
            item_id = str(line.get("item_id") or "")
            if brands:
                if item_id == OTHER_ITEM_ID:
                    continue  # an invoice-wide discount or freight belongs to no brand
                brand = product_brand(item_id, inputs.items, inputs.brand_overrides) if item_id else ""
                if not brand:
                    quality["lines_without_brand"] += 1
                    continue
                if brand.casefold() not in brands:
                    continue
            amount = _dec(line.get("amount"))
            qty = _dec(line.get("quantity"))
            if amount is None:
                quality["lines_skipped"] += 1
                continue
            total_sales += amount
            if qty is not None:
                total_cases += qty
            used = True
        if used and _field(invoice, "is_order", True):
            quality["invoices_used"] += 1
            first_sale = day if first_sale is None or day < first_sale else first_sale
    quality["customers_without_state"] = len(no_state_customers)

    metric = goal.get("metric")
    target = _dec(goal.get("target_value"))
    actual = total_sales if metric == "net_sales" else total_cases
    result = {
        **base,
        "metric": metric,
        "actual": str(actual.quantize(CENT, rounding=ROUND_HALF_UP)),
        "net_sales": str(total_sales.quantize(CENT, rounding=ROUND_HALF_UP)),
        "cases": str(total_cases.normalize()) if total_cases else "0",
        "currency": goal.get("currency") or "USD",
        "first_sale_date": first_sale.isoformat() if first_sale else None,
        "source": inputs.source,
        "as_of": inputs.as_of,
        "quality": quality,
        "basis": (
            "QuickBooks invoices and sales receipts in the window, minus credit memos, refunds and "
            "discounts, before sales tax. A brand goal counts that brand's product lines, so "
            "discounts on a whole invoice are not taken off it. Brand = your brand setting, else the "
            "QuickBooks parent/category; state = the customer's QuickBooks billing state."
        ),
    }
    if metric is None or target is None:
        if goal.get("brands") or goal.get("states"):
            state = "first_sale_recorded" if first_sale else "no_sales_yet"
        else:
            state = "no_target"
        return {**result, "target": None, "percent_complete": None, "expected_percent": None,
                "state": state}

    percent = (actual / target * HUNDRED).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    expected = None
    if deadline and deadline > start:
        total_days = Decimal((deadline - start).days)
        elapsed = Decimal(max(0, min((today - start).days, (deadline - start).days)))
        expected = (elapsed / total_days * HUNDRED).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    if actual >= target:
        state = "achieved"
    elif deadline and today > deadline:
        state = "missed"
    elif expected is None:
        state = "in_progress"
    elif percent >= expected:
        state = "on_track"
    else:
        state = "behind"
    return {**result, "target": str(target), "percent_complete": str(percent),
            "expected_percent": str(expected) if expected is not None else None, "state": state}


async def load_sales_inputs(adapter, db, company_id: str, *, start: date, end: date) -> SalesInputs:
    """Read invoices, items, brand overrides and customer states (read-only)."""
    inputs = await adapter.get_sales_report_inputs(current=(start, end), prior=(start, start))
    customers = await adapter.get_all_customers()
    states = {
        str(_field(c, "qb_id") or _field(c, "id") or ""): _field(c, "state")
        for c in customers or []
    }
    overrides: dict[str, str | None] = {}
    try:
        rows = (db.table("product_brand_overrides").select("item_id,brand")
                .eq("company_id", company_id).execute().data)
        overrides = {str(r["item_id"]): r.get("brand") for r in rows or [] if isinstance(r, dict)}
    except Exception:
        log.warning("Brand overrides unavailable for goal progress")
    return SalesInputs(
        invoices=detailed_sales(inputs["current_invoices"], inputs["current_receipts"],
                                inputs["current_credits"]),
        items=dict(inputs.get("items") or {}),
        brand_overrides=overrides,
        customer_states=states,
        as_of=datetime.now(timezone.utc).isoformat(),
    )


async def progress_for_goals(goals: list[dict], *, adapter, db, company_id: str,
                             today: date) -> list[dict]:
    """One data read for every open goal; an outage marks each as unavailable."""
    measurable = [g for g in goals if g.get("status") in ("active", "proposed", "achieved", "missed")]
    if not measurable:
        return []
    windows = [goal_window(g, today) for g in measurable]
    windows = [(start, end) for start, end in windows if start <= today]
    if not windows:
        return [compute_goal_progress(g, None, today=today) for g in measurable]
    earliest = date(today.year - 2, 1, 1)
    start = max(min(w[0] for w in windows), earliest)
    end = max(w[1] for w in windows)
    inputs: SalesInputs | None
    try:
        inputs = await load_sales_inputs(adapter, db, company_id, start=start, end=end)
        inputs.loaded_start = start if start > min(w[0] for w in windows) else None
    except Exception:
        log.warning("Goal progress source unavailable")
        inputs = None
    return [compute_goal_progress(g, inputs, today=today) for g in measurable]


# ─── Tag alerts with related goals ────────────────────────────────────────────

def related_goals(text: str, goals: Iterable[dict]) -> list[dict]:
    """Open goals whose linked brand or state appears in an alert's text."""
    haystack = f" {text.casefold()} "
    upper_tokens = set(re.findall(r"\b[A-Z]{2}\b", text or ""))
    found = []
    for goal in goals:
        if goal.get("status") not in OPEN_STATUSES:
            continue
        brand_hit = any(b and b.casefold() in haystack for b in goal.get("brands") or [])
        state_hit = any(s in upper_tokens for s in goal.get("states") or [])
        if brand_hit or state_hit:
            found.append({"goal_id": goal.get("id"), "title": goal.get("title")})
    return found


def tag_lines_with_goals(lines: list[str], goals: list[dict]) -> list[str]:
    tagged = []
    for line in lines:
        hits = related_goals(line, goals)
        if hits:
            line = f"{line} [Related goal: {'; '.join(str(h['title']) for h in hits)}]"
        tagged.append(line)
    return tagged


def goals_progress_text(goals: list[dict], progress: list[dict]) -> str:
    """Plain lines for reports and briefings, built only from computed figures."""
    by_id = {p.get("goal_id"): p for p in progress}
    lines = []
    for goal in goals:
        if goal.get("status") != "active":
            continue
        p = by_id.get(goal.get("id")) or {}
        state = p.get("state", "unavailable")
        desc = f"- {goal.get('title')}: {state.replace('_', ' ')}"
        if p.get("percent_complete") is not None:
            desc += (f" ({p['percent_complete']}% of {p.get('target')} {p.get('metric')}, "
                     f"expected {p.get('expected_percent') or 'n/a'}% by now)")
        if p.get("deadline"):
            desc += f"; deadline {p['deadline']}"
        if p.get("open_blockers"):
            desc += f"; {p['open_blockers']} open blocker(s)"
        lines.append(desc)
    if not lines:
        return ""
    return "Company goals (from QuickBooks sales; not GL-reconciled):\n" + "\n".join(lines)
