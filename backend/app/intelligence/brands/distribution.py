"""Supplier-view brand distribution and account-level cannibalization.

Pure, deterministic calculations over sale facts the caller has already
read and attributed to brands. A sale fact is (account, brand, item, cases,
net_sales, state). Nothing here reads a provider or writes anything.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

ZERO = Decimal("0")
HUNDRED = Decimal("100")


@dataclass(frozen=True)
class SaleFact:
    account_id: str
    brand: str
    item_id: str
    cases: Decimal          # signed: returns are negative
    net_sales: Decimal      # signed
    state: str = ""         # account's state/territory, "" when unknown


@dataclass
class _BrandPeriodTotals:
    cases: Decimal = ZERO
    net_sales: Decimal = ZERO
    buying_accounts: set[str] = field(default_factory=set)
    cases_by_item: dict[str, Decimal] = field(default_factory=dict)
    cases_by_state: dict[str, Decimal] = field(default_factory=dict)
    accounts_by_state: dict[str, set[str]] = field(default_factory=dict)


def _totals(facts: list[SaleFact], brand: str) -> _BrandPeriodTotals:
    totals = _BrandPeriodTotals()
    for fact in facts:
        if fact.brand != brand:
            continue
        totals.cases += fact.cases
        totals.net_sales += fact.net_sales
        totals.cases_by_item[fact.item_id] = totals.cases_by_item.get(fact.item_id, ZERO) + fact.cases
        state = fact.state or "unknown"
        totals.cases_by_state[state] = totals.cases_by_state.get(state, ZERO) + fact.cases
        if fact.cases > 0:
            totals.buying_accounts.add(fact.account_id)
            totals.accounts_by_state.setdefault(state, set()).add(fact.account_id)
    return totals


def _active_by_state(facts: list[SaleFact]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for fact in facts:
        if fact.cases > 0:
            result.setdefault(fact.state or "unknown", set()).add(fact.account_id)
    return result


def _pct(part: Decimal, whole: Decimal) -> Decimal | None:
    return HUNDRED * part / whole if whole else None


def brand_supplier_view(
    brand: str, current: list[SaleFact], previous: list[SaleFact],
) -> dict:
    """Depletions, distribution points gained/lost and territory coverage."""
    if not brand:
        raise ValueError("Brand is required")
    now, before = _totals(current, brand), _totals(previous, brand)
    gained = sorted(now.buying_accounts - before.buying_accounts)
    lost = sorted(before.buying_accounts - now.buying_accounts)
    active_now = _active_by_state(current)
    states = sorted(set(active_now) | set(now.cases_by_state) | set(before.cases_by_state))
    territories = []
    for state in states:
        buying = len(now.accounts_by_state.get(state, set()))
        active = len(active_now.get(state, set()))
        territories.append({
            "state": state,
            "cases": now.cases_by_state.get(state, ZERO),
            "previous_cases": before.cases_by_state.get(state, ZERO),
            "buying_accounts": buying,
            "active_accounts": active,
            "coverage_pct": _pct(Decimal(buying), Decimal(active)),
        })
    territories.sort(key=lambda row: (-row["cases"], row["state"]))
    items = sorted(set(now.cases_by_item) | set(before.cases_by_item))
    return {
        "brand": brand,
        "depletions_cases": now.cases,
        "previous_depletions_cases": before.cases,
        "depletion_change_pct": _pct(now.cases - before.cases, before.cases) if before.cases > 0 else None,
        "net_sales": now.net_sales,
        "previous_net_sales": before.net_sales,
        "distribution_points": len(now.buying_accounts),
        "previous_distribution_points": len(before.buying_accounts),
        "accounts_gained": gained,
        "accounts_lost": lost,
        "territories": territories,
        "items": [
            {"item_id": item, "cases": now.cases_by_item.get(item, ZERO),
             "previous_cases": before.cases_by_item.get(item, ZERO)}
            for item in items
        ],
    }


# ── Cannibalization ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CannibalizationPolicy:
    min_shared_accounts: int = 3
    # Brand B must fall this many percentage points more in accounts that
    # took up brand A than in its other accounts before a pair is flagged.
    min_excess_decline_pts: Decimal = Decimal("20")


def _cases_by_account(facts: list[SaleFact]) -> dict[str, dict[str, Decimal]]:
    result: dict[str, dict[str, Decimal]] = {}
    for fact in facts:
        by_brand = result.setdefault(fact.brand, {})
        by_brand[fact.account_id] = by_brand.get(fact.account_id, ZERO) + fact.cases
    return result


def cannibalization_pairs(
    current: list[SaleFact], previous: list[SaleFact],
    policy: CannibalizationPolicy = CannibalizationPolicy(),
) -> list[dict]:
    """Brand pairs where A's gains in an account coincide with B's losses there.

    For each ordered pair (A gaining, B losing) over accounts that bought B in
    the previous period: substituted cases = sum of min(A gain, B loss) per
    account. B's change in accounts where A grew is compared with B's change in
    its other accounts (the control); only a clearly larger fall is flagged.
    """
    if policy.min_shared_accounts < 1:
        raise ValueError("min_shared_accounts must be at least 1")
    now, before = _cases_by_account(current), _cases_by_account(previous)
    brands = sorted(set(now) | set(before))
    pairs = []
    for b in brands:
        b_before = {acct: qty for acct, qty in before.get(b, {}).items() if qty > 0}
        if not b_before:
            continue
        b_now = now.get(b, {})
        for a in brands:
            if a == b:
                continue
            a_now, a_before = now.get(a, {}), before.get(a, {})
            shared, substituted = [], ZERO
            for acct, b_prev in b_before.items():
                a_gain = a_now.get(acct, ZERO) - a_before.get(acct, ZERO)
                b_loss = b_prev - b_now.get(acct, ZERO)
                if a_gain > 0:
                    shared.append(acct)
                    if b_loss > 0:
                        substituted += min(a_gain, b_loss)
            if len(shared) < policy.min_shared_accounts or substituted <= 0:
                continue
            control = [acct for acct in b_before if acct not in shared]
            b_prev_shared = sum((b_before[acct] for acct in shared), ZERO)
            b_now_shared = sum((b_now.get(acct, ZERO) for acct in shared), ZERO)
            change_shared = HUNDRED * (b_now_shared - b_prev_shared) / b_prev_shared
            change_control = None
            if control:
                b_prev_control = sum((b_before[acct] for acct in control), ZERO)
                b_now_control = sum((b_now.get(acct, ZERO) for acct in control), ZERO)
                change_control = HUNDRED * (b_now_control - b_prev_control) / b_prev_control
            excess = change_control - change_shared if change_control is not None else None
            flagged = excess is not None and excess >= policy.min_excess_decline_pts
            pairs.append({
                "gaining_brand": a,
                "losing_brand": b,
                "shared_accounts": len(shared),
                "substituted_cases": substituted,
                "share_of_losing_brand_pct": HUNDRED * substituted / b_prev_shared,
                "losing_change_in_shared_accounts_pct": change_shared,
                "losing_change_in_other_accounts_pct": change_control,
                "excess_decline_pts": excess,
                "likely_cannibalization": flagged,
                "explanation": _explain(a, b, len(shared), substituted, change_shared, change_control, flagged),
            })
    pairs.sort(key=lambda row: (not row["likely_cannibalization"], -row["substituted_cases"],
                                row["gaining_brand"], row["losing_brand"]))
    return pairs


def _explain(a, b, shared, substituted, change_shared, change_control, flagged) -> str:
    text = (f"In {shared} account(s) where {a} grew, {b} changed "
            f"{change_shared.quantize(Decimal('0.1'))}% ({substituted.normalize():f} case(s) "
            f"plausibly switched)")
    if change_control is None:
        return text + "; no other accounts to compare, so this is not confirmed."
    text += f", versus {change_control.quantize(Decimal('0.1'))}% in {b}'s other accounts"
    return text + (": likely cannibalization." if flagged else ": not clearly different, so probably not cannibalization.")
