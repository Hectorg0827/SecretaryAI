"""Sales contests: definition checks, live leaderboard and exact payout calculation.

A payout calculated here is a PROPOSAL. Payout records become final only after
a human with approval rights (who did not request them) approves them; this
module never pays anyone and never writes anything.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional

from .common import ZERO, dec, money, qty_str, split_evenly
from .facts import SalesLine
from .scorecards import account_status_changes

METRICS = ("revenue", "cases", "gross_margin", "accounts_sold", "new_accounts", "reactivations")
MONEY_METRICS = frozenset({"revenue", "gross_margin"})
PAYOUT_TYPES = ("rank_prizes", "rate", "per_unit")
MAX_PRIZE = Decimal("1000000")


class ContestError(ValueError):
    """A contest definition or payout rule is invalid."""


@dataclass
class Contest:
    name: str
    metric: str
    start: date
    end: date
    participants: list[str]          # rep keys, e.g. "user:<uuid>"
    brands: list[str] = field(default_factory=list)   # empty = all brands
    payout_rule: dict = field(default_factory=dict)


def _pos_money(value: Any, label: str) -> Decimal:
    amount = dec(value)
    if amount is None or amount < 0 or amount > MAX_PRIZE or amount != amount.quantize(Decimal("0.01")):
        raise ContestError(f"{label} must be a non-negative amount with at most 2 decimals")
    return amount


def validate_contest(contest: Contest) -> Contest:
    if not contest.name.strip():
        raise ContestError("Contest needs a name")
    if contest.metric not in METRICS:
        raise ContestError("metric must be one of: " + ", ".join(METRICS))
    if contest.end < contest.start:
        raise ContestError("Contest end is before its start")
    if (contest.end - contest.start).days > 366:
        raise ContestError("Contest period is longer than one year")
    if not contest.participants:
        raise ContestError("Contest needs at least one participant")
    if len(set(contest.participants)) != len(contest.participants):
        raise ContestError("A participant is listed twice")
    for p in contest.participants:
        if not p.startswith("user:") or len(p) <= 5:
            raise ContestError("Participants must be Lion BI users (user:<id>)")
    rule = contest.payout_rule or {}
    kind = rule.get("type")
    if kind not in PAYOUT_TYPES:
        raise ContestError("payout_rule.type must be one of: " + ", ".join(PAYOUT_TYPES))
    if kind == "rank_prizes":
        prizes = rule.get("prizes")
        if not isinstance(prizes, list) or not 1 <= len(prizes) <= 20:
            raise ContestError("rank_prizes needs 1-20 prizes")
        for i, p in enumerate(prizes):
            _pos_money(p, f"Prize {i + 1}")
    elif kind == "rate":
        if contest.metric not in MONEY_METRICS:
            raise ContestError("A rate payout only applies to revenue or gross_margin contests")
        rate = dec(rule.get("rate"))
        if rate is None or not ZERO < rate <= Decimal("1"):
            raise ContestError("rate must be between 0 and 1 (e.g. 0.02 for 2%)")
        if rule.get("min_threshold") is not None:
            _pos_money(rule.get("min_threshold"), "min_threshold")
    else:  # per_unit
        if contest.metric in MONEY_METRICS:
            raise ContestError("per_unit payouts apply to cases or account-count contests")
        _pos_money(rule.get("amount"), "Per-unit amount")
    if rule.get("cap") is not None:
        _pos_money(rule.get("cap"), "cap")
    return contest


def contest_from_row(row: Mapping[str, Any]) -> Contest:
    def _d(v):
        return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])
    return Contest(
        name=str(row.get("name") or ""), metric=str(row.get("metric") or ""),
        start=_d(row.get("period_start")), end=_d(row.get("period_end")),
        participants=list(row.get("participants") or []), brands=list(row.get("brands") or []),
        payout_rule=dict(row.get("payout_rule") or {}),
    )


def leaderboard(contest: Contest, lines: Iterable[SalesLine]) -> dict:
    """Score every participant; non-participants are ignored."""
    lines = list(lines)
    brand_filter = {b.strip().lower() for b in contest.brands if b.strip()}
    eligible = [
        line for line in lines
        if line.rep_key in contest.participants
        and (not brand_filter or line.brand.lower() in brand_filter)
    ]
    in_period = [line for line in eligible if contest.start <= line.day <= contest.end]
    status = account_status_changes(eligible, contest.start, contest.end)
    scores: dict[str, dict] = {
        p: {"value": ZERO, "complete": True, "accounts": set(), "label": ""} for p in contest.participants
    }
    for line in in_period:
        s = scores[line.rep_key]
        s["label"] = s["label"] or line.rep_label
        s["accounts"].add(line.account_id)
        if contest.metric == "revenue":
            s["value"] += line.revenue
        elif contest.metric == "cases":
            if line.qty is None:
                s["complete"] = False
            else:
                s["value"] += line.qty
        elif contest.metric == "gross_margin":
            if line.cost is None:
                s["complete"] = False
            else:
                s["value"] += line.revenue - line.cost
    for s in scores.values():
        if contest.metric == "accounts_sold":
            s["value"] = Decimal(len(s["accounts"]))
        elif contest.metric == "new_accounts":
            s["value"] = Decimal(sum(1 for a in s["accounts"] if status.get(a) == "new"))
        elif contest.metric == "reactivations":
            s["value"] = Decimal(sum(1 for a in s["accounts"] if status.get(a) == "reactivated"))
    ordered = sorted(scores.items(), key=lambda kv: (-kv[1]["value"], kv[0]))
    rows, rank, prev = [], 0, None
    for position, (rep_key, s) in enumerate(ordered, start=1):
        if prev is None or s["value"] != prev:
            rank = position
            prev = s["value"]
        rows.append({
            "rep_key": rep_key, "rep_label": s["label"] or rep_key,
            "rank": rank,
            "value": money(s["value"]) if contest.metric in MONEY_METRICS else qty_str(s["value"]),
            "value_complete": s["complete"],
        })
    return {
        "metric": contest.metric,
        "period": {"start": contest.start.isoformat(), "end": contest.end.isoformat()},
        "brands": contest.brands, "rows": rows,
        "complete": all(r["value_complete"] for r in rows),
    }


def calculate_payouts(contest: Contest, board: dict) -> dict:
    """Exact payout proposals. Incomplete metric data blocks payouts entirely."""
    validate_contest(contest)
    if not board.get("complete"):
        return {
            "status": "blocked_incomplete_data",
            "reason": "Some sales lines lack the quantity or cost this metric needs; fix the data first.",
            "payouts": [], "total": "0.00",
        }
    rule = contest.payout_rule
    cap: Optional[Decimal] = dec(rule.get("cap")) if rule.get("cap") is not None else None
    rows = board["rows"]
    amounts: dict[str, Decimal] = {r["rep_key"]: ZERO for r in rows}
    basis: dict[str, str] = {}
    if rule["type"] == "rank_prizes":
        prizes = [dec(p) for p in rule["prizes"]]
        # Group tied participants; they share the prizes of the positions they occupy.
        groups: dict[int, list[dict]] = {}
        for r in rows:
            groups.setdefault(r["rank"], []).append(r)
        for rank, members in sorted(groups.items()):
            if Decimal(members[0]["value"]) <= 0:
                continue  # nobody wins a prize for zero
            pool = sum((prizes[i] for i in range(rank - 1, rank - 1 + len(members)) if i < len(prizes)), ZERO)
            for member, share in zip(sorted(members, key=lambda m: m["rep_key"]), split_evenly(pool, len(members))):
                amounts[member["rep_key"]] = share
                basis[member["rep_key"]] = (
                    f"Rank {rank}" + (f" (tied with {len(members) - 1} other)" if len(members) > 1 else "")
                )
    elif rule["type"] == "rate":
        rate = dec(rule["rate"])
        threshold = dec(rule.get("min_threshold")) or ZERO
        for r in rows:
            value = Decimal(r["value"])
            if value > 0 and value >= threshold:
                amounts[r["rep_key"]] = (value * rate).quantize(Decimal("0.01"))
                basis[r["rep_key"]] = f"{rule['rate']} x {r['value']}"
    else:
        unit = dec(rule["amount"])
        for r in rows:
            value = Decimal(r["value"])
            if value > 0:
                amounts[r["rep_key"]] = (value * unit).quantize(Decimal("0.01"))
                basis[r["rep_key"]] = f"{r['value']} x {rule['amount']}"
    payouts = []
    for r in rows:
        amount = amounts[r["rep_key"]]
        capped = cap is not None and amount > cap
        if capped:
            amount = cap
        payouts.append({
            "rep_key": r["rep_key"], "rep_label": r["rep_label"], "rank": r["rank"],
            "metric_value": r["value"], "amount": money(amount),
            "basis": basis.get(r["rep_key"], "No payout earned") + (" (capped)" if capped else ""),
        })
    total = sum((Decimal(p["amount"]) for p in payouts), ZERO)
    return {"status": "proposed", "payouts": payouts, "total": money(total)}
