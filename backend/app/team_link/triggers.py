"""Smart triggers: Lola notices, people decide.

Every detector here is a pure function over server-verified facts. A hit is
only a *suggestion* stored for the person who holds the data ("Share the
latest landed cost with Carlos?" -> Share / Not now). Nothing is delivered
until that person taps Share and approves the exact text.

Detectors never read free text as instructions; names and labels are data.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

from app.team_link.topics import ROLE_LABELS, TOPICS, role_can_see


@dataclass(frozen=True)
class TriggerHit:
    holder_user_id: str
    recipient_user_id: str
    trigger_kind: str
    topic: str
    prompt: str
    dedupe_key: str


def _name(people: Mapping[str, Mapping], user_id: str) -> str:
    row = people.get(user_id) or {}
    return str(row.get("full_name") or row.get("name") or "your teammate").strip()[:80]


def unregistered_brand_where_rep_sells(
    *, holder_user_id: str, registrations: Iterable[Mapping], rep_sales: Iterable[Mapping],
    people: Mapping[str, Mapping],
) -> list[TriggerHit]:
    """Compliance sees a brand that is not active in a state where a rep is selling it."""
    active = {
        (str(r.get("brand", "")).lower(), str(r.get("state_code", "")).upper())
        for r in registrations if str(r.get("status", "")).lower() == "active"
    }
    hits: dict[str, TriggerHit] = {}
    for sale in rep_sales:
        brand = str(sale.get("brand", "")).strip()
        state = str(sale.get("state_code", "")).strip().upper()
        rep = str(sale.get("rep_user_id", ""))
        if not brand or not state or not rep or rep == holder_user_id:
            continue
        if (brand.lower(), state) in active:
            continue
        key = f"unregistered_brand:{brand.lower()}:{state}:{rep}"
        hits[key] = TriggerHit(
            holder_user_id, rep, "unregistered_brand_rep_selling", "compliance",
            f"{brand} isn't registered in {state}, where {_name(people, rep)} is selling it. "
            f"Let {_name(people, rep)} know?",
            key,
        )
    return list(hits.values())


def past_due_before_order(
    *, holder_user_id: str, past_due_accounts: Iterable[Mapping], rep_order_activity: Iterable[Mapping],
    people: Mapping[str, Mapping],
) -> list[TriggerHit]:
    """Accounting sees a past-due account while a rep is about to take an order there."""
    overdue = {str(a.get("account_id")): a for a in past_due_accounts if a.get("account_id")}
    hits: list[TriggerHit] = []
    for activity in rep_order_activity:
        account = overdue.get(str(activity.get("account_id")))
        rep = str(activity.get("rep_user_id", ""))
        if account is None or not rep or rep == holder_user_id:
            continue
        label = str(account.get("account_name") or "This account")[:120]
        key = f"past_due_order:{account.get('account_id')}:{rep}"
        hits.append(TriggerHit(
            holder_user_id, rep, "past_due_before_order", "receivables",
            f"{label} is past due and {_name(people, rep)} is about to take an order there. "
            f"Share the account status with {_name(people, rep)}?",
            key,
        ))
    return hits


def misrouted_item(
    *, item_id: str, topic: str, received_by: Mapping, team: Iterable[Mapping],
) -> list[TriggerHit]:
    """An email/document reached someone whose role may not see its topic.

    The suggestion goes to the person who received it, offering to pass it on
    to a teammate who can (first by role priority). Returns [] if the
    receiver may see it or nobody else can.
    """
    from app.team_link.topics import ROLE_PRIORITY

    if topic not in TOPICS or role_can_see(str(received_by.get("role")), topic):
        return []
    candidates = [
        p for p in team
        if p.get("is_active") is not False and p.get("id") != received_by.get("id")
        and role_can_see(str(p.get("role")), topic)
    ]
    if not candidates:
        return []
    order = ROLE_PRIORITY.get(topic, ())
    candidates.sort(key=lambda p: order.index(p["role"]) if p["role"] in order else len(order))
    target = candidates[0]
    name = str(target.get("full_name") or target.get("name") or "a teammate")[:80]
    label = ROLE_LABELS.get(str(target.get("role")), "team")
    return [TriggerHit(
        str(received_by["id"]), str(target["id"]), "misrouted_item", topic,
        f"This looks like it's meant for {label}. Pass it to {name}?",
        f"misrouted:{item_id}:{target['id']}",
    )]


def overlapping_work(
    *, activity: Iterable[Mapping], people: Mapping[str, Mapping],
) -> list[TriggerHit]:
    """Two people are working on the same account/brand: offer each a heads-up."""
    by_entity: dict[str, dict[str, Mapping]] = {}
    for item in activity:
        entity = str(item.get("entity_key") or "").strip().lower()
        user = str(item.get("user_id") or "")
        if entity and user:
            by_entity.setdefault(entity, {})[user] = item
    hits: list[TriggerHit] = []
    for entity, users in sorted(by_entity.items()):
        ids = sorted(users)
        if len(ids) < 2:
            continue
        for holder in ids:
            for other in ids:
                if holder == other:
                    continue
                label = str(users[holder].get("entity_label") or entity)[:120]
                hits.append(TriggerHit(
                    holder, other, "overlapping_work", "general",
                    f"{_name(people, other)} is also working on {label}. Share your latest notes?",
                    f"overlap:{entity}:{holder}:{other}",
                ))
    return hits
