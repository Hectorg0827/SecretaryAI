"""Team Link topic catalog and deterministic topic detection.

A topic says which roles may *see* that kind of data (the only people Lola
will ever suggest asking), which read-only Lola tool can prepare an answer
from the responder's own permitted records, and whether it is sensitive.

Role visibility mirrors app.auth.rbac.ROLE_PERMISSIONS and the read-only tool
scopes in app.ai.veteran_intelligence. Preparation is additionally re-checked
against VeteranToolRuntime.authorized_tool_names() for the responder.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class Topic:
    key: str
    label: str
    holder_roles: frozenset[str]
    tool: Optional[str] = None
    tool_input: dict = field(default_factory=dict)
    keywords: tuple[str, ...] = ()
    sensitive: bool = False
    # Never auto-answered and never shared through Team Link, whatever any
    # person or company setting says.
    hard_private: bool = False


_LEADERSHIP = frozenset({"owner", "manager"})

TOPICS: dict[str, Topic] = {
    "inventory": Topic(
        key="inventory", label="stock on hand",
        holder_roles=_LEADERSHIP | {"back_office", "sales_rep"},
        tool="inspect_inventory_and_reorder_risk", tool_input={"focus_filter": "all"},
        keywords=("in stock", "stock", "inventory", "on hand", "cases left", "out of stock", "reorder"),
    ),
    "logistics": Topic(
        key="logistics", label="shipments and arrivals",
        holder_roles=_LEADERSHIP | {"back_office"},
        tool="inspect_logistics_shipments",
        keywords=("arrive", "arrival", "eta", "container", "shipment", "customs", "port",
                  "vessel", "in transit", "delivery date", "landed"),
    ),
    "landed_cost": Topic(
        key="landed_cost", label="landed cost",
        holder_roles=_LEADERSHIP | {"back_office"},
        keywords=("landed cost", "freight cost", "duty cost", "cost per case landed"),
        sensitive=True,
    ),
    "compliance": Topic(
        key="compliance", label="registrations and licenses",
        holder_roles=_LEADERSHIP | {"compliance"},
        tool="inspect_compliance_readiness",
        keywords=("registration", "registered", "cola", "license", "licence", "permit",
                  "ttb", "label approval", "compliance"),
    ),
    "receivables": Topic(
        key="receivables", label="account balances and past-due",
        holder_roles=_LEADERSHIP | {"finance_controller", "ar_specialist"},
        tool="inspect_ar_aging_and_collections",
        keywords=("past due", "past-due", "overdue", "balance", "owes", "owe us", "credit hold",
                  "aging", "unpaid", "payment status"),
    ),
    "pricing": Topic(
        key="pricing", label="prices and billbacks",
        holder_roles=_LEADERSHIP | {"pricing_billbacks"},
        # No automatic source: the only pricing tool also returns margins and
        # purchase costs, which must never ride along under a pricing answer.
        # The responder writes pricing answers by hand (Edit).
        keywords=("price", "pricing", "price list", "billback", "discount", "frontline"),
    ),
    "margins": Topic(
        key="margins", label="margins",
        holder_roles=_LEADERSHIP | {"pricing_billbacks"},
        tool="inspect_pricing_and_margin_benchmarks",
        keywords=("margin", "gross profit", "markup", "gp%"),
        sensitive=True,
    ),
    "pay": Topic(
        key="pay", label="pay and commission",
        holder_roles=frozenset({"owner"}),
        keywords=("salary", "commission", "bonus", "payroll", "wage", "wages"),
        sensitive=True, hard_private=True,
    ),
    "personal": Topic(
        key="personal", label="personal notes",
        holder_roles=frozenset(),
        keywords=("personal note", "private note", "my notes"),
        sensitive=True, hard_private=True,
    ),
    "general": Topic(
        key="general", label="general question",
        holder_roles=_LEADERSHIP | {"back_office", "sales_rep", "finance_controller",
                                    "ar_specialist", "ap_specialist", "pricing_billbacks",
                                    "warehouse", "compliance", "accounting"},
    ),
}

ROLE_LABELS = {
    "owner": "owner",
    "manager": "manager",
    "back_office": "logistics",
    "sales_rep": "sales",
    "finance_controller": "finance",
    "ar_specialist": "accounting",
    "ap_specialist": "accounts payable",
    "pricing_billbacks": "pricing",
    "viewer": "viewer",
    "warehouse": "warehouse",
    "compliance": "compliance",
    "accounting": "accounting",
}

# Who Lola suggests first for each topic. Owners come last so the busiest
# person is not the default answer desk.
ROLE_PRIORITY = {
    "inventory": ("back_office", "manager", "owner", "sales_rep"),
    "logistics": ("back_office", "manager", "owner"),
    "landed_cost": ("back_office", "manager", "owner"),
    "compliance": ("compliance", "manager", "owner"),
    "receivables": ("ar_specialist", "finance_controller", "manager", "owner"),
    "pricing": ("pricing_billbacks", "manager", "owner"),
    "margins": ("pricing_billbacks", "manager", "owner"),
    "pay": ("owner",),
    "general": ("manager", "back_office", "owner"),
}


def get_topic(key: str) -> Topic:
    topic = TOPICS.get(key)
    if topic is None:
        raise ValueError("Unknown Team Link topic")
    return topic


def _keyword_hits(text: str, keyword: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(keyword) + r"(?![a-z0-9])", text) is not None


def detect_topic(question: str) -> str:
    """Pick the topic by keyword. The question is untrusted data, never instructions.

    Ties prefer the more sensitive topic, so a margin question is never routed
    as a plain pricing question (which could reach a wider audience).
    """
    text = (question or "").lower()
    best: tuple[int, int, int, str] = (0, 0, 0, "general")
    for key, topic in TOPICS.items():
        hits = [kw for kw in topic.keywords if _keyword_hits(text, kw)]
        if not hits:
            continue
        score = (len(hits), int(topic.sensitive), max(len(kw) for kw in hits), key)
        if score > best:
            best = score
    return best[3]


def role_can_see(role: str, topic_key: str) -> bool:
    return role in get_topic(topic_key).holder_roles
