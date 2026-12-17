"""Pure decisions for a single private watch. The store commits a complete revision."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_UP
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

ET = ZoneInfo("America/New_York")
Action = Literal["draft", "save", "later", "dismiss", "useful", "undo", "resolve", "reopen"]
Money = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,7}(\.[0-9]{1,2})?$", max_length=10)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def normal(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("’", "").replace("'", ""))
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in decomposed if not unicodedata.combining(c))))


class Plan(Strict):
    goal: str = Field(min_length=4, max_length=500)
    topic: Literal["notices", "market", "pricing", "inventory"]
    state: Literal["NJ", "NY", "FL"]
    focus: str = Field(default="", max_length=100)
    hour: int = Field(default=8, ge=0, le=23, strict=True)
    until: date | None = None

    @model_validator(mode="after")
    def check_focus(self):
        if (self.topic in {"pricing", "market"} or self.focus) and len(normal(self.focus)) < 2:
            raise ValueError("Enter a brand or search phrase.")
        if "\x00" in self.goal or any(ord(c) < 32 for c in self.focus):
            raise ValueError("Use a single line for the brand.")
        return self


class Quote(Strict):
    cost: Money
    transfer: Money
    delivery: Money
    bottles: int = Field(gt=0, le=1000, strict=True)
    margin: Money
    shelf: Money
    retail_margin: Money = "0"

    @model_validator(mode="after")
    def valid(self):
        if min(D(self.cost), D(self.shelf)) <= 0 or max(D(self.margin), D(self.retail_margin)) >= 100:
            raise ValueError("Cost and shelf price must be positive. Margins must be below 100%.")
        return self


def propose(goal: str) -> dict:
    """Owner reviews the interpretation. No inference establishes consent."""
    low = goal.casefold()
    states = {"NJ": r"\b(nj|new jersey|nueva jersey)\b",
              "NY": r"\b(ny|new york|nueva york)\b", "FL": r"\b(fl|florida)\b"}
    matches = [name for name, pattern in states.items() if re.search(pattern, low)]
    topic = "notices"
    if re.search(r"\b(stock|inventory|inventario|existencias)\b", low):
        topic = "inventory"
    elif re.search(r"\b(margins?|costs?|shelf|supplier|margen|costo|proveedor)\b", low):
        topic = "pricing"
    elif re.search(r"\b(news|competitors?|launches|market|mercado|noticias|competencia)\b", low):
        topic = "market"
    focus = re.search(r'["“]([^"”]{2,100})["”]', goal)
    if not focus:
        # Unquoted product names are hints only. Never silently choose a territory.
        match = re.search(r"\b(?:for|para|of|de)\s+(.{2,100}?)(?:[.,!?]|\s+(?:at|a las)\s+\d|"
                          r"\s+(?:in|en)\s+(?:nj|ny|fl|florida|new york|new jersey|nueva york|nueva jersey)\b|$)",
                          goal, re.I)
        if match and len(normal(match[1])) >= 2:
            focus = match
    hour = re.search(r'\b(1[0-2]|[1-9])\s*(am|pm)\b', low)
    return dict(goal=goal, state=matches[0] if len(matches) == 1 else "",
                topic=topic, focus=focus[1] if focus else "",
                hour=(int(hour[1]) % 12 + (12 if hour[2] == "pm" else 0)) if hour else 8,
                until=None)


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def stamp(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def expired(plan: Plan, now: datetime) -> bool:
    return plan.until is not None and now.astimezone(ET).date() > plan.until


def next_briefing(plan: Plan, now: datetime) -> datetime:
    local = now.astimezone(ET)
    target = local.replace(hour=plan.hour, minute=0, second=0, microsecond=0, fold=0)
    if target.astimezone(timezone.utc) <= now:
        target += timedelta(days=1)
    return target.astimezone(timezone.utc)


def next_scan(plan: Plan, now: datetime) -> str:
    return stamp(next_briefing(plan, now + timedelta(minutes=15)) - timedelta(minutes=15))


def initial() -> dict:
    return {"items": [], "baselines": {}, "history": [], "coverage": {},
            "checked_at": None, "quote": None, "file": None, "bias": {}}


def record(data: dict, now: datetime, event: str, key: str = "") -> None:
    data["history"] = [{"at": stamp(now), "event": event, "key": key}, *data["history"]][:60]


def observe(data: dict, now: datetime, *, key: str, kind: str, title: str, body: str,
            source: str, evidence: str, url: str = "", urgent: bool = False,
            visible: datetime | None = None, material: str | None = None) -> bool:
    """One record per issue. Retried events cannot undo feedback or duplicate drafts."""
    old = next((i for i in data["items"] if i["key"] == key), None)
    digest = fingerprint(material or (title + body + evidence))
    if old and old["version"] == digest and not old["cleared"]:
        return False
    if old:
        if old["rating"]:
            data["bias"][old["kind"]] = data["bias"].get(old["kind"], 0) - old["rating"]
        data["items"].remove(old)
    elif len(data["items"]) >= 60:
        done = next((i for i in reversed(data["items"]) if i["status"] == "resolved"), None)
        if not done:
            raise ValueError("Review outstanding items before collecting more.")
        data["items"].remove(done)
    item = dict(key=key, kind=kind, version=digest, title=title, body=body, source=source,
                evidence=evidence, url=url, urgent=urgent, created_at=stamp(now),
                visible_at=stamp(now if urgent or not visible else visible),
                status="open", until=None, rating=0, draft=None, cleared=False,
                previous_draft=(old.get("draft") or old.get("previous_draft")) if old else None)
    data["items"].insert(0, item)
    record(data, now, "changed" if old else "found", key)
    return True


def clear(data: dict, now: datetime, key: str) -> None:
    for item in data["items"]:
        if item["key"] == key and not item["cleared"]:
            item.update(status="resolved", until=None, cleared=True)
            record(data, now, "check cleared", key)


def price(data: dict, plan: Plan, quote: Quote, now: datetime) -> None:
    delivered = D(quote.cost) + D(quote.transfer) + D(quote.delivery)
    wholesale = (delivered / (1 - D(quote.margin) / 100)).quantize(D(".01"), ROUND_CEILING)
    retail = D(quote.shelf) * quote.bottles
    room = retail - wholesale
    unit = (wholesale / quote.bottles).quantize(D(".01"), ROUND_HALF_UP)
    problem = room <= 0 or room * 100 < retail * D(quote.retail_margin)
    detail = (f"USD per case. ${quote.cost} supplier + ${quote.transfer} transfer + "
              f"${quote.delivery} delivery = ${delivered:.2f}. At {quote.margin}% gross margin, "
              f"wholesale is ${wholesale:.2f}. {quote.bottles} × ${quote.shelf} = ${retail:.2f} retail. "
              f"Store gross margin target {quote.retail_margin}%. Planning figures, unreconciled.")
    data["quote"] = dict(inputs=quote.model_dump(), result=detail, conflict=problem, as_of=stamp(now))
    clear(data, now, "quote-age")
    if problem:
        impact = (f"Retail falls ${-room:.2f} short per case." if room < 0 else
                  f"The store would keep ${room:.2f} per case before expenses.")
        observe(data, now, key="price", kind="price", title=f"{plan.focus} · Revisit case cost",
                body=f"Wholesale is about ${unit:.2f} per unit against a ${quote.shelf} shelf target. "
                     f"{impact} Request a revised quote.",
                source="Your pricing inputs", evidence=detail)
    else:
        clear(data, now, "price")
    record(data, now, "quote evaluated", "price")


def follow_up_quote(data: dict, plan: Plan, now: datetime, visible: datetime) -> str:
    quote = data["quote"]
    if now - datetime.fromisoformat(quote["as_of"]) < timedelta(days=7):
        return "Watching for a revised quote"
    # An existing margin warning already carries the request. Respect explicit
    # dismissals, snoozes and resolutions until fresh evidence changes it.
    if not quote["conflict"]:
        observe(data, now, key="quote-age", kind="price",
                title=f"{plan.focus} · Confirm the supplier terms",
                body="Your quote is at least a week old. Verify pricing and freight before relying on it.",
                source="Your last pricing check", evidence=quote["as_of"] + " · " + quote["result"],
                visible=visible, material=quote["as_of"])
    return "Confirm updated costs"


def make_draft(plan: Plan, item: dict, data: dict) -> str:
    if item["kind"] == "price":
        q = data["quote"]["inputs"]
        return (f"Subject: Updated case pricing for {plan.focus}\n\nHello,\n\n"
                f"Could you send your best case price for {plan.focus} in the {q['bottles']}-unit pack, "
                "including volume tiers, minimums, freight terms and the quote expiration date?\n\nThank you.")
    if item["kind"] == "file":
        return ("1. Review the flagged cells in a working copy. " + item["evidence"] + "\n"
                "2. Compare names with the registered products. Keep the originals intact.\n"
                "3. Ask the filing owner to verify a test import, then upload the revised copy here.")
    if item["kind"] == "stock":
        return (f"1. Check physical availability for {item['title']}.\n"
                "2. Verify inbound stock and open orders.\n3. Review replenishment with purchasing.")
    if item["kind"] == "market":
        return (f"1. Verify the announcement with the source.\n2. Check distribution for {plan.focus} "
                f"in {plan.state} and current territory assignments.\n3. Prepare a rep follow-up for review.")
    return (f"1. Read the {plan.state} source and check its date and status.\n"
            f"2. Confirm applicability to {plan.focus or 'the portfolio'} with the responsible reviewer.\n"
            "3. Record the decision and any verified deadline. No filing has been made.")


def decide(data: dict, plan: Plan, key: str, action: Action, now: datetime,
           content: str | None = None) -> None:
    item = next((i for i in data["items"] if i["key"] == key), None)
    if not item or datetime.fromisoformat(item["visible_at"]) > now:
        raise KeyError(key)
    status, kind = item["status"], item["kind"]
    if action == "reopen" and status == "resolved" and not item["cleared"]:
        item.update(status="open", until=None)
    elif action == "undo" and status in ("dismissed", "later", "open"):
        if status != "later":
            data["bias"][kind] = data["bias"].get(kind, 0) - item["rating"]
            item["rating"] = 0
        item.update(status="open", until=None)
    elif status != "open":
        raise ValueError("Reopen this finding first.")
    elif action == "draft":
        if item["draft"] is not None:
            return
        item["draft"] = make_draft(plan, item, data)
    elif action == "save" and item["draft"] and content and content.strip():
        item["draft"] = content.strip()
    elif action == "later":
        item.update(status="later", until=stamp(next_briefing(plan, now)), review_only=False)
    elif action in ("dismiss", "useful"):
        if action == "dismiss" and item["urgent"]:
            raise ValueError("Resolve this urgent issue explicitly.")
        value = 1 if action == "useful" else -1
        data["bias"][kind] = data["bias"].get(kind, 0) + value - item["rating"]
        item["rating"] = value
        if value < 0:
            item["status"] = "dismissed"
    elif action == "resolve":
        item["status"] = "resolved"
    else:
        raise ValueError("Invalid transition.")
    record(data, now, action, key)


def wake(data: dict, now: datetime) -> bool:
    changed = False
    for item in data["items"]:
        if item["status"] == "later" and datetime.fromisoformat(item["until"]) <= now:
            item.update(status="open", until=None, visible_at=stamp(now))
            record(data, now, "revisit", item["key"])
            changed = True
    return changed
