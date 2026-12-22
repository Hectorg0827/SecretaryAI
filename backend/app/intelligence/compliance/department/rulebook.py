"""Verified compliance rulebook: statuses, jurisdiction resolution, Lola text.

A rule is usable as fact ONLY when a person verified it against an official
link (status ``verified`` with source_url, last_checked_at and checked_by) and
its re-check interval has not run out. Everything else is shown as "needs a
person to confirm" with the official link. Seeds migrated from
``state_matrix.py`` are ``unverified`` (or ``needs_source`` when no value is
known) and were never checked by a person.

Jurisdiction hierarchy: country -> state -> county -> city. The MOST LOCAL rule
wins. If the most local rule is not verified, resolution fails closed: we do
not fall back to a verified state rule, because the local rule may override it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Optional

RULE_STATUSES = ("needs_source", "unverified", "proposed", "verified", "retired")
RULE_KINDS = (
    "excise_rate", "filing_deadline", "reporting_frequency", "license_requirement",
    "brand_registration", "registration_fee", "label_requirement", "price_posting",
    "franchise", "import_requirement", "export_requirement", "trade_practice",
    "product_eligibility", "recall", "other",
)
PRODUCT_CATEGORIES = ("wine", "spirits", "beer", "non_alcoholic", "hemp_thc", "all")
DIRECTIONS = ("domestic", "import", "export", "any")
LEVELS = ("country", "state", "county", "city")
LEVEL_RANK = {"country": 0, "state": 1, "county": 2, "city": 3}

# Product policy (not legal facts): how often a verified rule must be
# re-checked by a person. Hemp/THC rules change fast, so they are re-checked
# far more often.
DEFAULT_RECHECK_DAYS = 365
HEMP_RECHECK_DAYS = 30


def default_recheck_days(product_category: str) -> int:
    return HEMP_RECHECK_DAYS if product_category == "hemp_thc" else DEFAULT_RECHECK_DAYS


class RulebookError(ValueError):
    """Invalid rule data or an invalid workflow step."""


def parse_decimal(value: Any) -> Optional[Decimal]:
    """Exact Decimal from str/int/Decimal. Floats are rejected (no binary money)."""
    if value is None or value == "":
        return None
    if isinstance(value, bool) or isinstance(value, float):
        raise RulebookError("Legal values must be sent as exact decimal strings, not floats")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise RulebookError("Value is not a valid decimal") from exc
    if not result.is_finite():
        raise RulebookError("Value must be finite")
    return result


def _parse_dt(value: Any) -> Optional[datetime]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _parse_date(value: Any) -> Optional[date]:
    if value in (None, ""):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return date.fromisoformat(str(value)[:10])


def is_https_url(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("https://") and len(value) > 12 \
        and not any(ch.isspace() for ch in value)


@dataclass
class Rule:
    id: str
    rule_key: str
    rule_kind: str
    jurisdiction_code: str
    product_category: str = "all"
    direction: str = "any"
    title: str = ""
    company_id: Optional[str] = None
    value_decimal: Optional[Decimal] = None
    value_unit: Optional[str] = None
    value_text: Optional[str] = None
    value_json: dict = field(default_factory=dict)
    source_url: Optional[str] = None
    last_checked_at: Optional[datetime] = None
    checked_by: Optional[str] = None
    status: str = "unverified"
    recheck_interval_days: int = DEFAULT_RECHECK_DAYS
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    version: int = 1
    supersedes_id: Optional[str] = None
    notes: str = ""

    @classmethod
    def from_row(cls, row: dict) -> "Rule":
        return cls(
            id=str(row.get("id") or ""),
            rule_key=str(row.get("rule_key") or ""),
            rule_kind=str(row.get("rule_kind") or "other"),
            jurisdiction_code=str(row.get("jurisdiction_code") or ""),
            product_category=str(row.get("product_category") or "all"),
            direction=str(row.get("direction") or "any"),
            title=str(row.get("title") or ""),
            company_id=(str(row["company_id"]) if row.get("company_id") else None),
            value_decimal=(None if row.get("value_decimal") is None
                           else Decimal(str(row["value_decimal"]))),
            value_unit=row.get("value_unit"),
            value_text=row.get("value_text"),
            value_json=dict(row.get("value_json") or {}),
            source_url=row.get("source_url"),
            last_checked_at=_parse_dt(row.get("last_checked_at")),
            checked_by=(str(row["checked_by"]) if row.get("checked_by") else None),
            status=str(row.get("status") or "unverified"),
            recheck_interval_days=int(row.get("recheck_interval_days") or DEFAULT_RECHECK_DAYS),
            effective_from=_parse_date(row.get("effective_from")),
            effective_to=_parse_date(row.get("effective_to")),
            version=int(row.get("version") or 1),
            supersedes_id=(str(row["supersedes_id"]) if row.get("supersedes_id") else None),
            notes=str(row.get("notes") or ""),
        )

    def to_public(self, *, now: datetime) -> dict:
        return {
            "id": self.id,
            "rule_key": self.rule_key,
            "rule_kind": self.rule_kind,
            "jurisdiction_code": self.jurisdiction_code,
            "product_category": self.product_category,
            "direction": self.direction,
            "title": self.title,
            "scope": "company" if self.company_id else "shared_seed",
            "value_decimal": None if self.value_decimal is None else str(self.value_decimal),
            "value_unit": self.value_unit,
            "value_text": self.value_text,
            "value_json": self.value_json,
            "source_url": self.source_url,
            "last_checked_at": self.last_checked_at.isoformat() if self.last_checked_at else None,
            "checked_by": self.checked_by,
            "status": self.status,
            "effective_status": effective_status(self, now=now),
            "usable_as_fact": is_usable_as_fact(self, now=now),
            "recheck_interval_days": self.recheck_interval_days,
            "next_recheck_due": (next_recheck_due(self).isoformat()
                                 if next_recheck_due(self) else None),
            "effective_from": self.effective_from.isoformat() if self.effective_from else None,
            "effective_to": self.effective_to.isoformat() if self.effective_to else None,
            "version": self.version,
            "supersedes_id": self.supersedes_id,
            "notes": self.notes,
        }


def next_recheck_due(rule: Rule) -> Optional[datetime]:
    if rule.last_checked_at is None:
        return None
    return rule.last_checked_at + timedelta(days=rule.recheck_interval_days)


def effective_status(rule: Rule, *, now: datetime) -> str:
    """verified | verified_stale | proposed | unverified | needs_source | retired."""
    if rule.status == "verified":
        due = next_recheck_due(rule)
        if due is None or due < now:
            return "verified_stale"
    return rule.status


def is_usable_as_fact(rule: Rule, *, now: datetime, on_date: Optional[date] = None) -> bool:
    if effective_status(rule, now=now) != "verified":
        return False
    if not (is_https_url(rule.source_url) and rule.checked_by and rule.last_checked_at):
        return False
    # With no explicit date (e.g. a historical excise period), judge today.
    on_date = on_date or now.date()
    if rule.effective_from and on_date < rule.effective_from:
        return False
    if rule.effective_to and on_date > rule.effective_to:
        return False
    return True


# ─── Jurisdictions ───────────────────────────────────────────────────────────


def jurisdiction_level(code: str) -> str:
    """Codes: 'US' country, 'US-NY' state, 'US-NY-CO-KINGS' county, 'US-NY-CI-NYC' city."""
    parts = code.split("-")
    if len(parts) == 1:
        return "country"
    if len(parts) == 2:
        return "state"
    if len(parts) >= 4 and parts[2] == "CO":
        return "county"
    if len(parts) >= 4 and parts[2] == "CI":
        return "city"
    raise RulebookError(f"Unrecognized jurisdiction code: {code}")


def jurisdiction_chain(code: str, parents: Optional[dict[str, str]] = None) -> list[str]:
    """Most local first. ``parents`` (from the jurisdictions table) lets a city
    point at its county; otherwise a city/county's parent is its state."""
    jurisdiction_level(code)
    parents = parents or {}
    chain = [code]
    seen = {code}
    current = code
    while True:
        parent = parents.get(current)
        if parent is None:
            parts = current.split("-")
            if len(parts) == 1:
                break
            parent = parts[0] if len(parts) == 2 else "-".join(parts[:2])
        if parent in seen:
            raise RulebookError("Jurisdiction hierarchy has a cycle")
        chain.append(parent)
        seen.add(parent)
        current = parent
    return chain


