"""Per-role Lola home configuration and data scope.

Each role sees a home built only from the data it is allowed to read:
  sales_rep  → the accounts assigned to them (no balances)
  warehouse  → inbound purchase orders and pending receipts
  compliance → the stored compliance calendar (licence/permit expiries)
  accounting → AR/AP document counts from the finance workspace snapshot
Everyone also sees their own tasks and onboarding progress.
"""
from __future__ import annotations

from types import MappingProxyType

_HOMES = {
    "owner": {
        "title": "Company overview",
        "greeting": "Here is what needs you today across the company.",
        "sections": ("my_tasks", "team_tasks", "knowledge"),
        "data_scope": "company",
        "links": ("/", "/tasks", "/knowledge", "/onboarding"),
    },
    "manager": {
        "title": "Team overview",
        "greeting": "Here is what your team is working on.",
        "sections": ("my_tasks", "team_tasks", "knowledge"),
        "data_scope": "company",
        "links": ("/", "/tasks", "/knowledge", "/onboarding"),
    },
    "sales_rep": {
        "title": "My accounts",
        "greeting": "Your assigned accounts and your follow-ups.",
        "sections": ("my_tasks", "my_accounts", "knowledge"),
        "data_scope": "assigned_accounts",
        "links": ("/inventory", "/tasks", "/knowledge"),
    },
    "back_office": {
        "title": "Office desk",
        "greeting": "Your tasks and office templates.",
        "sections": ("my_tasks", "knowledge", "office"),
        "data_scope": "own_tasks",
        "links": ("/tasks", "/knowledge"),
    },
    "warehouse": {
        "title": "Receiving & inbound",
        "greeting": "Inbound purchase orders and receipts waiting for you.",
        "sections": ("my_tasks", "inbound", "knowledge"),
        "data_scope": "inbound_receipts",
        "links": ("/inventory", "/tasks", "/knowledge"),
    },
    "compliance": {
        "title": "Compliance calendar",
        "greeting": "Licences, permits and registrations coming due.",
        "sections": ("my_tasks", "compliance_calendar", "knowledge"),
        "data_scope": "compliance_calendar",
        "links": ("/compliance", "/tasks", "/knowledge"),
    },
    "accounting": {
        "title": "Receivables & payables",
        "greeting": "Open and overdue invoices and bills (document counts).",
        "sections": ("my_tasks", "ar_ap", "knowledge"),
        "data_scope": "ar_ap_counts",
        "links": ("/finance", "/tasks", "/knowledge"),
    },
    "finance_controller": {
        "title": "Finance desk",
        "greeting": "Your tasks and the finance figures you oversee.",
        "sections": ("my_tasks", "knowledge"),
        "data_scope": "own_tasks",
        "links": ("/finance", "/tasks", "/knowledge"),
    },
    "ar_specialist": {
        "title": "Receivables desk",
        "greeting": "Your tasks and what customers owe.",
        "sections": ("my_tasks", "knowledge"),
        "data_scope": "own_tasks",
        "links": ("/finance", "/tasks", "/knowledge"),
    },
    "ap_specialist": {
        "title": "Payables desk",
        "greeting": "Your tasks and the bills coming due.",
        "sections": ("my_tasks", "knowledge"),
        "data_scope": "own_tasks",
        "links": ("/finance", "/tasks", "/knowledge"),
    },
    "pricing_billbacks": {
        "title": "Pricing desk",
        "greeting": "Your tasks, price checks and supplier claims.",
        "sections": ("my_tasks", "knowledge"),
        "data_scope": "own_tasks",
        "links": ("/insights", "/finance", "/tasks", "/knowledge"),
    },
}
ROLE_HOMES = MappingProxyType({k: MappingProxyType(v) for k, v in _HOMES.items()})


def home_config(role: str) -> dict | None:
    """Unknown or finance-only roles get no team home (fail closed)."""
    config = ROLE_HOMES.get(role)
    return None if config is None else {"role": role, **config,
                                         "sections": list(config["sections"]),
                                         "links": list(config["links"])}


def lola_scope_note(role: str) -> str:
    """One line for Lola's grounding that states the caller's data scope."""
    config = ROLE_HOMES.get(role)
    if config is None:
        return "No team workspace data scope for this role."
    return (f"The user's role is {role}; their verified data scope is "
            f"'{config['data_scope']}'. Do not discuss company data outside it.")
