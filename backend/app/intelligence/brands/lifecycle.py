"""Brand lifecycle stage (launch, growth, mature, decline) from monthly sales.

Pure and deterministic: the caller supplies net cases per calendar month,
oldest first, and whether the series starts at the beginning of the
observed history (so a first sale in month 0 may be older than the window).
Every stage comes with the numbers and the rule that produced it, plus the
standard recommended actions for that stage. Exact Decimal arithmetic only.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

ZERO = Decimal("0")
HUNDRED = Decimal("100")

STAGES = ("launch", "growth", "mature", "decline", "inactive", "insufficient_history")

# Plain-language recommendations per stage; advice only, never executed.
STAGE_ACTIONS: dict[str, tuple[str, ...]] = {
    "launch": (
        "Track reorders: a launch brand needs repeat buyers, not just first orders.",
        "Ask the supplier for launch support (samples, depletion allowance, tastings).",
        "Focus sales reps on 10-20 best-fit accounts before widening distribution.",
    ),
    "growth": (
        "Protect stock: check weeks of supply and the next container before you run out.",
        "Widen distribution to similar accounts in the states where it is growing.",
        "Ask the supplier for growth funding while the trend is up.",
    ),
    "mature": (
        "Defend shelf space and keep pricing steady; avoid unnecessary discounts.",
        "Look for lost accounts to win back rather than new launches.",
        "Review margin: mature brands should fund the portfolio.",
    ),
    "decline": (
        "Find out why: lost accounts, price, competition or stock-outs.",
        "Cut reorder quantities so slow stock does not pile up.",
        "Agree a plan with the supplier (support, repricing) or review for phase-out.",
    ),
    "inactive": (
        "No sales in the window: confirm whether the brand is still listed.",
        "Sell through any remaining stock before it ages.",
    ),
    "insufficient_history": (
        "Not enough months of sales to judge the trend yet; check again next month.",
    ),
}


@dataclass(frozen=True)
class LifecyclePolicy:
    growth_threshold_pct: Decimal = Decimal("15")
    launch_window_months: int = 6
    min_months: int = 6


@dataclass(frozen=True)
class LifecycleResult:
    stage: str
    last_3_months_cases: Decimal
    prior_3_months_cases: Decimal
    change_3m_pct: Decimal | None
    last_6_months_cases: Decimal | None
    prior_6_months_cases: Decimal | None
    change_6m_pct: Decimal | None
    first_sale_month_index: int | None
    explanation: str
    actions: tuple[str, ...]


def _pct_change(now: Decimal, before: Decimal) -> Decimal | None:
    return HUNDRED * (now - before) / before if before > 0 else None


def classify_lifecycle(
    monthly_cases: list[Decimal],
    *,
    history_starts_in_window: bool = False,
    policy: LifecyclePolicy = LifecyclePolicy(),
    month_to_date_cases: Decimal | None = None,
) -> LifecycleResult:
    """Classify one brand.

    ``monthly_cases`` holds complete calendar months only, oldest first, so a
    partly elapsed month never reads as a fall. ``month_to_date_cases`` (the
    current, incomplete month) is only used to recognise a brand whose first
    sales are this month; it never enters the trend comparison.
    """
    for value in monthly_cases:
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError("Monthly cases must be finite Decimals")
    if policy.growth_threshold_pct <= 0 or policy.min_months < 6:
        raise ValueError("Invalid lifecycle policy")
    months = len(monthly_cases)
    series = [max(value, ZERO) for value in monthly_cases]
    last3 = sum(series[-3:], ZERO)
    prior3 = sum(series[-6:-3], ZERO)
    has_12 = months >= 12
    last6 = sum(series[-6:], ZERO) if has_12 else None
    prior6 = sum(series[-12:-6], ZERO) if has_12 else None
    change3 = _pct_change(last3, prior3)
    change6 = _pct_change(last6, prior6) if has_12 else None
    first = next((index for index, value in enumerate(series) if value > 0), None)

    def result(stage: str, explanation: str) -> LifecycleResult:
        return LifecycleResult(
            stage=stage, last_3_months_cases=last3, prior_3_months_cases=prior3,
            change_3m_pct=change3, last_6_months_cases=last6, prior_6_months_cases=prior6,
            change_6m_pct=change6, first_sale_month_index=first,
            explanation=explanation, actions=STAGE_ACTIONS[stage],
        )

    if months < policy.min_months:
        return result("insufficient_history", f"Only {months} month(s) of sales history are available.")
    if month_to_date_cases is not None and (
            not isinstance(month_to_date_cases, Decimal) or not month_to_date_cases.is_finite()):
        raise ValueError("Month-to-date cases must be a finite Decimal")
    if first is None:
        if month_to_date_cases is not None and month_to_date_cases > 0:
            return result("launch", f"First sales this month after {months} complete month(s) without sales.")
        return result("inactive", f"No sales in the last {months} complete months.")
    threshold = policy.growth_threshold_pct
    # A first sale after at least three observed empty months, inside the
    # launch window, is a launch. A first sale in month 0 may be older than
    # the data, so it is never called a launch unless history starts there.
    recent_start = first >= months - policy.launch_window_months
    if recent_start and (first >= 3 or history_starts_in_window):
        return result(
            "launch",
            f"First sale {months - first} month(s) ago after {first} month(s) without sales.",
        )
    if last3 == ZERO:
        return result("decline", "Sold earlier in the window but nothing in the last 3 months.")
    if change3 is None:
        return result("growth", "Selling in the last 3 months after no sales in the 3 months before.")
    up3, down3 = change3 >= threshold, change3 <= -threshold
    up6 = change6 is not None and change6 >= threshold
    down6 = change6 is not None and change6 <= -threshold
    detail = f"Last 3 months {change3.quantize(Decimal('0.1'))}% vs the 3 months before"
    if change6 is not None:
        detail += f"; last 6 months {change6.quantize(Decimal('0.1'))}% vs the 6 months before"
    if up3 and (change6 is None or not down6):
        return result("growth", f"{detail} (growth threshold {threshold}%).")
    if down3 and (change6 is None or not up6):
        return result("decline", f"{detail} (decline threshold -{threshold}%).")
    if up6 and not down3:
        return result("growth", f"{detail}; the 6-month trend is up.")
    if down6 and not up3:
        return result("decline", f"{detail}; the 6-month trend is down.")
    return result("mature", f"{detail}: within +/-{threshold}%, a steady brand.")
