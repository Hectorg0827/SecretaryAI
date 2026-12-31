"""Strategy help: which brands, states and channels to grow, keep or review.

Pure and deterministic. For every segment the caller passes current and
previous-period net sales, gross profit (None when cost is unknown) and
buying vs reachable accounts. Each segment gets a recommendation and a
plain-language reason; the ranking key is shown so nothing is a black box.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

ZERO = Decimal("0")
HUNDRED = Decimal("100")


@dataclass(frozen=True)
class Segment:
    name: str
    net_sales: Decimal
    previous_net_sales: Decimal
    gross_profit: Decimal | None
    buying_accounts: int
    reachable_accounts: int           # accounts active with you in the same scope


@dataclass(frozen=True)
class StrategyPolicy:
    min_margin_pct: Decimal = Decimal("15")
    growth_pct: Decimal = Decimal("10")
    decline_pct: Decimal = Decimal("-15")
    small_share_pct: Decimal = Decimal("2")


def rank_segments(segments: list[Segment], policy: StrategyPolicy = StrategyPolicy()) -> list[dict]:
    total = sum((s.net_sales for s in segments if s.net_sales > 0), ZERO)
    rows = []
    for s in segments:
        growth = HUNDRED * (s.net_sales - s.previous_net_sales) / s.previous_net_sales if s.previous_net_sales > 0 else None
        margin = HUNDRED * s.gross_profit / s.net_sales if s.gross_profit is not None and s.net_sales > 0 else None
        share = HUNDRED * s.net_sales / total if total > 0 and s.net_sales > 0 else ZERO
        coverage = HUNDRED * s.buying_accounts / s.reachable_accounts if s.reachable_accounts else None
        reasons = []
        good_margin = margin is None or margin >= policy.min_margin_pct
        if margin is not None:
            reasons.append(f"margin {margin.quantize(Decimal('0.1'))}%")
        if growth is not None:
            reasons.append(f"sales {growth.quantize(Decimal('0.1'))}% vs the previous period")
        elif s.net_sales > 0:
            reasons.append("new sales this period")
        if coverage is not None:
            reasons.append(f"bought by {coverage.quantize(Decimal('0.1'))}% of reachable accounts")
        if s.net_sales <= 0 and s.previous_net_sales > 0:
            action = "review_drop"
            reasons.insert(0, "stopped selling")
        elif growth is not None and growth <= policy.decline_pct and (not good_margin or share < policy.small_share_pct):
            action = "review_drop"
        elif (growth is None and s.net_sales > 0 or growth is not None and growth >= policy.growth_pct) and good_margin:
            action = "grow"
        elif coverage is not None and coverage < 25 and good_margin and s.net_sales > 0:
            action = "grow"
            reasons.append("room to win more accounts")
        elif growth is not None and growth <= policy.decline_pct:
            action = "fix"
        elif not good_margin:
            action = "fix"
            reasons.append(f"below your {policy.min_margin_pct}% margin target")
        else:
            action = "keep"
        # Rank key: growth (capped) weighted by margin quality and share.
        g = max(min(growth if growth is not None else Decimal("25"), Decimal("100")), Decimal("-100"))
        m = margin if margin is not None else policy.min_margin_pct
        score = g + (m - policy.min_margin_pct) + share
        rows.append({
            "name": s.name, "action": action, "score": score,
            "net_sales": s.net_sales, "previous_net_sales": s.previous_net_sales,
            "growth_pct": growth, "margin_pct": margin, "share_pct": share, "coverage_pct": coverage,
            "why": "; ".join(reasons) or "no sales in either period",
        })
    order = {"grow": 0, "keep": 1, "fix": 2, "review_drop": 3}
    rows.sort(key=lambda r: (order[r["action"]], -r["score"] if r["action"] != "review_drop" else r["score"], r["name"]))
    return rows
