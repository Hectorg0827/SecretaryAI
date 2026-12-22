"""Shared helpers: exact Decimal parsing, text cleaning, money formatting."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional

CENT = Decimal("0.01")
ZERO = Decimal("0")


def field(row: Any, name: str, default: Any = None) -> Any:
    """Read a key from a dict or an attribute from a dataclass."""
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def dec(value: Any) -> Optional[Decimal]:
    """Exact Decimal or None. Floats go through str() so 0.1 stays 0.1."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value).strip()) if not isinstance(value, Decimal) else value
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def money(value: Optional[Decimal]) -> Optional[str]:
    """Serialize money to a 2dp string (half-up); None stays None."""
    if value is None:
        return None
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def qty_str(value: Optional[Decimal]) -> Optional[str]:
    if value is None:
        return None
    normalized = value.normalize()
    # Avoid scientific notation such as 1E+1 for whole numbers.
    return format(normalized, "f")


def pct(part: Optional[Decimal], whole: Optional[Decimal]) -> Optional[str]:
    """Percentage with 1dp, or None when it cannot be computed honestly."""
    if part is None or whole is None or whole == 0:
        return None
    return str((part * 100 / whole).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def clean(text: Any, limit: int) -> str:
    raw = "" if text is None else str(text)
    return " ".join("".join(ch if ch.isprintable() else " " for ch in raw).split())[:limit]


def as_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def split_evenly(total: Decimal, parts: int) -> list[Decimal]:
    """Split ``total`` into ``parts`` cent amounts whose sum is exactly ``total``.

    The leftover cents go to the first shares (deterministic order).
    """
    if parts <= 0:
        return []
    cents = int((total / CENT).to_integral_value(rounding=ROUND_HALF_UP))
    base, extra = divmod(cents, parts)
    return [(Decimal(base + (1 if i < extra else 0)) * CENT) for i in range(parts)]
