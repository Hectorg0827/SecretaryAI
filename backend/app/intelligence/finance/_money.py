"""Shared exact-money helpers for the finance planning modules."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

CENT = Decimal("0.01")
ZERO = Decimal("0")
AGING_BUCKETS = ("current", "days_1_30", "days_31_60", "days_61_90", "days_91_plus", "no_due_date")
OVERDUE_BUCKETS = ("days_1_30", "days_31_60", "days_61_90", "days_91_plus")


def to_decimal(value: Any, label: str, *, allow_negative: bool = False) -> Decimal:
    """Parse a money/quantity value exactly; floats go through str()."""
    if value is None or isinstance(value, bool) or value == "":
        raise ValueError(f"{label} is missing")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{label} is invalid") from exc
    if not result.is_finite():
        raise ValueError(f"{label} is invalid")
    if result < 0 and not allow_negative:
        raise ValueError(f"{label} must not be negative")
    return result


def optional_decimal(value: Any, label: str, *, allow_negative: bool = False) -> Decimal | None:
    if value is None or value == "":
        return None
    return to_decimal(value, label, allow_negative=allow_negative)


def money(value: Decimal | None) -> str | None:
    """Serialize exact money as a 2-decimal string (never a float)."""
    if value is None:
        return None
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def pct(numerator: Decimal, denominator: Decimal) -> str | None:
    if denominator == 0:
        return None
    return str((numerator / denominator * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def to_date(value: Any, label: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} is invalid") from exc


def aging_bucket(due: date | None, as_of: date) -> str:
    if due is None:
        return "no_due_date"
    overdue = (as_of - due).days
    if overdue <= 0:
        return "current"
    if overdue <= 30:
        return "days_1_30"
    if overdue <= 60:
        return "days_31_60"
    if overdue <= 90:
        return "days_61_90"
    return "days_91_plus"


def clean_text(value: Any, limit: int = 120) -> str:
    """Single-line, printable, length-capped text from an external source."""
    text = "".join(ch if ch.isprintable() else " " for ch in str(value or ""))
    return " ".join(text.split())[:limit]


def field(row: Any, name: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def check_currency(currency: Any) -> str:
    if not isinstance(currency, str) or len(currency) != 3 or not currency.isalpha() or not currency.isupper():
        raise ValueError("A confirmed 3-letter currency code is required")
    return currency
