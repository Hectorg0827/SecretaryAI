"""Turn a plain-words feature request into a structured spec + proposed recipe.

Deterministic template matching (no model call): the result is always
re-validated by the DSL, so even a future LLM-written recipe cannot escape
the safe subset. Requests that match no template get a spec marked
``needs_human_design`` and no recipe — Lola never writes or deploys code.
"""
from __future__ import annotations

import re

from app.feature_builder.dsl import validate_recipe

_TEMPLATES = [
    {
        "key": "low_stock",
        "match": re.compile(r"\b(low|running out|out of stock|reorder|stock(?:s)? (?:is|are) low|inventory"
                            r"|inventario|existencias|agotad[oa]s?|se (?:est[aá]n? )?acaba(?:n|ndo)?)\b", re.I),
        "goal": "Show products that are low, critical or out of stock.",
        "recipe": {
            "version": 1, "name": "Low stock watch",
            "steps": [{"id": "items", "read": "inventory",
                       "where": [{"field": "stock_status", "op": "in",
                                  "value": ["low", "critical", "out_of_stock"]}],
                       "fields": ["product_name", "sku", "total_qty", "weeks_remaining", "stock_status"],
                       "order_by": "weeks_remaining", "limit": 50}],
            "output": {"type": "summary", "title": "Low stock products", "from": "items"},
        },
    },
    {
        "key": "dormant_accounts",
        "match": re.compile(r"\b(dormant|stopped (?:ordering|buying)|haven'?t ordered|lost customers?|inactive"
                            r"|inactiv[oa]s?|dejaron de (?:comprar|pedir)|no han (?:comprado|pedido))\b", re.I),
        "goal": "List customers who have gone quiet so a rep can call them.",
        "recipe": {
            "version": 1, "name": "Dormant customers",
            "steps": [{"id": "accts", "read": "accounts",
                       "where": [{"field": "health_status", "op": "in", "value": ["dormant", "at_risk"]}],
                       "fields": ["name", "territory", "last_order_date", "health_status"],
                       "order_by": "last_order_date", "limit": 50}],
            "output": {"type": "summary", "title": "Customers going quiet", "from": "accts"},
        },
    },
    {
        "key": "balances",
        "match": re.compile(r"\b(owe|owing|balance|unpaid|overdue|collections?"
                            r"|deben?|saldos?|vencid[oa]s?|cobrar|cobranzas?)\b", re.I),
        "goal": "List customers with the largest open balances.",
        "recipe": {
            "version": 1, "name": "Largest open balances",
            "steps": [{"id": "accts", "read": "accounts",
                       "where": [{"field": "current_balance", "op": "gt", "value": 0}],
                       "fields": ["name", "current_balance", "last_order_date"],
                       "order_by": "current_balance", "descending": True, "limit": 25}],
            "output": {"type": "summary", "title": "Customers with open balances", "from": "accts"},
        },
    },
]

_SCHEDULE = [(re.compile(r"\b(every ?day|daily|each morning|every morning"
                         r"|cada d[ií]a|todos los d[ií]as|diari[oa]|cada ma[ñn]ana)\b", re.I), "daily"),
             (re.compile(r"\b(every ?week|weekly|each week|mondays?"
                         r"|cada semana|semanal|todas las semanas|cada lunes)\b", re.I), "weekly")]


def write_spec(request_text: str) -> dict:
    text = (request_text or "").strip()
    if not 5 <= len(text) <= 1000:
        raise ValueError("Describe the feature in 5 to 1000 characters")
    template = next((t for t in _TEMPLATES if t["match"].search(text)), None)
    schedule = next((s for rx, s in _SCHEDULE if rx.search(text)), "manual")
    if template is None:
        return {
            "spec": {
                "request": text,
                "status": "needs_human_design",
                "goal": None,
                "explanation": "Lola could not map this to the safe building blocks "
                               "(read inventory, customers or alerts and show or draft a "
                               "message). It has been saved for a person to design.",
            },
            "recipe": None,
        }
    recipe = dict(template["recipe"], schedule=schedule)
    if re.search(r"\b(email|send|tell|notify|message)\b", text, re.I):
        recipe["output"] = dict(recipe["output"], type="notify_owner")
    recipe = validate_recipe(recipe)
    return {
        "spec": {
            "request": text,
            "status": "proposed",
            "template": template["key"],
            "goal": template["goal"],
            "schedule": schedule,
            "reads": sorted({s["read"] for s in recipe["steps"] if "read" in s}),
            "output": recipe["output"]["type"],
            "safety": [
                "Reads your company's data only; never changes it.",
                "Runs as a preview first. It cannot run on its own until it has "
                "passed several previews and the owner approves it.",
                "Anything sent outside the company is only ever a draft for you to approve.",
                "No code is written or deployed.",
            ],
        },
        "recipe": recipe,
    }
