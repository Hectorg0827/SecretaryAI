"""Safe automation-recipe DSL for the feature builder.

A recipe can only (1) read allow-listed columns of allow-listed tables for
the caller's own company, (2) filter/sort/limit/count those rows in memory,
and (3) produce one output: an on-screen summary, a note to the owner, or a
*draft* email that a human must approve. There is no code, no SQL, no
writes, no external send and no deploy. Anything else fails validation.

Recipe shape::

    {
      "version": 1,
      "name": "Weekly dormant accounts",
      "schedule": "manual" | "daily" | "weekly",
      "steps": [
        {"id": "accts", "read": "accounts",
         "where": [{"field": "health_status", "op": "eq", "value": "dormant"}],
         "fields": ["name", "last_order_date"], "order_by": "last_order_date",
         "limit": 25},
        {"id": "n", "count": "accts"}
      ],
      "output": {"type": "summary", "title": "...", "from": "accts"}
    }
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

MAX_STEPS = 8
MAX_LIMIT = 200

READ_SOURCES: dict[str, frozenset[str]] = {
    "inventory": frozenset({
        "product_name", "sku", "qb_item_id", "warehouse_1_qty", "warehouse_2_qty",
        "total_qty", "weekly_sell_rate", "weeks_remaining", "stock_status",
        "open_po_qty", "last_updated",
    }),
    "accounts": frozenset({
        "name", "state", "territory", "avg_order_cycle_days", "avg_order_value",
        "last_order_date", "current_balance", "health_status", "health_score",
    }),
    "feed_events": frozenset({
        "event_type", "title", "priority", "created_at", "is_read", "is_dismissed",
    }),
}
OPS = frozenset({"eq", "neq", "lt", "lte", "gt", "gte", "in"})
SCHEDULES = frozenset({"manual", "daily", "weekly"})
OUTPUT_TYPES = frozenset({"summary", "notify_owner", "draft_email"})
_STEP_KINDS = ("read", "count")
_ID_OK = set("abcdefghijklmnopqrstuvwxyz0123456789_")


class RecipeError(ValueError):
    pass


def _check_id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 32 or set(value) - _ID_OK:
        raise RecipeError(f"{what} must be a short lowercase identifier")
    return value


def _scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, bool)) and (
        not isinstance(value, str) or len(value) <= 200)


def validate_recipe(recipe: Any) -> dict:
    """Return a normalized copy of the recipe or raise RecipeError."""
    if not isinstance(recipe, dict):
        raise RecipeError("Recipe must be an object")
    allowed_top = {"version", "name", "schedule", "steps", "output"}
    if set(recipe) - allowed_top:
        raise RecipeError(f"Unknown recipe keys: {sorted(set(recipe) - allowed_top)}")
    if recipe.get("version") != 1:
        raise RecipeError("Unsupported recipe version")
    name = recipe.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise RecipeError("Recipe needs a short name")
    schedule = recipe.get("schedule", "manual")
    if schedule not in SCHEDULES:
        raise RecipeError("Schedule must be manual, daily or weekly")
    steps = recipe.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise RecipeError(f"Recipe needs 1 to {MAX_STEPS} steps")

    seen: dict[str, str] = {}
    norm_steps = []
    for step in steps:
        if not isinstance(step, dict):
            raise RecipeError("Each step must be an object")
        sid = _check_id(step.get("id"), "Step id")
        if sid in seen:
            raise RecipeError(f"Duplicate step id '{sid}'")
        kinds = [k for k in _STEP_KINDS if k in step]
        if len(kinds) != 1:
            raise RecipeError(f"Step '{sid}' must do exactly one of: {', '.join(_STEP_KINDS)}")
        if kinds[0] == "read":
            extra = set(step) - {"id", "read", "where", "fields", "order_by", "descending", "limit"}
            if extra:
                raise RecipeError(f"Step '{sid}' has unknown keys {sorted(extra)}")
            source = step["read"]
            if source not in READ_SOURCES:
                raise RecipeError(f"'{source}' is not a readable source")
            cols = READ_SOURCES[source]
            fields = step.get("fields") or sorted(cols)
            if not isinstance(fields, list) or not fields or any(f not in cols for f in fields):
                raise RecipeError(f"Step '{sid}' asks for fields that are not allowed")
            where = step.get("where") or []
            if not isinstance(where, list) or len(where) > 5:
                raise RecipeError(f"Step '{sid}' has too many conditions")
            norm_where = []
            for cond in where:
                if not isinstance(cond, dict) or set(cond) != {"field", "op", "value"}:
                    raise RecipeError(f"Step '{sid}' has a malformed condition")
                if cond["field"] not in cols or cond["op"] not in OPS:
                    raise RecipeError(f"Step '{sid}' condition is not allowed")
                value = cond["value"]
                if cond["op"] == "in":
                    if not isinstance(value, list) or not value or len(value) > 20 \
                            or not all(_scalar(v) for v in value):
                        raise RecipeError(f"Step '{sid}' 'in' needs a short list")
                elif not _scalar(value):
                    raise RecipeError(f"Step '{sid}' condition value is not allowed")
                norm_where.append(dict(cond))
            order_by = step.get("order_by")
            if order_by is not None and order_by not in cols:
                raise RecipeError(f"Step '{sid}' cannot sort by '{order_by}'")
            limit = step.get("limit", 50)
            if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
                raise RecipeError(f"Step '{sid}' limit must be 1–{MAX_LIMIT}")
            norm_steps.append({"id": sid, "read": source, "where": norm_where,
                               "fields": list(fields), "order_by": order_by,
                               "descending": bool(step.get("descending", False)),
                               "limit": limit})
            seen[sid] = "rows"
        else:
            if set(step) - {"id", "count"}:
                raise RecipeError(f"Step '{sid}' has unknown keys")
            ref = step["count"]
            if seen.get(ref) != "rows":
                raise RecipeError(f"Step '{sid}' counts an unknown step '{ref}'")
            norm_steps.append({"id": sid, "count": ref})
            seen[sid] = "number"

    output = recipe.get("output")
    if not isinstance(output, dict) or output.get("type") not in OUTPUT_TYPES:
        raise RecipeError("Output must be summary, notify_owner or draft_email")
    if set(output) - {"type", "title", "from", "to"}:
        raise RecipeError("Output has unknown keys")
    if output.get("from") not in seen:
        raise RecipeError("Output must come from a step")
    title = output.get("title") or name
    if not isinstance(title, str) or len(title) > 120:
        raise RecipeError("Output title too long")
    norm_output = {"type": output["type"], "title": title, "from": output["from"]}
    if output["type"] == "draft_email":
        to = output.get("to")
        if not isinstance(to, str) or "@" not in to or len(to) > 254:
            raise RecipeError("A draft email needs a recipient address")
        norm_output["to"] = to.strip().lower()
    return {"version": 1, "name": name.strip(), "schedule": schedule,
            "steps": norm_steps, "output": norm_output}


def recipe_sha256(recipe: dict) -> str:
    canonical = json.dumps(recipe, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


# ── Execution (read-only) ───────────────────────────────────────────────────

class ReadOnlyViolation(RuntimeError):
    pass


class ReadOnlyDB:
    """Wraps a Supabase client so only ``table(...).select(...)`` reads work."""

    _ALLOWED_CHAIN = frozenset({"select", "eq", "neq", "lt", "lte", "gt", "gte",
                                "in_", "order", "limit", "execute"})

    def __init__(self, db: Any):
        self._db = db

    def table(self, name: str):
        if name not in READ_SOURCES:
            raise ReadOnlyViolation(f"table '{name}' is not readable by recipes")
        return _ReadOnlyQuery(self._db.table(name), self._ALLOWED_CHAIN)

    def __getattr__(self, item):
        raise ReadOnlyViolation(f"'{item}' is not allowed in a recipe run")


class _ReadOnlyQuery:
    def __init__(self, inner, allowed):
        self._inner, self._allowed = inner, allowed

    def __getattr__(self, item):
        if item not in self._allowed:
            raise ReadOnlyViolation(f"'{item}' is not allowed in a recipe run")
        attr = getattr(self._inner, item)
        if item == "execute":
            return attr

        def chained(*a, **k):
            return _ReadOnlyQuery(attr(*a, **k), self._allowed)
        return chained


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def execute_recipe(recipe: dict, *, db: Any, company_id: str) -> dict:
    """Run a validated recipe against read-only data. Never writes or sends."""
    recipe = validate_recipe(recipe)
    ro = ReadOnlyDB(db)
    results: dict[str, Any] = {}
    for step in recipe["steps"]:
        if "read" in step:
            query = ro.table(step["read"]).select(",".join(step["fields"])) \
                .eq("company_id", company_id)
            for cond in step["where"]:
                op = "in_" if cond["op"] == "in" else cond["op"]
                query = getattr(query, op)(cond["field"], cond["value"])
            if step["order_by"]:
                query = query.order(step["order_by"], desc=step["descending"])
            rows = query.limit(step["limit"]).execute().data
            if not isinstance(rows, list):
                raise RuntimeError("Read returned an unexpected shape")
            results[step["id"]] = [
                {k: _jsonable(v) for k, v in row.items() if k in step["fields"]}
                for row in rows[: step["limit"]] if isinstance(row, dict)
            ]
        else:
            results[step["id"]] = len(results[step["count"]])
    out = recipe["output"]
    data = results[out["from"]]
    count = data if isinstance(data, int) else len(data)
    summary = f"{out['title']}: {count} item(s)"
    proposal: dict[str, Any] = {"type": out["type"], "title": out["title"], "summary": summary}
    if out["type"] == "draft_email":
        proposal["draft"] = {"to": out["to"], "subject": out["title"],
                             "body": _render_body(out["title"], data)}
    return {"steps": results, "output": proposal}


def _render_body(title: str, data: Any) -> str:
    if isinstance(data, int):
        return f"{title}: {data}"
    lines = [title, ""]
    for row in data[:50]:
        lines.append(" - " + ", ".join(f"{k}: {v}" for k, v in row.items()))
    return "\n".join(lines)