# ─── Resolution ──────────────────────────────────────────────────────────────


@dataclass
class Resolution:
    rule_key: str
    jurisdiction_code: str
    product_category: str
    rule: Optional[Rule]
    usable: bool
    reason: str
    candidates_considered: int = 0

    def to_public(self, *, now: datetime) -> dict:
        return {
            "rule_key": self.rule_key,
            "jurisdiction_code": self.jurisdiction_code,
            "product_category": self.product_category,
            "usable_as_fact": self.usable,
            "reason": self.reason,
            "rule": self.rule.to_public(now=now) if self.rule else None,
            "lola_statement": lola_statement(self, now=now),
        }


def _abv_matches(rule: Rule, abv_pct: Optional[Decimal]) -> bool:
    low = rule.value_json.get("abv_min_exclusive")
    high = rule.value_json.get("abv_max_inclusive")
    if low is None and high is None:
        return True
    if abv_pct is None:
        return False
    if low is not None and not abv_pct > Decimal(str(low)):
        return False
    if high is not None and not abv_pct <= Decimal(str(high)):
        return False
    return True


def _preference(rule: Rule, *, now: datetime, on_date: Optional[date]) -> tuple:
    # Company rules beat shared seeds; usable verified beats everything else.
    return (
        1 if is_usable_as_fact(rule, now=now, on_date=on_date) else 0,
        1 if rule.company_id else 0,
        {"verified": 3, "proposed": 2, "unverified": 1, "needs_source": 0}.get(rule.status, 0),
        rule.version,
    )


