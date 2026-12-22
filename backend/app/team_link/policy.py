"""Pure Team Link decision rules: privacy, busy mode and opt-in auto-answer.

Default is always "ask the person". Auto-answer only happens when every gate
below says yes, in this order of precedence:

  1. hard-private topics (pay, personal notes)            -> never
  2. company owner limits (never_auto_topics)             -> never
  3. the responder's global auto-answer switch is off     -> never
  4. the responder's "always ask" topics                  -> never
  5. an enabled person+topic rule                         -> auto
  6. a switched-off person scope or topic scope           -> never
  7. an enabled person rule or topic rule                 -> auto
  8. otherwise                                            -> ask
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, Optional

from app.team_link.topics import TOPICS, get_topic

DEFAULT_NEVER_AUTO = ("margins", "pay", "personal")
DEFAULT_BLOCKED = ("pay", "personal")


@dataclass
class CompanyPolicy:
    never_auto_topics: tuple[str, ...] = DEFAULT_NEVER_AUTO
    blocked_topics: tuple[str, ...] = DEFAULT_BLOCKED
    expiry_hours: int = 48
    escalation_enabled: bool = False
    escalation_after_hours: int = 4
    escalation_user_id: Optional[str] = None

    @classmethod
    def from_row(cls, row: Optional[dict]) -> "CompanyPolicy":
        if not row:
            return cls()
        return cls(
            never_auto_topics=tuple(row.get("never_auto_topics") or ()),
            blocked_topics=tuple(row.get("blocked_topics") or ()),
            expiry_hours=int(row.get("expiry_hours") or 48),
            escalation_enabled=bool(row.get("escalation_enabled")),
            escalation_after_hours=int(row.get("escalation_after_hours") or 4),
            escalation_user_id=row.get("escalation_user_id"),
        )

    def topic_blocked(self, topic: str) -> bool:
        return topic in self.blocked_topics or get_topic(topic).hard_private


@dataclass
class Preferences:
    busy_mode: bool = False
    busy_until: Optional[datetime] = None
    private_topics: tuple[str, ...] = ()
    always_ask_topics: tuple[str, ...] = ()
    auto_answer_enabled: bool = True

    @classmethod
    def from_row(cls, row: Optional[dict]) -> "Preferences":
        if not row:
            return cls()
        return cls(
            busy_mode=bool(row.get("busy_mode")),
            busy_until=parse_ts(row.get("busy_until")),
            private_topics=tuple(row.get("private_topics") or ()),
            always_ask_topics=tuple(row.get("always_ask_topics") or ()),
            auto_answer_enabled=row.get("auto_answer_enabled") is not False,
        )

    def is_busy(self, now: datetime) -> bool:
        if not self.busy_mode:
            return False
        return self.busy_until is None or now < self.busy_until

    def is_private(self, topic: str) -> bool:
        return topic in self.private_topics or get_topic(topic).hard_private


@dataclass(frozen=True)
class AutoRule:
    requester_user_id: Optional[str]
    topic: Optional[str]
    enabled: bool = True


@dataclass(frozen=True)
class AutoDecision:
    auto: bool
    reason: str
    rule: Optional[AutoRule] = field(default=None)


def parse_ts(value) -> Optional[datetime]:
    if value is None or isinstance(value, datetime):
        return value
    text = str(value).replace("Z", "+00:00")
    return datetime.fromisoformat(text)


def decide_auto_answer(
    *,
    topic: str,
    requester_user_id: str,
    company: CompanyPolicy,
    prefs: Preferences,
    rules: Iterable[AutoRule],
) -> AutoDecision:
    t = get_topic(topic)
    if t.hard_private:
        return AutoDecision(False, "hard_private_topic")
    if topic in company.never_auto_topics:
        return AutoDecision(False, "company_never_auto")
    if not prefs.auto_answer_enabled:
        return AutoDecision(False, "auto_answer_off")
    if topic in prefs.always_ask_topics or topic in prefs.private_topics:
        return AutoDecision(False, "always_ask_topic")
    rules = list(rules)
    enabled = [r for r in rules if r.enabled]
    for rule in enabled:
        if rule.requester_user_id == requester_user_id and rule.topic == topic:
            return AutoDecision(True, "rule_person_topic", rule)
    # A switched-off person-wide or topic-wide scope ("turn off for Carlos",
    # "turn off for logistics") overrides every broader rule that would
    # otherwise re-authorize it. Only an explicit person+topic rule wins.
    for rule in rules:
        if rule.enabled:
            continue
        if rule.requester_user_id == requester_user_id and rule.topic is None:
            return AutoDecision(False, "person_off")
        if rule.requester_user_id is None and rule.topic == topic:
            return AutoDecision(False, "topic_off")
    for matcher, reason in (
        (lambda r: r.requester_user_id == requester_user_id and r.topic is None, "rule_person"),
        (lambda r: r.requester_user_id is None and r.topic == topic, "rule_topic"),
    ):
        for rule in enabled:
            if matcher(rule):
                return AutoDecision(True, reason, rule)
    return AutoDecision(False, "no_rule")


def validate_topic_list(values: Iterable[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        if value not in TOPICS:
            raise ValueError("Unknown Team Link topic")
        if value not in out:
            out.append(value)
    return out
