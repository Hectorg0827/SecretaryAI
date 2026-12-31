"""
What each AI model costs, and the exact cost of one AI call.

Prices are US dollars per million tokens, which is the same number as
micro-dollars (millionths of a dollar) per token. All math is exact Decimal;
a call's cost is rounded UP to a whole micro-dollar so spend is never
understated.

Sources (checked 2026-12-24):
  https://platform.claude.com/docs/en/about-claude/pricing
  https://developers.openai.com/api/docs/pricing
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

log = logging.getLogger(__name__)

MICRO_USD = Decimal("1000000")


@dataclass(frozen=True)
class ModelPrice:
    input: Decimal
    output: Decimal
    cache_write: Decimal
    cache_read: Decimal


@dataclass(frozen=True)
class TokenUsage:
    """input_tokens excludes cached tokens, as Anthropic reports it."""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0


def _price(inp: str, out: str, write: str, read: str) -> ModelPrice:
    return ModelPrice(Decimal(inp), Decimal(out), Decimal(write), Decimal(read))


# Matched by the longest prefix, so dated releases find their family.
MODEL_PRICES: dict[str, ModelPrice] = {
    "claude-haiku-4-5": _price("1", "5", "1.25", "0.10"),
    "claude-haiku-5-5": _price("0.10", "0.50", "0.125", "0.01"),
    "claude-sonnet-4-5": _price("3", "15", "3.75", "0.30"),
    "claude-sonnet-4-6": _price("3", "15", "3.75", "0.30"),
    "claude-sonnet-5-5": _price("2", "10", "2.50", "0.10"),
    "claude-sonnet-5-6": _price("2", "10", "2.50", "0.10"),
    "claude-opus-5-6": _price("4", "20", "5", "0.20"),
    "gpt-6.2-sol": _price("2", "10", "2.50", "0.10"),
    "gpt-6.1-terra": _price("1", "5", "1.25", "0.05"),
    "gpt-6-luna": _price("0.10", "0.50", "0.125", "0.01"),
}
# Models that charge more once the whole prompt passes a size.
LONG_PROMPT_PRICES: dict[str, tuple[int, ModelPrice]] = {
    "claude-haiku-5-5": (100_000, _price("0.50", "2.50", "0.625", "0.05")),
    "gpt-6.2-sol": (272_000, _price("4", "15", "5", "0.20")),
    "gpt-6.1-terra": (272_000, _price("2", "7.50", "2.50", "0.10")),
    "gpt-6-luna": (272_000, _price("0.20", "0.75", "0.25", "0.02")),
}
# An unlisted model is charged at more than any price above, so a missing entry
# can never make spend look small.
UNKNOWN_MODEL_PRICE = _price("15", "75", "18.75", "1.50")


def _family(model: str) -> str | None:
    matches = [name for name in MODEL_PRICES if model == name or model.startswith(f"{name}-")]
    return max(matches, key=len) if matches else None


def cost_micro_usd(model: str, usage: TokenUsage) -> int:
    """Exact cost of one call in whole micro-dollars, rounded up."""
    family = _family(model)
    if family is None:
        log.warning("AI model has no price entry; using the highest price")
        price = UNKNOWN_MODEL_PRICE
    else:
        price = MODEL_PRICES[family]
        if family in LONG_PROMPT_PRICES:
            limit, long_price = LONG_PROMPT_PRICES[family]
            prompt = usage.input_tokens + usage.cache_write_tokens + usage.cache_read_tokens
            if prompt > limit:
                price = long_price
    total = (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_write_tokens * price.cache_write
        + usage.cache_read_tokens * price.cache_read
    )
    return int(total.to_integral_value(rounding=ROUND_CEILING))