def resolve(
    rules: Iterable[Rule],
    *,
    rule_key: str,
    jurisdiction_code: str,
    product_category: str = "all",
    company_id: Optional[str] = None,
    direction: str = "any",
    abv_pct: Optional[Decimal] = None,
    on_date: Optional[date] = None,
    now: Optional[datetime] = None,
    parents: Optional[dict[str, str]] = None,
) -> Resolution:
    now = now or datetime.now(timezone.utc)
    chain = jurisdiction_chain(jurisdiction_code, parents)
    candidates = [
        r for r in rules
        if r.rule_key == rule_key
        and r.status != "retired"
        and r.product_category in (product_category, "all")
        and r.direction in (direction, "any")
        and (r.company_id is None or r.company_id == company_id)
        and r.jurisdiction_code in chain
        and _abv_matches(r, abv_pct)
    ]
    for code in chain:  # most local first
        at_level = [r for r in candidates if r.jurisdiction_code == code]
        if not at_level:
            continue
        ranked = sorted(at_level, key=lambda r: _preference(r, now=now, on_date=on_date), reverse=True)
        best = ranked[0]
        usable_peers = [r for r in ranked if is_usable_as_fact(r, now=now, on_date=on_date)
                        and r.product_category == best.product_category]
        if len(usable_peers) > 1 and usable_peers[0].company_id == usable_peers[1].company_id:
            return Resolution(rule_key, jurisdiction_code, product_category, best, False,
                              "ambiguous_verified_rules_need_person_review", len(candidates))
        usable = is_usable_as_fact(best, now=now, on_date=on_date)
        reason = "verified" if usable else effective_status(best, now=now)
        return Resolution(rule_key, jurisdiction_code, product_category, best, usable,
                          reason, len(candidates))
    return Resolution(rule_key, jurisdiction_code, product_category, None, False,
                      "no_rule_in_rulebook", 0)


def lola_statement(resolution: Resolution, *, now: Optional[datetime] = None) -> str:
    """Plain-language text Lola may say. Never presents unverified rules as fact."""
    now = now or datetime.now(timezone.utc)
    rule = resolution.rule
    if rule is None:
        return (f"I don't have a rule for '{resolution.rule_key}' in "
                f"{resolution.jurisdiction_code}. A person needs to look this up with the "
                "official regulator before we rely on anything.")
    link = rule.source_url or "the official regulator website"
    if resolution.usable:
        value = _value_text(rule)
        checked = rule.last_checked_at.date().isoformat() if rule.last_checked_at else "unknown"
        return (f"{rule.title or rule.rule_key}: {value}. A person verified this on "
                f"{checked} against {link}.")
    if resolution.reason == "verified_stale":
        return (f"The rule '{rule.title or rule.rule_key}' is past its re-check date. "
                f"A person needs to confirm it again with the official link ({link}) "
                "before we rely on it.")
    if resolution.reason == "needs_source":
        return (f"We have no confirmed value for '{rule.title or rule.rule_key}'. A person "
                f"needs to find it on the official source ({link}) and verify it.")
    noted = _value_text(rule)
    return (f"I have an UNVERIFIED note for '{rule.title or rule.rule_key}' ({noted}). "
            f"This is not confirmed. A person needs to confirm it with the official link "
            f"({link}) before we rely on it.")


def _value_text(rule: Rule) -> str:
    if rule.value_decimal is not None:
        return f"{rule.value_decimal} {rule.value_unit or ''}".strip()
    if rule.value_text:
        return rule.value_text
    if rule.value_json:
        return ", ".join(f"{k}={v}" for k, v in sorted(rule.value_json.items()))
    return "no value recorded"


