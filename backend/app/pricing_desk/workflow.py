"""From "a rate changed" to "every department did its part".

  found -> Compliance/leadership confirm the rate against the official link
        -> affected products are recalculated and a new price is proposed
        -> Pricing approves (a second person; enforced by the database)
        -> Compliance posts the price; Lola checks what was posted
        -> overdue steps are chased daily and raised with leadership

Proposals are prepared as soon as a change is found, so nobody waits for the
math, but they cannot be approved until the rate itself is confirmed.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from app.intelligence.compliance.department.rulebook import Rule, is_usable_as_fact
from app.intelligence.pricing.fob import book_cost_lines, calculate_landed, price_options
from app.intelligence.pricing.integrity import to_decimal
from app.intelligence.pricing.rate_library import BY_KEY, SUGGESTED, SuggestedRate
from app.pricing_desk import store
from app.pricing_desk.notify import tell
from app.pricing_desk.posting import days_before, plan

log = logging.getLogger(__name__)

T_CHANGES, T_STEPS, T_PROPOSALS = "regulatory_rate_changes", "regulatory_department_steps", "price_change_proposals"
T_RULES = "compliance_rulebook_rules"
CENT = Decimal("0.01")
REPLACED = "Replaced by a newer calculation"
OPEN_CHANGE = ("needs_confirmation", "confirmed")


class WorkflowError(ValueError):
    """The step is not allowed right now; the message is safe to show."""


def today() -> date:
    return datetime.now(timezone.utc).date()


_band = store.abv_band


def _same_key(rule: Rule, wanted: Rule, value_json: dict) -> bool:
    return (rule.rule_key, rule.jurisdiction_code, rule.product_category, _band(rule.value_json)) == (
        wanted.rule_key, wanted.jurisdiction_code, wanted.product_category, _band(value_json))


def live_rule(rules: list[Rule], rule_key: str, jurisdiction: str, category: str, value_json: dict) -> Optional[Rule]:
    wanted = Rule(id="", rule_key=rule_key, rule_kind="", jurisdiction_code=jurisdiction, product_category=category, title="")
    found = [r for r in rules if r.status == "verified" and _same_key(r, wanted, value_json)]
    now = datetime.now(timezone.utc)
    # The rate in force today wins over one that starts later.
    return max(found, key=lambda r: (is_usable_as_fact(r, now=now), r.version), default=None)


# ─── Confirming rates ────────────────────────────────────────────────────────

def suggested_status(rules: list[Rule], *, now: Optional[datetime] = None) -> list[dict]:
    """Each starting rate and whether this company confirmed a value for it."""
    now = now or datetime.now(timezone.utc)
    out = []
    for rate in SUGGESTED:
        rule = live_rule(rules, rate.rule_key, rate.jurisdiction, rate.category, rate.json)
        state = "confirmed" if rule and is_usable_as_fact(rule, now=now) else "recheck" if rule else "needs_confirmation"
        out.append({"key": rate.key, "rule_key": rate.rule_key, "title": rate.title, "jurisdiction": rate.jurisdiction,
                    "category": rate.category, "suggested_value": rate.value, "unit": rate.unit, "source_url": rate.source_url,
                    "note": rate.note, "state": state, "confirmed_value": None if rule is None else f"{rule.value_decimal.normalize():f}",
                    "last_checked": rule.last_checked_at.date().isoformat() if rule and rule.last_checked_at else None})
    return out


def _save_rule(db, company_id: str, actor: str, rules: list[Rule], *, base: Rule, value: str, unit: str, value_json: dict,
               source_url: str, effective_from: Optional[str], note: str) -> str:
    old = live_rule(rules, base.rule_key, base.jurisdiction_code, base.product_category, value_json)
    row = store.verified_rule_row(
        base, company_id=company_id, actor=actor, source_url=source_url, value=value, unit=unit, value_json=value_json,
        effective_from=effective_from, note=note, version=1 + max((r.version for r in rules if _same_key(r, base, value_json)), default=0), supersedes=old.id if old else None)
    saved = store.write(db.table(T_RULES).insert(row), "Rate")[0]
    start = date.fromisoformat(effective_from[:10]) if effective_from else None
    # A confirmed rate can never be edited, only retired. One replaced by a
    # future rate stays in force and is retired on the day the new one starts.
    if old and not (start and start > today()):
        store.write(db.table(T_RULES).update({"status": "retired"}).eq("company_id", company_id).eq("id", old.id),
                    "Previous rate")
    return str(saved["id"])


def confirm_suggested(db, company_id: str, actor: str, keys: list[str]) -> int:
    """A person says they checked these starting rates against their links."""
    unknown = [k for k in keys if k not in BY_KEY]
    if unknown:
        raise WorkflowError("Unknown rate")
    rules = store.read_rules(db, company_id)
    for key in dict.fromkeys(keys):
        rate: SuggestedRate = BY_KEY[key]
        base = Rule(id="", rule_key=rate.rule_key, rule_kind=rate.kind, jurisdiction_code=rate.jurisdiction,
                    product_category=rate.category, title=rate.title)
        old = live_rule(rules, rate.rule_key, rate.jurisdiction, rate.category, rate.json)
        value = f"{old.value_decimal:f}" if old and old.value_decimal is not None else rate.value
        _save_rule(db, company_id, actor, rules, base=base, value=value, unit=rate.unit, value_json=rate.json,
                   source_url=rate.source_url, effective_from=None if old else rate.effective_from,
                   note="Confirmed against the official link from the pricing desk")
    store.audit(db, company_id, "pricing_rates_confirmed", actor, {"count": len(set(keys))})
    return len(set(keys))


# ─── A change is found ───────────────────────────────────────────────────────

def _with_change(rules: list[Rule], change: dict, *, now: datetime) -> list[Rule]:
    """The rulebook as it will be once this change applies."""
    value_json = change.get("value_json") or {}
    keep = [r for r in rules if not (r.rule_key == change["rule_key"] and r.jurisdiction_code == change["jurisdiction_code"]
                                     and r.product_category == change["product_category"] and _band(r.value_json) == _band(value_json))]
    keep.append(Rule(id="pending", rule_key=change["rule_key"], rule_kind="other", jurisdiction_code=change["jurisdiction_code"],
                     product_category=change["product_category"], title=change["title"], company_id=str(change["company_id"]),
                     value_decimal=Decimal(str(change["new_value"])), value_unit=change["value_unit"], value_json=value_json,
                     source_url=change["source_url"], last_checked_at=now, checked_by="pending", status="verified"))
    return keep


def pack_label(card: dict) -> str:
    ml = to_decimal(card.get("bottle_ml"))
    if not ml or not card.get("bottles_per_case"):
        return "case"
    size = f"{(ml / 1000).normalize():f}L" if ml >= 1000 else f"{ml.normalize():f}ml"
    return f"{card['bottles_per_case']}x{size}"


def _targets(card: dict, book: list[dict], settings: dict, start_in) -> list[dict]:
    """Each price a change starting on ``start_in(market)`` has to look at.

    That is the price in force on that day, plus every approved price that
    starts later. A product without an approved price uses its one QuickBooks price.
    """
    rows: dict[tuple, list[dict]] = {}
    for row in book:
        if row["sku"] == card["sku"]:
            rows.setdefault((row["package_label"], row["market_code"], row["channel"], row.get("customer_ref") or ""), []).append(row)
    out = []
    for key, prices in sorted(rows.items()):
        start = start_in(key[1]).isoformat()
        on = [p for p in prices if str(p["effective_from"])[:10] <= start and (not p.get("effective_to") or str(p["effective_to"])[:10] >= start)]
        later = sorted((p for p in prices if str(p["effective_from"])[:10] > start), key=lambda p: str(p["effective_from"]))
        for row in ([max(on, key=lambda p: str(p["effective_from"]))] if on else []) + later:
            out.append({"package_label": key[0], "market_code": key[1], "channel": key[2], "customer_ref": key[3], "book_id": row["id"],
                        "price": to_decimal(row["list_price_per_case"]), "since": date.fromisoformat(str(row["effective_from"])[:10])})
    if out:
        return out
    price = to_decimal(card.get("sell_price_per_case"))
    market = (settings.get("posting_states") or ["NY"])[0]
    return [{"package_label": pack_label(card), "market_code": market, "channel": "retail", "customer_ref": "",
             "book_id": None, "price": price, "since": today()}] if price else []


def _state(market: str) -> Optional[str]:
    code = str(market).upper().removeprefix("US-")
    return code if len(code) == 2 and code.isalpha() else None


def affected_products(cards: list[dict], book: list[dict], settings: dict, rules: list[Rule], change: dict) -> dict:
    """Recalculate every product with and without the change, on the day each price would start."""
    now = datetime.now(timezone.utc)
    day = date.fromisoformat(str(change["effective_on"])[:10])
    before = store.resolver(rules, str(change["company_id"]), now=now)
    after = store.resolver(_with_change(rules, change, now=now), str(change["company_id"]), now=now)

    def schedule(market: str, wanted: date) -> tuple[date, Optional[date]]:
        return plan(_state(market) or "", wanted=wanted, today=today(), posting_states=settings["posting_states"],
                    ny_type=settings["ny_posting_type"])

    affected, incomplete, no_price = [], [], []
    for card in cards:
        for target in _targets(card, book, settings, lambda market: schedule(market, day)[0]) or [None]:
            state = _state(target["market_code"]) if target else (settings.get("posting_states") or ["NY"])[0]
            on = max(day, target["since"], today()) if target else max(day, today())
            new = calculate_landed(card, after, state=state, on_date=on, defaults=settings)
            without = calculate_landed(card, before, state=state, on_date=on, defaults=settings)
            if not new["complete"]:
                incomplete.append(card["sku"])
                continue
            if without["complete"] and without["total_per_case"] == new["total_per_case"]:
                continue
            if not without["complete"] and not any(line.get("rule_id") == "pending" for line in new["lines"]):
                continue
            if target is None:
                no_price.append(card["sku"])
                continue
            # The margin to keep is the one that price was made with.
            old = calculate_landed(card, before, state=state, on_date=max(target["since"], today()), defaults=settings)
            starts, due = schedule(target["market_code"], max(day, target["since"]))
            affected.append({"card": card, "target": target, "old": old, "new": new, "state": state, "starts": starts, "due": due})
    return {"affected": affected, "incomplete": sorted(set(incomplete)), "no_price": sorted(set(no_price))}


def create_change(db, company_id: str, *, actor: Optional[str], found_by: str, rule_key: str, jurisdiction: str, category: str,
                  title: str, new_value: Decimal, unit: str, value_json: dict, effective_on: date, source_url: str,
                  evidence: str = "") -> dict:
    """Record a change, prepare new prices, and tell every department."""
    rules = store.read_rules(db, company_id)
    old = live_rule(rules, rule_key, jurisdiction, category, value_json)
    if old and old.value_decimal == new_value:
        raise WorkflowError("That is already the rate in use")
    existing = db.table(T_CHANGES).select("id,company_id,rule_key,jurisdiction_code,product_category,new_value,effective_on,status") \
        .eq("company_id", company_id).eq("rule_key", rule_key).eq("status", "needs_confirmation").execute().data or []
    if any(Decimal(str(c["new_value"])) == new_value and c["jurisdiction_code"] == jurisdiction and c["product_category"] == category
           and str(c["effective_on"])[:10] == effective_on.isoformat() for c in existing):
        raise WorkflowError("This change is already waiting for confirmation")
    change = store.write(db.table(T_CHANGES).insert({
        "company_id": company_id, "rule_key": rule_key, "jurisdiction_code": jurisdiction, "product_category": category,
        "title": title[:200], "old_value": None if old is None else str(old.value_decimal), "new_value": str(new_value),
        "value_unit": unit, "value_json": value_json, "effective_on": effective_on.isoformat(), "source_url": source_url,
        "evidence": evidence[:1000], "found_by": found_by, "status": "needs_confirmation",
        "previous_rule_id": old.id if old else None, "created_by": actor}), "Rate change")[0]
    result = prepare_proposals(db, company_id, change, actor=None, rules=rules)
    _create_steps(db, company_id, change, result)
    what = f"{title}: {_shown(change['old_value'], unit)} to {_shown(change['new_value'], unit)} from {effective_on.isoformat()}"
    count = result["summary"]["proposed"]
    tell(db, company_id, ("compliance", "pricing", "finance", "leadership"), kind="rate_change_found",
         title="A tax, tariff or fee changed", key=f"rate-change:{change['id']}", urgent=True,
         body=f"{what}. {count} new price{'s' if count != 1 else ''} prepared. Open Rate Changes to confirm it and see your step.")
    store.audit(db, company_id, "rate_change_found", actor, {"rate_change_id": str(change["id"]), "found_by": found_by})
    return {"change": change, **result["summary"]}


def _shown(value: Any, unit: str) -> str:
    if value in (None, ""):
        return "no confirmed rate"
    text = f"{Decimal(str(value)).normalize():f}"
    return f"{text}%" if unit == "percent_of_value" else f"${text}"


def _replace_same_start(db, company_id: str, sku: str, target: dict, starts: date) -> set[str]:
    """Two prices cannot start on the same day. The newest confirmed one already includes the other's rate.

    Prices with another start date stay. An unconfirmed change replaces nothing.
    """
    rows = (db.table(T_PROPOSALS).update({"status": "rejected", "reason": REPLACED, "decided_at": store.now_iso(), "updated_at": store.now_iso()})
            .eq("company_id", company_id).eq("sku", sku).eq("package_label", target["package_label"])
            .eq("market_code", target["market_code"]).eq("channel", target["channel"]).eq("customer_ref", target["customer_ref"])
            .eq("effective_from", starts.isoformat()).eq("status", "proposed").execute().data) or []
    return {str(r["rate_change_id"]) for r in rows if r.get("rate_change_id")}


def prepare_proposals(db, company_id: str, change: dict, *, actor: Optional[str], rules: Optional[list[Rule]] = None) -> dict:
    rules = rules if rules is not None else store.read_rules(db, company_id)
    settings = store.read_settings(db, company_id)
    found = affected_products(store.read_cards(db, company_id), store.read_book(db, company_id), settings, rules, change)
    margin = to_decimal(settings.get("target_margin_pct"))
    made, dates, skipped, displaced = 0, [], [], set()
    # This change's own earlier calculation is out of date now.
    (db.table(T_PROPOSALS).update({"status": "rejected", "reason": REPLACED, "decided_at": store.now_iso(), "updated_at": store.now_iso()})
     .eq("company_id", company_id).eq("rate_change_id", change["id"]).eq("status", "proposed").execute())
    for item in found["affected"]:
        card, target = item["card"], item["target"]
        old_cost = to_decimal(item["old"]["total_per_case"])
        new_cost = to_decimal(item["new"]["total_per_case"])
        options = price_options(old_cost=old_cost, new_cost=new_cost, old_price=target["price"], target_margin_pct=margin)
        if not options["recommended"]:
            skipped.append(card["sku"])
            continue
        starts, due = item["starts"], item["due"]
        if actor:
            displaced |= _replace_same_start(db, company_id, card["sku"], target, starts)
        store.write(db.table(T_PROPOSALS).insert({
            "company_id": company_id, "rate_change_id": change["id"], "sku": card["sku"], "package_label": target["package_label"],
            "market_code": target["market_code"], "channel": target["channel"], "customer_ref": target["customer_ref"],
            "current_book_id": target["book_id"], "current_price": str(target["price"]),
            "current_cost": None if old_cost is None else str(old_cost), "new_cost": str(new_cost),
            "cost_lines": book_cost_lines(item["new"]["lines"]), "options": options,
            "proposed_price": options[options["recommended"]]["price"], "effective_from": starts.isoformat(),
            "reason": change["title"][:600], "status": "proposed", "proposed_by": actor,
            "posting_state": "not_required", "posting_due_on": due.isoformat() if due else None}), "Price proposal")
        made += 1
        dates.append(due or starts)
    for other in displaced - {str(change["id"])}:
        # Its price is now part of this one, so its pricing step is finished.
        if _change(db, company_id, other)["status"] == "confirmed":
            _after_price_decision(db, company_id, other, actor)
    return {"summary": {"proposed": made, "products_incomplete": found["incomplete"], "products_without_price": found["no_price"],
                        "products_without_method": sorted(set(skipped))}, "first_deadline": min(dates, default=None)}


def _create_steps(db, company_id: str, change: dict, result: dict) -> None:
    now, first = today(), result["first_deadline"]
    count = result["summary"]["proposed"]
    price_due = days_before(first, 5, not_before=now + timedelta(days=1)) if first else now + timedelta(days=7)
    steps = [
        ("compliance", "check_source", "Open the official link and check the new rate, its start date and which products it covers.", now + timedelta(days=2)),
        ("leadership", "confirm_rate", "Confirm or dismiss the new rate. New prices cannot be approved until this is done.", now + timedelta(days=3)),
        ("finance", "review_cash", "Review the effect on margins, open orders and cash.", now + timedelta(days=7)),
    ]
    if count:
        steps.append(("pricing", "approve_prices", f"Review and approve or reject {count} proposed price{'s' if count != 1 else ''}.", price_due))
    for department, key, instruction, due in steps:
        store.write(db.table(T_STEPS).insert({
            "company_id": company_id, "rate_change_id": change["id"], "department": department, "step_key": key,
            "instruction": instruction, "due_on": due.isoformat(), "status": "open"}), "Department step")


# ─── Decisions ───────────────────────────────────────────────────────────────

def _change(db, company_id: str, change_id: str) -> dict:
    rows = db.table(T_CHANGES).select("*").eq("company_id", company_id).eq("id", change_id).limit(2).execute().data or []
    if len(rows) != 1 or str(rows[0].get("company_id")) != str(company_id):
        raise WorkflowError("Rate change not found")
    return rows[0]


def finish_step(db, company_id: str, change_id: str, department: str, key: str, actor: Optional[str], *, note: str = "",
                status: str = "done") -> bool:
    rows = (db.table(T_STEPS).update({"status": status, "done_by": actor, "done_at": store.now_iso(), "note": note[:1000]})
            .eq("company_id", company_id).eq("rate_change_id", change_id).eq("department", department).eq("step_key", key)
            .eq("status", "open").execute().data)
    return bool(rows)


def confirm_change(db, company_id: str, change_id: str, actor: str, *, effective_on: Optional[date] = None,
                   new_value: Optional[Decimal] = None) -> dict:
    """An owner or manager confirms the rate (the rulebook only accepts them)."""
    change = _change(db, company_id, change_id)
    if change["status"] != "needs_confirmation":
        raise WorkflowError("This change was already decided")
    corrected = {}
    if effective_on and effective_on.isoformat() != str(change["effective_on"])[:10]:
        corrected["effective_on"] = effective_on.isoformat()
    if new_value is not None and new_value != Decimal(str(change["new_value"])):
        corrected["new_value"] = str(new_value)
    change = {**change, **corrected}
    rules = store.read_rules(db, company_id)
    base = Rule(id="", rule_key=change["rule_key"], rule_kind=_kind(change["rule_key"]), jurisdiction_code=change["jurisdiction_code"],
                product_category=change["product_category"], title=change["title"])
    # Proposals are recalculated from the rates in force BEFORE this change.
    result = prepare_proposals(db, company_id, change, actor=actor, rules=rules)
    rule_id = _save_rule(db, company_id, actor, rules, base=base, value=str(change["new_value"]), unit=change["value_unit"],
                         value_json=change.get("value_json") or {}, source_url=change["source_url"],
                         effective_from=str(change["effective_on"])[:10], note="Confirmed from a rate change")
    saved = store.write(db.table(T_CHANGES).update({**corrected, "status": "confirmed", "confirmed_by": actor,
                                                    "confirmed_at": store.now_iso(), "confirmed_rule_id": rule_id,
                                                    "updated_at": store.now_iso()})
                        .eq("company_id", company_id).eq("id", change_id).eq("status", "needs_confirmation"), "Confirmation")[0]
    finish_step(db, company_id, change_id, "leadership", "confirm_rate", actor)
    count = result["summary"]["proposed"]
    if count:
        tell(db, company_id, ("pricing",), kind="prices_ready", title="New prices are ready to approve", urgent=True,
             key=f"prices-ready:{change_id}", body=f"{change['title']} is confirmed. {count} price{'s' if count != 1 else ''} to review on the Pricing Desk.")
    else:
        finish_step(db, company_id, change_id, "pricing", "approve_prices", None, status="not_needed")
    store.audit(db, company_id, "rate_change_confirmed", actor, {"rate_change_id": change_id})
    _complete_if_done(db, company_id, change_id)
    return {"change": saved, **result["summary"]}


def _kind(rule_key: str) -> str:
    return "excise_rate" if rule_key.startswith("excise_rate") else "import_requirement"


def dismiss_change(db, company_id: str, change_id: str, actor: str, reason: str) -> None:
    change = _change(db, company_id, change_id)
    if change["status"] != "needs_confirmation":
        raise WorkflowError("This change was already decided")
    store.write(db.table(T_CHANGES).update({"status": "dismissed", "dismissed_reason": reason[:1000], "updated_at": store.now_iso()})
                .eq("company_id", company_id).eq("id", change_id), "Dismissal")
    (db.table(T_STEPS).update({"status": "not_needed", "note": "The change was dismissed"}).eq("company_id", company_id)
     .eq("rate_change_id", change_id).eq("status", "open").execute())
    (db.table(T_PROPOSALS).update({"status": "rejected", "decided_by": actor, "decided_at": store.now_iso(), "reason": "The rate change was dismissed"})
     .eq("company_id", company_id).eq("rate_change_id", change_id).eq("status", "proposed").execute())
    store.audit(db, company_id, "rate_change_dismissed", actor, {"rate_change_id": change_id})


def _proposal(db, company_id: str, proposal_id: str) -> dict:
    rows = db.table(T_PROPOSALS).select("*").eq("company_id", company_id).eq("id", proposal_id).limit(2).execute().data or []
    if len(rows) != 1 or str(rows[0].get("company_id")) != str(company_id):
        raise WorkflowError("Price proposal not found")
    return rows[0]


def approve_price(db, company_id: str, proposal_id: str, actor: str, *, price: Optional[Decimal] = None) -> dict:
    proposal = _proposal(db, company_id, proposal_id)
    if proposal["status"] != "proposed":
        raise WorkflowError("This price was already decided")
    if proposal.get("rate_change_id") and _change(db, company_id, proposal["rate_change_id"])["status"] == "needs_confirmation":
        raise WorkflowError("The new rate has to be confirmed first")
    if not proposal.get("proposed_by") or str(proposal["proposed_by"]) == str(actor):
        raise WorkflowError("A second person has to approve this price. The person who proposed it cannot also approve it")
    final = price if price is not None else Decimal(str(proposal["proposed_price"]))
    if final <= 0 or final != final.quantize(CENT):
        raise WorkflowError("Enter a price above zero in dollars and cents")
    settings = store.read_settings(db, company_id)
    state = _state(proposal["market_code"]) or ""
    starts, due = plan(state, wanted=date.fromisoformat(str(proposal["effective_from"])[:10]), today=today(),
                       posting_states=settings["posting_states"], ny_type=settings["ny_posting_type"])
    if starts.isoformat() != str(proposal["effective_from"])[:10]:
        # The posting deadline passed while the proposal waited.
        store.write(db.table(T_PROPOSALS).update({"effective_from": starts.isoformat(), "posting_due_on": due.isoformat() if due else None})
                    .eq("company_id", company_id).eq("id", proposal_id).eq("status", "proposed"), "New start date")
    try:
        result = db.rpc("approve_price_change", {"p_company_id": company_id, "p_proposal_id": proposal_id, "p_actor": actor,
                                                 "p_price": str(final)}).execute().data
    except Exception as exc:
        log.warning("Price approval was refused or unavailable")
        raise store.StoreError("The price could not be approved; nothing changed") from exc
    if not isinstance(result, dict) or not result.get("price_book_id"):
        raise store.StoreError("The approval was not confirmed; reload before trying again")
    if due:
        store.write(db.table(T_PROPOSALS).update({"posting_state": "to_post", "posting_due_on": due.isoformat(), "updated_at": store.now_iso()})
                    .eq("company_id", company_id).eq("id", proposal_id), "Posting step")
        if proposal.get("rate_change_id"):
            _posting_step(db, company_id, proposal["rate_change_id"], due)
        tell(db, company_id, ("compliance",), kind="price_to_post", title="An approved price needs to be posted", urgent=True,
             key=f"post-price:{proposal_id}",
             body=f"{proposal['sku']} in {proposal['market_code']}: post it by {due.isoformat()} so it can start {starts.isoformat()}. The price is on the Pricing Desk.")
    _after_price_decision(db, company_id, proposal.get("rate_change_id"), actor)
    return {**result, "effective_from": starts.isoformat(), "posting_due_on": due.isoformat() if due else None}


def reject_price(db, company_id: str, proposal_id: str, actor: str, reason: str) -> None:
    proposal = _proposal(db, company_id, proposal_id)
    if proposal["status"] != "proposed":
        raise WorkflowError("This price was already decided")
    store.write(db.table(T_PROPOSALS).update({"status": "rejected", "decided_by": actor, "decided_at": store.now_iso(),
                                              "reason": reason[:600], "updated_at": store.now_iso()})
                .eq("company_id", company_id).eq("id", proposal_id).eq("status", "proposed"), "Decision")
    store.audit(db, company_id, "price_change_rejected", actor, {"proposal_id": proposal_id})
    _after_price_decision(db, company_id, proposal.get("rate_change_id"), actor)


def _posting_step(db, company_id: str, change_id: str, due: date) -> None:
    rows = (db.table(T_STEPS).select("id,company_id,due_on,status").eq("company_id", company_id).eq("rate_change_id", change_id)
            .eq("department", "compliance").eq("step_key", "post_prices").execute().data) or []
    if rows:
        if rows[0]["status"] != "open" or str(rows[0]["due_on"]) > due.isoformat():
            store.write(db.table(T_STEPS).update({"status": "open", "due_on": due.isoformat(), "done_by": None, "done_at": None})
                        .eq("company_id", company_id).eq("id", rows[0]["id"]), "Posting step")
        return
    store.write(db.table(T_STEPS).insert({
        "company_id": company_id, "rate_change_id": change_id, "department": "compliance", "step_key": "post_prices", "status": "open",
        "instruction": "Post each approved price, then record the posted price and reference on the Pricing Desk.",
        "due_on": due.isoformat()}), "Posting step")


def _after_price_decision(db, company_id: str, change_id: Optional[str], actor: str) -> None:
    if not change_id:
        return
    left = (db.table(T_PROPOSALS).select("id,company_id").eq("company_id", company_id).eq("rate_change_id", change_id)
            .eq("status", "proposed").limit(1).execute().data) or []
    if not left:
        finish_step(db, company_id, change_id, "pricing", "approve_prices", actor)
    _complete_if_done(db, company_id, change_id)


def record_posting(db, company_id: str, proposal_id: str, actor: str, *, posted_price: Decimal, reference: str) -> dict:
    """Compliance records what was posted; a different price is flagged at once."""
    proposal = _proposal(db, company_id, proposal_id)
    if proposal["status"] != "approved" or proposal["posting_state"] == "not_required":
        raise WorkflowError("This price does not need posting")
    match = posted_price == Decimal(str(proposal["approved_price"]))
    store.write(db.table(T_PROPOSALS).update({
        "posting_state": "posted" if match else "mismatch", "posted_price": str(posted_price), "posted_reference": reference[:300],
        "posted_by": actor, "posted_at": store.now_iso(), "updated_at": store.now_iso()})
        .eq("company_id", company_id).eq("id", proposal_id), "Posting")
    store.audit(db, company_id, "price_posting_recorded", actor, {"proposal_id": proposal_id, "matches": match})
    if not match:
        tell(db, company_id, ("compliance", "pricing", "leadership"), kind="posted_price_mismatch", urgent=True,
             title="A posted price does not match the approved price", key=f"post-mismatch:{proposal_id}:{posted_price}",
             body=f"{proposal['sku']} in {proposal['market_code']} was posted at a different price. Correct it before the deadline.")
    change_id = proposal.get("rate_change_id")
    if change_id and match:
        left = (db.table(T_PROPOSALS).select("id,company_id").eq("company_id", company_id).eq("rate_change_id", change_id)
                .in_("posting_state", ["to_post", "mismatch"]).limit(1).execute().data) or []
        if not left:
            finish_step(db, company_id, change_id, "compliance", "post_prices", actor)
        _complete_if_done(db, company_id, change_id)
    return {"matches": match}


def _complete_if_done(db, company_id: str, change_id: str) -> None:
    open_steps = (db.table(T_STEPS).select("id,company_id").eq("company_id", company_id).eq("rate_change_id", change_id)
                  .eq("status", "open").limit(1).execute().data) or []
    if open_steps:
        return
    done = (db.table(T_CHANGES).update({"status": "completed", "updated_at": store.now_iso()}).eq("company_id", company_id)
            .eq("id", change_id).eq("status", "confirmed").execute().data)
    if done:
        tell(db, company_id, ("leadership",), kind="rate_change_done", title="A rate change is fully handled",
             key=f"rate-change-done:{change_id}", body=f"{done[0].get('title', 'The change')}: every department finished its step.")


def complete_step(db, company_id: str, change_id: str, department: str, key: str, actor: str, note: str) -> None:
    if key in ("confirm_rate", "approve_prices", "post_prices"):
        raise WorkflowError("This step closes by itself when the work is done")
    if not finish_step(db, company_id, change_id, department, key, actor, note=note):
        raise WorkflowError("This step is not open")
    _complete_if_done(db, company_id, change_id)


# ─── New price without a rate change ─────────────────────────────────────────

def propose_price(db, company_id: str, actor: str, *, sku: str, market: str, channel: str, price: Optional[Decimal],
                  wanted: date, reason: str) -> dict:
    """Pricing proposes a price from the FOB calculation; someone else approves."""
    card = next((c for c in store.read_cards(db, company_id) if c["sku"] == sku), None)
    if card is None:
        raise WorkflowError("Product not found")
    settings = store.read_settings(db, company_id)
    state = _state(market)
    starts, due = plan(state or "", wanted=wanted, today=today(), posting_states=settings["posting_states"],
                       ny_type=settings["ny_posting_type"])
    resolver = store.resolver(store.read_rules(db, company_id), company_id)
    cost = calculate_landed(card, resolver, state=state, on_date=starts, defaults=settings)
    if not cost["complete"]:
        raise WorkflowError("The cost cannot be calculated yet. Fill in the missing details or confirm the missing rates first")
    current = next((t for t in _targets(card, store.read_book(db, company_id), settings, lambda _: starts)
                    if t["market_code"] == market and t["channel"] == channel and not t["customer_ref"]), None)
    new_cost = Decimal(cost["total_per_case"])
    options = price_options(old_cost=None, new_cost=new_cost, old_price=current["price"] if current else None,
                            target_margin_pct=to_decimal(settings.get("target_margin_pct")))
    if price is None:
        if "target_margin" not in options:
            raise WorkflowError("Enter a price, or set your target margin first")
        price = Decimal(options["target_margin"]["price"])
    if price <= 0 or price != price.quantize(CENT):
        raise WorkflowError("Enter a price above zero in dollars and cents")
    label = current["package_label"] if current else pack_label(card)
    open_rows = (db.table(T_PROPOSALS).select("id,company_id").eq("company_id", company_id).eq("sku", sku).eq("package_label", label)
                 .eq("market_code", market).eq("channel", channel).eq("customer_ref", "").eq("status", "proposed").limit(1).execute().data)
    if open_rows:
        raise WorkflowError("A price for this product and market is already waiting for a decision")
    row = store.write(db.table(T_PROPOSALS).insert({
        "company_id": company_id, "rate_change_id": None, "sku": sku, "package_label": label, "market_code": market, "channel": channel,
        "customer_ref": "", "current_book_id": current["book_id"] if current else None,
        "current_price": str(current["price"]) if current else None, "current_cost": None, "new_cost": str(new_cost),
        "cost_lines": book_cost_lines(cost["lines"]), "options": options, "proposed_price": str(price),
        "effective_from": starts.isoformat(), "reason": reason[:600], "status": "proposed", "proposed_by": actor,
        "posting_state": "not_required", "posting_due_on": due.isoformat() if due else None}), "Price proposal")[0]
    tell(db, company_id, ("pricing", "leadership"), kind="price_proposed", title="A new price needs approval",
         key=f"price-proposed:{row['id']}", body=f"{sku} in {market}. Review it on the Pricing Desk.")
    return row


# ─── Daily follow-up ─────────────────────────────────────────────────────────

def retire_replaced_rates(db, company_id: str, *, on: Optional[date] = None) -> int:
    """Retire a rate once the confirmed rate that replaces it has started."""
    on = on or today()
    rules = [r for r in store.read_rules(db, company_id, close_replaced=False) if r.status == "verified"]
    retired = 0
    for rule in rules:
        newer = [r for r in rules if store.replaces(r, rule) and (r.effective_from is None or r.effective_from <= on)]
        if newer:
            db.table(T_RULES).update({"status": "retired"}).eq("company_id", company_id).eq("id", rule.id).execute()
            retired += 1
    return retired


def chase(db, company_id: str, *, on: Optional[date] = None) -> dict:
    """Remind departments of due steps and raise overdue ones with leadership."""
    on = on or today()
    steps = (db.table(T_STEPS).select("id,company_id,rate_change_id,department,step_key,instruction,due_on,status,last_notified_on,escalated_on")
             .eq("company_id", company_id).eq("status", "open").lte("due_on", (on + timedelta(days=1)).isoformat())
             .limit(500).execute().data) or []
    reminded = escalated = 0
    for step in steps:
        if str(step.get("last_notified_on") or "")[:10] == on.isoformat():
            continue
        overdue = str(step["due_on"])[:10] < on.isoformat()
        values: dict[str, Any] = {"last_notified_on": on.isoformat()}
        tell(db, company_id, (step["department"],), kind="rate_step_overdue" if overdue else "rate_step_due", urgent=overdue,
             title="A rate-change step is overdue" if overdue else "A rate-change step is due",
             body=f"{step['instruction']} Due {str(step['due_on'])[:10]}.", key=f"step:{step['id']}:{on.isoformat()}")
        reminded += 1
        if overdue and not step.get("escalated_on") and step["department"] != "leadership":
            tell(db, company_id, ("leadership",), kind="rate_step_escalated", urgent=True, title="A department is late on a rate change",
                 body=f"{step['department'].title()} has not finished: {step['instruction']} It was due {str(step['due_on'])[:10]}.",
                 key=f"step-escalated:{step['id']}")
            values["escalated_on"] = on.isoformat()
            escalated += 1
        db.table(T_STEPS).update(values).eq("company_id", company_id).eq("id", step["id"]).execute()
    late = (db.table(T_PROPOSALS).select("id,company_id,sku,market_code,posting_due_on,posting_state,last_notified_on")
            .eq("company_id", company_id).in_("posting_state", ["to_post", "mismatch"])
            .lte("posting_due_on", (on + timedelta(days=3)).isoformat()).limit(500).execute().data) or []
    late = [p for p in late if str(p.get("last_notified_on") or "")[:10] != on.isoformat()]
    if late:
        missed = [p for p in late if str(p["posting_due_on"])[:10] < on.isoformat()]
        tell(db, company_id, ("compliance", "leadership") if missed else ("compliance",), kind="price_posting_due", urgent=True,
             title="Price posting deadline missed" if missed else "Price posting deadline is close",
             body=f"{len(late)} approved price{'s' if len(late) != 1 else ''} still need posting. The earliest deadline is {min(str(p['posting_due_on'])[:10] for p in late)}.",
             key=f"posting-due:{company_id}:{on.isoformat()}")
        for p in late:
            db.table(T_PROPOSALS).update({"last_notified_on": on.isoformat()}).eq("company_id", company_id).eq("id", p["id"]).execute()
    return {"reminded": reminded, "escalated": escalated, "posting_due": len(late)}
