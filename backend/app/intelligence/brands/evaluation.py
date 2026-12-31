"""New supplier / new brand evaluation: accept, develop or pass, explained.

Five factors, each scored 0-100 with the reason written out:
portfolio fit, margin, market readiness, competition and supplier
reliability. Connected-data inputs (the current range's price bands and
median margin, the supplier's recorded history) are passed in by the caller;
the rest is what the user entered about the candidate. Exact Decimal math.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

ZERO = Decimal("0")
HUNDRED = Decimal("100")

DEFAULT_WEIGHTS = {
    "portfolio_fit": Decimal("0.20"),
    "margin": Decimal("0.25"),
    "market_readiness": Decimal("0.20"),
    "competition": Decimal("0.15"),
    "supplier_reliability": Decimal("0.20"),
}
READINESS_ITEMS = {
    "label_approved": "Label approval (COLA) in hand",
    "state_registrations_ready": "Brand registered in the states you sell",
    "samples_available": "Samples available for sales calls",
    "supplier_marketing_support": "Supplier committed marketing or depletion support",
    "pricing_confirmed": "Supplier price list confirmed in writing",
}


@dataclass(frozen=True)
class Candidate:
    name: str
    group: str                          # brand family / category it would sit in
    landed_cost_per_case: Decimal
    planned_price_per_case: Decimal
    competitor_count: int               # similar brands already in the target accounts
    readiness: dict[str, bool]


@dataclass(frozen=True)
class PortfolioContext:
    groups: dict[str, list[str]]        # group -> price bands its active SKUs cover
    price_band_edges: tuple[Decimal, Decimal] | None
    median_margin_pct: Decimal | None
    min_margin_pct: Decimal
    supplier_score: Decimal | None      # composite from recorded history, None if new


def _clamp(value: Decimal) -> Decimal:
    return max(ZERO, min(HUNDRED, value))


def evaluate_candidate(candidate: Candidate, ctx: PortfolioContext,
                       weights: dict[str, Decimal] | None = None) -> dict:
    weights = weights or DEFAULT_WEIGHTS
    if set(weights) != set(DEFAULT_WEIGHTS) or sum(weights.values(), ZERO) != Decimal("1"):
        raise ValueError("Evaluation weights must cover every factor and add up to 1")
    if candidate.planned_price_per_case <= 0 or candidate.landed_cost_per_case < 0:
        raise ValueError("Price must be positive and cost must not be negative")
    if candidate.competitor_count < 0:
        raise ValueError("Competitor count must not be negative")
    factors: dict[str, dict] = {}
    blockers: list[str] = []
    fixable: list[str] = []

    # Portfolio fit
    band = None
    if ctx.price_band_edges:
        low, high = ctx.price_band_edges
        price = candidate.planned_price_per_case
        band = "value" if price < low else "premium" if price >= high else "mid"
    covered = ctx.groups.get(candidate.group)
    if covered is None:
        fit, why = Decimal("60"), f"'{candidate.group}' is a new group for you: diversifies, but there is no customer base yet."
    elif band and band not in covered:
        fit, why = Decimal("100"), f"Fills an empty {band} price band in '{candidate.group}'."
    elif band:
        fit, why = Decimal("35"), f"'{candidate.group}' already has {band}-priced products: risk of taking sales from them."
    else:
        fit, why = Decimal("50"), "Not enough priced products to judge where it fits."
    factors["portfolio_fit"] = {"score": fit, "why": why}

    # Margin
    margin = HUNDRED * (candidate.planned_price_per_case - candidate.landed_cost_per_case) / candidate.planned_price_per_case
    if margin < ctx.min_margin_pct:
        score = ZERO
        why = f"Margin {margin.quantize(Decimal('0.1'))}% is below your {ctx.min_margin_pct}% minimum."
        blockers.append("margin_below_minimum")
    else:
        target = ctx.median_margin_pct if ctx.median_margin_pct is not None else ctx.min_margin_pct + 10
        span = max(target + 5 - ctx.min_margin_pct, Decimal("1"))
        score = _clamp(HUNDRED * (margin - ctx.min_margin_pct) / span)
        ref = "your current median" if ctx.median_margin_pct is not None else "your minimum plus 10 points"
        why = f"Margin {margin.quantize(Decimal('0.1'))}% vs {ref} of {target.quantize(Decimal('0.1'))}%."
    factors["margin"] = {"score": score, "why": why, "margin_pct": margin}

    # Market readiness
    done = [key for key in READINESS_ITEMS if candidate.readiness.get(key)]
    missing = [READINESS_ITEMS[key] for key in READINESS_ITEMS if not candidate.readiness.get(key)]
    readiness = HUNDRED * len(done) / len(READINESS_ITEMS)
    for key in ("label_approved", "state_registrations_ready"):
        if not candidate.readiness.get(key):
            fixable.append(key)
    factors["market_readiness"] = {
        "score": readiness,
        "why": "Ready: everything is in place." if not missing else "Still missing: " + "; ".join(missing) + ".",
    }

    # Competition
    comp = _clamp(HUNDRED - Decimal(15) * candidate.competitor_count)
    factors["competition"] = {
        "score": comp,
        "why": f"{candidate.competitor_count} similar brand(s) already compete for the same accounts.",
    }

    # Supplier reliability
    if ctx.supplier_score is None:
        rel, why = Decimal("50"), "New supplier: no delivery history recorded yet, scored neutral."
    else:
        rel, why = _clamp(ctx.supplier_score), f"Recorded delivery score {ctx.supplier_score.quantize(Decimal('0.1'))}/100."
    factors["supplier_reliability"] = {"score": rel, "why": why}

    total = sum((factors[key]["score"] * weights[key] for key in weights), ZERO)
    if blockers or total < 50:
        decision = "pass"
    elif fixable or total < 70:
        decision = "develop"
    else:
        decision = "accept"
    reason = {
        "pass": "Pass: " + ("margin is below your minimum." if blockers else "the overall score is under 50."),
        "develop": "Develop: promising, but " + (
            "label or state registration must be finished first." if fixable else "the score is between 50 and 70."
        ),
        "accept": "Accept: scores 70 or more with nothing blocking.",
    }[decision]
    return {
        "candidate": candidate.name, "decision": decision, "decision_reason": reason,
        "total_score": total, "price_band": band, "factors": factors,
        "weights": weights, "blockers": blockers, "to_finish": fixable,
    }
