"""Learning from one-tap alert actions — deterministic, explainable relevance.

Every tap a person makes on an alert ("Do it", "Edit", "Remind me later",
"Tell me more", "Not relevant") is stored in ``lola_alert_taps``. This module
turns those taps into one relevance weight per company and alert type.

Rules (plain arithmetic, no model, no randomness):

* Only taps from the last ``LOOKBACK_DAYS`` days count.
* Each "Do it" or "Edit" (the person acted) adds ``STEP`` (0.25).
* Each "Not relevant" subtracts ``STEP``.
* "Remind me later" and "Tell me more" are neutral.
* The weight starts at 1.00 and is clamped to [0.25, 2.00].

The weight is used to:

* rank the feed: ``score = priority points x weight`` (ties: newest first);
* reduce frequency: a low-priority or medium-priority item whose type sits at
  the floor weight is held back from the default feed. High-priority and
  urgent items are never held back, and the held-back count is always
  reported, so nothing disappears silently;
* order briefing alerts of the same severity (severity always wins).

All arithmetic is ``Decimal``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Iterable, Mapping

LOOKBACK_DAYS = 90
STEP = Decimal("0.25")
BASE_WEIGHT = Decimal("1.00")
MIN_WEIGHT = Decimal("0.25")
MAX_WEIGHT = Decimal("2.00")

ACTED = frozenset({"do_it", "edit"})
DISMISSED = frozenset({"not_relevant"})
VALID_ACTIONS = frozenset({"do_it", "edit", "snooze", "tell_me_more", "not_relevant"})

PRIORITY_POINTS = {"high": Decimal("3"), "medium": Decimal("2"), "low": Decimal("1")}


@dataclass(frozen=True)
class RelevanceWeight:
    alert_type: str
    weight: Decimal
    acted: int
    dismissed: int
    other: int

    @property
    def at_floor(self) -> bool:
        return self.weight <= MIN_WEIGHT

    def explanation(self) -> str:
        if not (self.acted or self.dismissed):
            return "No feedback yet, so Lola uses the normal ranking."
        parts = []
        if self.acted:
            parts.append(f"acted on {self.acted} time{'s' if self.acted != 1 else ''}")
        if self.dismissed:
            parts.append(
                f"marked not relevant {self.dismissed} time{'s' if self.dismissed != 1 else ''}"
            )
        if self.weight > BASE_WEIGHT:
            effect = "shown higher"
        elif self.weight < BASE_WEIGHT:
            effect = "shown lower and less often" if self.at_floor else "shown lower"
        else:
            effect = "ranked normally"
        return (f"Your team {' and '.join(parts)} in the last {LOOKBACK_DAYS} days, "
                f"so this kind of alert is {effect} (weight {self.weight:.2f}).")

    def to_payload(self) -> dict:
        return {
            "alert_type": self.alert_type,
            "weight": f"{self.weight:.2f}",
            "acted": self.acted,
            "dismissed": self.dismissed,
            "other": self.other,
            "held_back_when_routine": self.at_floor,
            "explanation": self.explanation(),
        }


def _parse_time(raw) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else None
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def compute_weights(taps: Iterable[Mapping], *, now: datetime) -> dict[str, RelevanceWeight]:
    """Fold tap rows into one weight per alert type. Pure and deterministic."""
    cutoff = now - timedelta(days=LOOKBACK_DAYS)
    counts: dict[str, list[int]] = {}
    for tap in taps or []:
        if not isinstance(tap, Mapping):
            continue
        alert_type = tap.get("alert_type")
        action = tap.get("action")
        if not isinstance(alert_type, str) or not alert_type or action not in VALID_ACTIONS:
            continue
        created = _parse_time(tap.get("created_at"))
        if created is None or created < cutoff or created > now:
            continue
        bucket = counts.setdefault(alert_type, [0, 0, 0])
        if action in ACTED:
            bucket[0] += 1
        elif action in DISMISSED:
            bucket[1] += 1
        else:
            bucket[2] += 1
    weights: dict[str, RelevanceWeight] = {}
    for alert_type, (acted, dismissed, other) in counts.items():
        raw = BASE_WEIGHT + STEP * acted - STEP * dismissed
        weight = min(MAX_WEIGHT, max(MIN_WEIGHT, raw))
        weights[alert_type] = RelevanceWeight(alert_type, weight, acted, dismissed, other)
    return weights


def weight_for(weights: Mapping[str, RelevanceWeight], alert_type: str) -> RelevanceWeight:
    return weights.get(alert_type) or RelevanceWeight(alert_type, BASE_WEIGHT, 0, 0, 0)


def score(priority: str, weight: RelevanceWeight) -> Decimal:
    return PRIORITY_POINTS.get(priority, PRIORITY_POINTS["low"]) * weight.weight


def rank_items(
    items: list[dict],
    weights: Mapping[str, RelevanceWeight],
    *,
    type_key: str = "event_type",
    priority_key: str = "priority",
    time_key: str = "created_at",
    is_urgent=lambda item: False,
) -> tuple[list[dict], list[dict]]:
    """Return ``(shown, held_back)``; both sorted by score then newest first.

    Each returned item gets a ``relevance`` block explaining its position.
    """
    decorated = []
    for item in items:
        alert_type = str(item.get(type_key) or "")
        priority = str(item.get(priority_key) or "low")
        w = weight_for(weights, alert_type)
        urgent = bool(is_urgent(item))
        held = w.at_floor and priority != "high" and not urgent
        enriched = dict(item)
        enriched["relevance"] = {
            "weight": f"{w.weight:.2f}",
            "score": f"{score(priority, w):.2f}",
            "explanation": w.explanation(),
            "held_back": held,
        }
        decorated.append((score(priority, w), str(item.get(time_key) or ""), held, enriched))
    # Highest score first; newest first inside a score (ISO strings sort by time).
    decorated.sort(key=lambda row: (row[0], row[1]), reverse=True)
    shown = [row[3] for row in decorated if not row[2]]
    held_back = [row[3] for row in decorated if row[2]]
    return shown, held_back


def load_company_taps(db, company_id: str, *, now: datetime) -> list[dict]:
    """Read this company's recent taps. Raises on storage errors (callers decide)."""
    cutoff = (now - timedelta(days=LOOKBACK_DAYS)).isoformat()
    result = (
        db.table("lola_alert_taps")
        .select("alert_type,action,created_at")
        .eq("company_id", company_id)
        .gte("created_at", cutoff)
        .limit(5000)
        .execute()
    )
    return list(getattr(result, "data", None) or [])


def load_company_weights(db, company_id: str, *, now: datetime) -> dict[str, RelevanceWeight]:
    """Weights for ranking. Never raises: unknown feedback means normal ranking
    (the safe failure is "nothing held back")."""
    try:
        return compute_weights(load_company_taps(db, company_id, now=now), now=now)
    except Exception:
        return {}