# ─── Workflow validation ─────────────────────────────────────────────────────


def validate_proposal(payload: dict) -> dict:
    """Validate a person's proposed rule. Returns a clean row (without ids)."""
    rule_kind = payload.get("rule_kind")
    if rule_kind not in RULE_KINDS:
        raise RulebookError("Unknown rule kind")
    category = payload.get("product_category") or "all"
    if category not in PRODUCT_CATEGORIES:
        raise RulebookError("Unknown product category")
    direction = payload.get("direction") or "any"
    if direction not in DIRECTIONS:
        raise RulebookError("Unknown direction")
    rule_key = str(payload.get("rule_key") or "").strip()
    if not (3 <= len(rule_key) <= 120) or not all(c.isalnum() or c in "._" for c in rule_key):
        raise RulebookError("rule_key must be 3-120 letters, digits, dots or underscores")
    code = str(payload.get("jurisdiction_code") or "").strip().upper()
    jurisdiction_level(code)
    title = str(payload.get("title") or "").strip()
    if len(title) < 3:
        raise RulebookError("A title is required")
    source_url = payload.get("source_url")
    if source_url is not None and not is_https_url(source_url):
        raise RulebookError("source_url must be an https:// link to the official source")
    value_decimal = parse_decimal(payload.get("value_decimal"))
    value_json = payload.get("value_json") or {}
    if not isinstance(value_json, dict):
        raise RulebookError("value_json must be an object")
    recheck = payload.get("recheck_interval_days") or default_recheck_days(category)
    recheck = int(recheck)
    if not 1 <= recheck <= 730:
        raise RulebookError("recheck_interval_days must be 1-730")
    if category == "hemp_thc":
        recheck = min(recheck, HEMP_RECHECK_DAYS)
    return {
        "rule_key": rule_key,
        "rule_kind": rule_kind,
        "jurisdiction_code": code,
        "product_category": category,
        "direction": direction,
        "title": title[:200],
        "value_decimal": None if value_decimal is None else str(value_decimal),
        "value_unit": (str(payload["value_unit"])[:40] if payload.get("value_unit") else None),
        "value_text": (str(payload["value_text"])[:2000] if payload.get("value_text") else None),
        "value_json": value_json,
        "source_url": source_url,
        "recheck_interval_days": recheck,
        "effective_from": payload.get("effective_from"),
        "effective_to": payload.get("effective_to"),
        "notes": str(payload.get("notes") or "")[:2000],
    }


def build_verified_version(rule: Rule, *, verifier_id: str, source_url: str,
                           now: datetime, company_id: str,
                           overrides: Optional[dict] = None) -> dict:
    """Return a NEW company row that records a person's verification.

    Seeds and proposals are never edited in place: verifying a shared seed
    creates a company-scoped verified copy that supersedes it, so history is
    kept and other tenants are unaffected.
    """
    if not is_https_url(source_url):
        raise RulebookError("A person must give the https:// official link they checked")
    if rule.status == "retired":
        raise RulebookError("Retired rules cannot be verified")
    if rule.company_id not in (None, company_id):
        raise RulebookError("Rule belongs to another company")
    overrides = overrides or {}
    value_decimal = (parse_decimal(overrides["value_decimal"]) if "value_decimal" in overrides
                     else rule.value_decimal)
    value_text = overrides.get("value_text", rule.value_text)
    value_json = overrides.get("value_json", rule.value_json) or {}
    if value_decimal is None and not value_text and not value_json:
        raise RulebookError("A verified rule needs a value; record the value from the official source")
    return {
        "company_id": company_id,
        "rule_key": rule.rule_key,
        "rule_kind": rule.rule_kind,
        "jurisdiction_code": rule.jurisdiction_code,
        "product_category": rule.product_category,
        "direction": rule.direction,
        "title": rule.title,
        "value_decimal": None if value_decimal is None else str(value_decimal),
        "value_unit": overrides.get("value_unit", rule.value_unit),
        "value_text": value_text,
        "value_json": value_json,
        "source_url": source_url,
        "last_checked_at": now.isoformat(),
        "checked_by": verifier_id,
        "status": "verified",
        "recheck_interval_days": rule.recheck_interval_days,
        "effective_from": overrides.get("effective_from",
                                        rule.effective_from.isoformat() if rule.effective_from else None),
        "effective_to": overrides.get("effective_to",
                                      rule.effective_to.isoformat() if rule.effective_to else None),
        "version": rule.version + 1,
        "supersedes_id": rule.id,
        "notes": str(overrides.get("notes", rule.notes) or "")[:2000],
    }
