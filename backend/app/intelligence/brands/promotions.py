"""Promotion and depletion-allowance results: lift, incremental profit and ROI.

Pure and deterministic. The caller supplies cases and net sales for the
promotion period, an equal-length baseline before it and (once the promotion
has ended and the window is complete) an equal-length period after it, which
shows any post-promotion dip (customers stocking up). Exact Decimal math.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

ZERO = Decimal("0")
HUNDRED = Decimal("100")


@dataclass(frozen=True)
class PeriodSales:
    cases: Decimal
    net_sales: Decimal
    # Cost of the cases sold, from each line's own product cost. When given
    # for both baseline and promotion it is used instead of ``unit_cost``, so
    # a changed product mix is costed correctly in each period.
    cost_of_goods: Decimal | None = None


@dataclass(frozen=True)
class PromotionTerms:
    allowance_per_case: Decimal = ZERO   # depletion allowance / discount per case sold
    fixed_cost: Decimal = ZERO           # displays, sampling, ads
    supplier_funded: bool = False        # allowance paid back by the supplier


def promotion_results(
    *, baseline: PeriodSales, promo: PeriodSales, after: PeriodSales | None,
    unit_cost: Decimal | None, terms: PromotionTerms,
) -> dict:
    for value in (baseline.cases, baseline.net_sales, promo.cases, promo.net_sales,
                  terms.allowance_per_case, terms.fixed_cost):
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError("Promotion values must be finite Decimals")
    if terms.allowance_per_case < 0 or terms.fixed_cost < 0:
        raise ValueError("Promotion costs must not be negative")
    gaps: list[str] = []
    incremental_cases = promo.cases - baseline.cases
    lift = HUNDRED * incremental_cases / baseline.cases if baseline.cases > 0 else None
    if lift is None:
        gaps.append("no_baseline_sales")
    allowance_total = terms.allowance_per_case * max(promo.cases, ZERO)
    distributor_cost = terms.fixed_cost + (ZERO if terms.supplier_funded else allowance_total)
    incremental_profit = None
    net_return = None
    roi = None
    if baseline.cost_of_goods is not None and promo.cost_of_goods is not None:
        promo_cogs, base_cogs = promo.cost_of_goods, baseline.cost_of_goods
    elif unit_cost is not None:
        promo_cogs, base_cogs = promo.cases * unit_cost, baseline.cases * unit_cost
    else:
        promo_cogs = base_cogs = None
    if promo_cogs is None:
        gaps.append("unavailable_product_cost")
    else:
        promo_gp = promo.net_sales - promo_cogs
        base_gp = baseline.net_sales - base_cogs
        incremental_profit = promo_gp - base_gp
        # Net sales on invoices are already after any on-invoice discount, so
        # only off-invoice allowances and fixed costs are subtracted here.
        net_return = incremental_profit - distributor_cost
        roi = HUNDRED * net_return / distributor_cost if distributor_cost > 0 else None
    post_dip = None
    if after is None:
        gaps.append("post_period_not_complete")
    elif baseline.cases > 0:
        post_dip = HUNDRED * (after.cases - baseline.cases) / baseline.cases
    if lift is None:
        verdict = "not_measurable"
    elif net_return is not None and net_return > 0 and lift > 0:
        verdict = "worked"
    elif lift > 0:
        verdict = "lifted_volume_not_profit" if net_return is not None else "lifted_volume"
    else:
        verdict = "no_lift"
    return {
        "baseline_cases": baseline.cases, "promo_cases": promo.cases,
        "after_cases": after.cases if after else None,
        "incremental_cases": incremental_cases, "lift_pct": lift,
        "post_period_change_pct": post_dip,
        "allowance_total": allowance_total, "distributor_cost": distributor_cost,
        "incremental_gross_profit": incremental_profit, "net_return": net_return, "roi_pct": roi,
        "verdict": verdict, "gaps": gaps,
    }
