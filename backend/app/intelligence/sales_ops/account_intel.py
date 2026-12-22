"""Account intelligence: why an account dropped, win-back and upsell ideas,
and dormant-account alerts with a drafted follow-up.

Explanations are pattern labels over invoice lines, stated with the numbers
behind them. They are hypotheses for a rep to confirm with the customer, not
facts about the customer's intentions. Follow-ups are drafts only.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable, Optional

from .common import ZERO, clean, money, pct
from .facts import SalesLine

DROP_THRESHOLD = Decimal("0.25")       # recent revenue at least 25% below prior
CATEGORY_SHARE = Decimal("0.20")       # a category worth >=20% of prior revenue
DORMANT_MIN_DAYS = 60


def _window(lines: list[SalesLine], start: date, end: date) -> list[SalesLine]:
    return [l for l in lines if start <= l.day <= end]


def _summary(lines: list[SalesLine]) -> dict:
    by_cat: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for l in lines:
        by_cat[l.category or "uncategorized"] += l.revenue
    return {
        "revenue": sum((l.revenue for l in lines), ZERO),
        "orders": len({l.invoice_id for l in lines}),
        "items": {l.item_id for l in lines},
        "categories": dict(by_cat),
    }


def explain_account(lines: list[SalesLine], account_id: str, today: date, window_days: int = 90) -> dict:
    mine = [l for l in lines if l.account_id == account_id]
    recent_start = today - timedelta(days=window_days - 1)
    prior_end = recent_start - timedelta(days=1)
    prior_start = prior_end - timedelta(days=window_days - 1)
    recent, prior = _summary(_window(mine, recent_start, today)), _summary(_window(mine, prior_start, prior_end))
    name = mine[0].account_name if mine else account_id
    out = {
        "account_id": account_id, "account_name": name,
        "recent": {"start": recent_start.isoformat(), "end": today.isoformat(),
                   "revenue": money(recent["revenue"]), "orders": recent["orders"], "skus": len(recent["items"])},
        "prior": {"start": prior_start.isoformat(), "end": prior_end.isoformat(),
                  "revenue": money(prior["revenue"]), "orders": prior["orders"], "skus": len(prior["items"])},
        "change_pct": pct(recent["revenue"] - prior["revenue"], prior["revenue"]),
        "dropped": False, "reasons": [],
    }
    if prior["revenue"] <= 0:
        out["reasons"].append({"code": "no_prior_sales", "text": "No sales in the earlier period to compare with."})
        return out
    if recent["revenue"] > prior["revenue"] * (1 - DROP_THRESHOLD):
        return out
    out["dropped"] = True
    lost = [
        (cat, rev) for cat, rev in prior["categories"].items()
        if rev >= prior["revenue"] * CATEGORY_SHARE and recent["categories"].get(cat, ZERO) == 0
    ]
    for cat, rev in sorted(lost, key=lambda x: (-x[1], x[0])):
        out["reasons"].append({"code": "lost_category", "category": cat,
                               "text": f"Stopped buying {cat} (was {money(rev)} in the earlier period)."})
    if recent["orders"] == 0:
        out["reasons"].append({"code": "losing_account", "text": "No orders at all in the recent period."})
    elif recent["orders"] <= prior["orders"] / 2:
        out["reasons"].append({"code": "losing_account",
                               "text": f"Ordering much less often ({recent['orders']} orders vs {prior['orders']})."})
    elif len(recent["items"]) <= len(prior["items"]) * Decimal("0.7"):
        out["reasons"].append({"code": "consolidating",
                               "text": f"Still ordering, but fewer products ({len(recent['items'])} vs "
                                       f"{len(prior['items'])}); they may be buying the rest elsewhere."})
    if not out["reasons"]:
        out["reasons"].append({"code": "smaller_orders", "text": "Same products and frequency, but smaller orders."})
    return out


def suggestions(lines: list[SalesLine], account_id: str, today: date, window_days: int = 90, limit: int = 3) -> dict:
    mine = [l for l in lines if l.account_id == account_id]
    recent_start = today - timedelta(days=window_days - 1)
    recent_brands = {l.brand for l in mine if l.day >= recent_start and l.brand}
    ever_brands = Counter(l.brand for l in mine if l.brand)
    win_back = [{"brand": b, "text": f"Used to buy {b}; offer it again."}
                for b, _ in sorted(ever_brands.items(), key=lambda kv: (-kv[1], kv[0])) if b not in recent_brands][:limit]
    me = mine[0] if mine else None
    peers: Counter = Counter()
    if me is not None:
        peer_accounts: dict[str, set[str]] = defaultdict(set)
        for l in lines:
            if l.account_id == account_id or l.day < recent_start or not l.brand:
                continue
            if (me.territory and l.territory == me.territory) or (me.state and l.state == me.state):
                peer_accounts[l.brand].add(l.account_id)
        for brand, accts in peer_accounts.items():
            if brand not in ever_brands:
                peers[brand] = len(accts)
    upsell = [{"brand": b, "peer_accounts": n,
               "text": f"{n} similar account{'s' if n != 1 else ''} nearby buy {b}; this one does not."}
              for b, n in sorted(peers.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]
    return {"account_id": account_id, "win_back": win_back, "upsell": upsell,
            "basis": "Suggestions from this company's own invoices; confirm fit with the customer."}


def dormant_accounts(lines: list[SalesLine], today: date) -> list[dict]:
    days_by_acct: dict[str, list[date]] = defaultdict(list)
    names: dict[str, str] = {}
    for l in lines:
        days_by_acct[l.account_id].append(l.day)
        names.setdefault(l.account_id, l.account_name)
    out = []
    for acct, days in days_by_acct.items():
        uniq = sorted(set(days))
        last = uniq[-1]
        gaps = [(b - a).days for a, b in zip(uniq, uniq[1:])]
        cycle: Optional[int] = (sum(gaps) // len(gaps)) if gaps else None
        threshold = max(DORMANT_MIN_DAYS, 2 * cycle) if cycle else DORMANT_MIN_DAYS
        silent = (today - last).days
        if silent > threshold:
            out.append({"account_id": acct, "account_name": names[acct], "last_order": last.isoformat(),
                        "days_since_order": silent, "usual_cycle_days": cycle, "threshold_days": threshold})
    out.sort(key=lambda r: (-r["days_since_order"], r["account_id"]))
    return out


def draft_follow_up(account_name: str, last_order: str, brands: list[str], rep_name: str = "") -> dict:
    mention = f" We have fresh stock of {', '.join(clean(b, 60) for b in brands[:3])}." if brands else ""
    body = (f"Hi {clean(account_name, 120) or 'there'},\n\nIt has been a while since your last order "
            f"({last_order}), and I wanted to check in.{mention} Is there anything you need for the "
            f"coming weeks?\n\nBest regards,\n{clean(rep_name, 80) or 'Your sales rep'}")
    return {"subject": "Checking in", "body": body, "status": "draft_requires_approval"}
