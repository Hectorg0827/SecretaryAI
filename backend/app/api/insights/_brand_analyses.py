"""Brand, portfolio and purchasing analyses over a loaded ``BrandDataset``.

Shared by the insight endpoints and Lola's read-only tools so both give the
same numbers. Every function is deterministic over its inputs and returns a
JSON-ready dict; Decimals are rounded only here, for display.
"""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from decimal import Decimal

from app.api.insights._brand_data import (
    BrandDataset, last_completed_quarter, month_starts, num, previous_quarter, quarter_bounds,
)
from app.intelligence.brands.distribution import (
    CannibalizationPolicy, SaleFact, brand_supplier_view, cannibalization_pairs,
)
from app.intelligence.brands.lifecycle import LifecyclePolicy, classify_lifecycle
from app.intelligence.brands.promotions import PeriodSales, PromotionTerms, promotion_results
from app.intelligence.brands.strategy import Segment, StrategyPolicy, rank_segments
from app.intelligence.portfolio.health import (
    HealthPolicy, SkuActivity, classify_skus, concentration, range_gaps,
)

ZERO = Decimal("0")


def _sale_facts(facts) -> list[SaleFact]:
    return [SaleFact(f.account_id, f.brand, f.item_id, f.cases, f.net_sales, f.state) for f in facts]


def _brand_suppliers(ds: BrandDataset) -> dict[str, list[str]]:
    result: dict[str, set[str]] = {}
    for item_id, brand in ds.brand_of.items():
        supplier = ds.supplier_of.get(item_id)
        if supplier:
            result.setdefault(brand, set()).add(supplier)
    return {brand: sorted(values) for brand, values in result.items()}


# ── 1. Lifecycle ─────────────────────────────────────────────────────────────


def lifecycle_report(ds: BrandDataset, *, months: int, growth_threshold_pct: int = 15) -> dict:
    # Trends use complete calendar months only: the current month is partly
    # elapsed and would otherwise read as a fall early in the month.
    current_month = (ds.today.year, ds.today.month)
    starts = month_starts(ds.today.replace(day=1) - timedelta(days=1), months)
    index = {(s.year, s.month): i for i, s in enumerate(starts)}
    series: dict[str, list[Decimal]] = {}
    month_to_date: dict[str, Decimal] = {}
    sales: dict[str, Decimal] = {}
    for fact in ds.facts:
        key = (fact.day.year, fact.day.month)
        if key == current_month:
            series.setdefault(fact.brand, [ZERO] * months)
            month_to_date[fact.brand] = month_to_date.get(fact.brand, ZERO) + fact.cases
        else:
            position = index.get(key)
            if position is None:
                continue
            series.setdefault(fact.brand, [ZERO] * months)[position] += fact.cases
        sales[fact.brand] = sales.get(fact.brand, ZERO) + fact.net_sales
    for item_id, product in ds.catalog.items():
        if product.stock:
            series.setdefault(ds.brand_of[item_id], [ZERO] * months)
    policy = LifecyclePolicy(growth_threshold_pct=Decimal(growth_threshold_pct))
    suppliers = _brand_suppliers(ds)
    brands = []
    counts: dict[str, int] = {}
    for brand, values in series.items():
        result = classify_lifecycle(values, policy=policy, month_to_date_cases=month_to_date.get(brand, ZERO))
        counts[result.stage] = counts.get(result.stage, 0) + 1
        brands.append({
            "brand": brand, "stage": result.stage, "explanation": result.explanation,
            "recommended_actions": list(result.actions),
            "monthly_cases": [num(v) for v in values],
            "month_to_date_cases": num(month_to_date.get(brand, ZERO)),
            "last_3_months_cases": num(result.last_3_months_cases),
            "prior_3_months_cases": num(result.prior_3_months_cases),
            "change_3m_pct": num(result.change_3m_pct, 1), "change_6m_pct": num(result.change_6m_pct, 1),
            "net_sales": num(sales.get(brand, ZERO)), "suppliers": suppliers.get(brand, []),
        })
    order = {"decline": 0, "launch": 1, "growth": 2, "mature": 3, "inactive": 4, "insufficient_history": 5}
    brands.sort(key=lambda b: (order[b["stage"]], -(b["net_sales"] or 0), b["brand"]))
    return {"months": [s.isoformat() for s in starts], "current_month_excluded_from_trend": True,
            "oldest_month_fully_read": ds.window_start <= starts[0],
            "stage_counts": counts, "brands": brands, "basis": ds.basis()}


# ── 2. Supplier view / quarterly review pack ─────────────────────────────────


def _customer_name(ds: BrandDataset, account: str) -> str:
    return ds.customers.get(account, {}).get("name") or account


def supplier_review(ds: BrandDataset, *, year: int | None = None, quarter: int | None = None,
                    supplier: str | None = None, brand: str | None = None) -> dict:
    if year is None or quarter is None:
        year, quarter = last_completed_quarter(ds.today)
    start, end = quarter_bounds(year, quarter)
    py, pq = previous_quarter(year, quarter)
    pstart, pend = quarter_bounds(py, pq)
    current = _sale_facts(ds.facts_between(start, end))
    previous = _sale_facts(ds.facts_between(pstart, pend))
    suppliers = _brand_suppliers(ds)
    brands = sorted({f.brand for f in current} | {f.brand for f in previous})
    if supplier:
        key = " ".join(supplier.split()).casefold()
        canonical = sorted({s for names in suppliers.values() for s in names if s.casefold() == key})
        supplier = canonical[0] if canonical else " ".join(supplier.split())
        brands = [b for b in brands if key in {s.casefold() for s in suppliers.get(b, [])}]
    if brand:
        brands = [b for b in brands if b.casefold() == brand.strip().casefold()]
    window_ok = pstart >= ds.window_start
    names = {item_id: p.name for item_id, p in ds.catalog.items()}
    rows = []
    for name in brands:
        view = brand_supplier_view(name, current, previous)
        rows.append({
            "brand": name, "suppliers": suppliers.get(name, []),
            "depletions_cases": num(view["depletions_cases"]),
            "previous_depletions_cases": num(view["previous_depletions_cases"]),
            "depletion_change_pct": num(view["depletion_change_pct"], 1),
            "net_sales": num(view["net_sales"]), "previous_net_sales": num(view["previous_net_sales"]),
            "distribution_points": view["distribution_points"],
            "previous_distribution_points": view["previous_distribution_points"],
            "accounts_gained": [_customer_name(ds, a) for a in view["accounts_gained"]],
            "accounts_lost": [_customer_name(ds, a) for a in view["accounts_lost"]],
            "territories": [{**t, "cases": num(t["cases"]), "previous_cases": num(t["previous_cases"]),
                             "coverage_pct": num(t["coverage_pct"], 1)} for t in view["territories"]],
            "items": [{"item_id": i["item_id"], "name": names.get(i["item_id"], i["item_id"]),
                       "cases": num(i["cases"]), "previous_cases": num(i["previous_cases"])}
                      for i in view["items"]],
        })
    rows.sort(key=lambda r: (-(r["depletions_cases"] or 0), r["brand"]))
    label = f"{year} Q{quarter}"
    pack = {
        "quarter": label, "period": {"start": start.isoformat(), "end": end.isoformat()},
        "previous_period": {"start": pstart.isoformat(), "end": pend.isoformat()},
        "previous_quarter_fully_read": window_ok, "quarter_complete": end < ds.today,
        "supplier": supplier, "brands": rows,
        "basis": ds.basis(),
    }
    pack["markdown"] = review_markdown(pack)
    pack["csv"] = review_csv(pack)
    return pack


def review_markdown(pack: dict) -> str:
    who = pack["supplier"] or "our suppliers"
    lines = [f"# Quarterly brand review: {pack['quarter']}", "",
             f"Here is what we did with your brands this quarter ({pack['period']['start']} to "
             f"{pack['period']['end']}), prepared for {who}.", ""]
    if not pack["brands"]:
        lines.append("No sales of these brands were recorded in this quarter or the one before.")
    for row in pack["brands"]:
        change = row["depletion_change_pct"]
        lines += [
            f"## {row['brand']}", "",
            f"- Depletions: {row['depletions_cases']} cases (previous quarter {row['previous_depletions_cases']}"
            + (f", {change:+}%)" if change is not None else ")"),
            f"- Distribution points: {row['distribution_points']} accounts "
            f"(previous quarter {row['previous_distribution_points']})",
            f"- New accounts: {len(row['accounts_gained'])}"
            + (f" ({', '.join(row['accounts_gained'][:10])})" if row["accounts_gained"] else ""),
            f"- Accounts that did not reorder: {len(row['accounts_lost'])}"
            + (f" ({', '.join(row['accounts_lost'][:10])})" if row["accounts_lost"] else ""),
        ]
        if row["territories"]:
            lines.append("- By territory: " + "; ".join(
                f"{t['state']}: {t['cases']} cases, {t['buying_accounts']} of {t['active_accounts']} accounts"
                + (f" ({t['coverage_pct']}%)" if t["coverage_pct"] is not None else "")
                for t in row["territories"][:10]))
        lines.append("")
    basis = pack["basis"]
    lines += ["---", f"Source: QuickBooks invoices as of {basis['as_of']}. Quantities are as invoiced; "
              "figures are not reconciled with the accounting close."]
    if not pack["quarter_complete"]:
        lines.append("This quarter is not over yet: figures are quarter to date.")
    if not pack["previous_quarter_fully_read"]:
        lines.append("The previous quarter was only partly read, so comparisons may be understated.")
    return "\n".join(lines) + "\n"


def review_csv(pack: dict) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["quarter", "brand", "suppliers", "depletions_cases", "previous_depletions_cases",
                     "depletion_change_pct", "distribution_points", "previous_distribution_points",
                     "accounts_gained", "accounts_lost", "net_sales"])
    for row in pack["brands"]:
        writer.writerow([pack["quarter"], _cell(row["brand"]), _cell("; ".join(row["suppliers"])),
                         row["depletions_cases"], row["previous_depletions_cases"],
                         "" if row["depletion_change_pct"] is None else row["depletion_change_pct"],
                         row["distribution_points"], row["previous_distribution_points"],
                         len(row["accounts_gained"]), len(row["accounts_lost"]), row["net_sales"]])
    return out.getvalue()


def _cell(text: str) -> str:
    """Neutralise spreadsheet formulas in exported names."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


# ── 3. Cannibalization ───────────────────────────────────────────────────────


def cannibalization_report(ds: BrandDataset, *, weeks: int, min_shared_accounts: int = 3) -> dict:
    end = ds.today
    start = end - timedelta(days=weeks * 7 - 1)
    pend = start - timedelta(days=1)
    pstart = pend - timedelta(days=weeks * 7 - 1)
    pairs = cannibalization_pairs(
        _sale_facts(ds.facts_between(start, end)), _sale_facts(ds.facts_between(pstart, pend)),
        CannibalizationPolicy(min_shared_accounts=min_shared_accounts),
    )
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "previous_period": {"start": pstart.isoformat(), "end": pend.isoformat()},
        "pairs": [{**p, "substituted_cases": num(p["substituted_cases"]),
                   "share_of_losing_brand_pct": num(p["share_of_losing_brand_pct"], 1),
                   "losing_change_in_shared_accounts_pct": num(p["losing_change_in_shared_accounts_pct"], 1),
                   "losing_change_in_other_accounts_pct": num(p["losing_change_in_other_accounts_pct"], 1),
                   "excess_decline_pts": num(p["excess_decline_pts"], 1)} for p in pairs[:100]],
        "likely_pairs": sum(1 for p in pairs if p["likely_cannibalization"]),
        "basis": ds.basis(),
    }


# ── 4. Portfolio health ──────────────────────────────────────────────────────


def portfolio_health(ds: BrandDataset, *, window_days: int) -> dict:
    last_sale: dict[str, date] = {}
    for fact in ds.facts:
        if fact.cases > 0 and (fact.item_id not in last_sale or fact.day > last_sale[fact.item_id]):
            last_sale[fact.item_id] = fact.day
    skus = [SkuActivity(item_id, p.name, ds.brand_of[item_id], last_sale.get(item_id), p.stock,
                        p.unit_cost, p.list_price) for item_id, p in ds.catalog.items()]
    policy = HealthPolicy()
    classified = classify_skus(skus, today=ds.today, window_days=window_days, policy=policy)
    active = {row["item_id"] for row in classified["skus"] if row["status"] == "active"}
    gaps = range_gaps(skus, active)
    year_ago = ds.today - timedelta(days=364)
    sales_by_supplier: dict[str, Decimal] = {}
    sales_by_brand: dict[str, Decimal] = {}
    for fact in ds.facts:
        if fact.day < year_ago:
            continue
        supplier = ds.supplier_of.get(fact.item_id, "Supplier not identified")
        sales_by_supplier[supplier] = sales_by_supplier.get(supplier, ZERO) + fact.net_sales
        sales_by_brand[fact.brand] = sales_by_brand.get(fact.brand, ZERO) + fact.net_sales
    spend: dict[str, Decimal] = {}
    for line in ds.po_lines:
        if line.day >= year_ago and line.amount is not None and line.amount > 0:
            spend[line.vendor] = spend.get(line.vendor, ZERO) + line.amount

    def conc(values: dict[str, Decimal]) -> dict:
        result = concentration(values)
        return {"total": num(result["total"]), "top_share_pct": num(result["top_share_pct"], 1),
                "hhi": num(result["hhi"], 0), "level": result["level"],
                "shares": [{"name": s["name"], "amount": num(s["amount"]), "share_pct": num(s["share_pct"], 1)}
                           for s in result["shares"][:15]]}

    edges = gaps["price_band_edges"]
    return {
        "counts": classified["counts"], "policy": {"active_days": policy.active_days, "dead_days": policy.dead_days},
        "dead_stock_value_at_cost": num(classified["dead_stock_value_at_cost"]),
        "skus": [{**row, "stock": num(row["stock"]), "stock_value_at_cost": num(row["stock_value_at_cost"])}
                 for row in classified["skus"]],
        "range_gaps": {
            "price_band_edges": {k: num(v) for k, v in edges.items()} if edges else None,
            "groups": gaps["groups"],
        },
        "supplier_concentration_by_sales": conc(sales_by_supplier),
        "supplier_concentration_by_purchases": conc(spend),
        "brand_concentration_by_sales": conc(sales_by_brand),
        "basis": ds.basis(),
    }


# ── 5. Promotions ────────────────────────────────────────────────────────────


def _period_sales(facts, ds: BrandDataset) -> PeriodSales:
    """Cases, net sales and cost of goods from each line's own product cost.

    Cost of goods is None when any product sold in the period has no cost.
    """
    cogs: Decimal | None = ZERO
    for f in facts:
        cost = ds.unit_cost(f.item_id)
        cogs = None if cogs is None or cost is None else cogs + f.cases * cost
    return PeriodSales(sum((f.cases for f in facts), ZERO), sum((f.net_sales for f in facts), ZERO), cogs)


def promotion_report(ds: BrandDataset, promo: dict) -> dict:
    start, end = date.fromisoformat(str(promo["start_date"])), date.fromisoformat(str(promo["end_date"]))
    length = (end - start).days + 1
    item_ids = {str(i) for i in (promo.get("item_ids") or [])}
    brand = (promo.get("brand") or "").strip().casefold()

    def in_scope(fact) -> bool:
        return fact.item_id in item_ids or (bool(brand) and fact.brand.casefold() == brand)

    scoped = [f for f in ds.facts if in_scope(f)]
    bstart, bend = start - timedelta(days=length), start - timedelta(days=1)
    astart, aend = end + timedelta(days=1), end + timedelta(days=length)

    def between(a, b):
        return [f for f in scoped if a <= f.day <= b]

    terms = PromotionTerms(
        allowance_per_case=Decimal(str(promo.get("allowance_per_case") or 0)),
        fixed_cost=Decimal(str(promo.get("fixed_cost") or 0)),
        supplier_funded=bool(promo.get("supplier_funded")),
    )
    after = _period_sales(between(astart, aend), ds) if aend <= ds.today else None
    result = promotion_results(baseline=_period_sales(between(bstart, bend), ds),
                               promo=_period_sales(between(start, min(end, ds.today)), ds),
                               after=after, unit_cost=None, terms=terms)
    gaps = list(result["gaps"])
    if bstart < ds.window_start:
        gaps.append("baseline_outside_read_window")
    if end > ds.today:
        gaps.append("promotion_still_running")
    return {
        "id": promo.get("id"), "name": promo.get("name"), "brand": promo.get("brand"),
        "item_ids": sorted(item_ids), "kind": promo.get("kind"),
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "baseline_period": {"start": bstart.isoformat(), "end": bend.isoformat()},
        "after_period": {"start": astart.isoformat(), "end": aend.isoformat()},
        **{k: (num(v, 1) if k.endswith("_pct") else num(v)) if isinstance(v, Decimal) else v
           for k, v in result.items() if k != "gaps"},
        "gaps": gaps,
    }


# ── 8. Strategy ──────────────────────────────────────────────────────────────


def strategy_report(ds: BrandDataset, *, weeks: int, min_margin_pct: int = 15) -> dict:
    end = ds.today
    start = end - timedelta(days=weeks * 7 - 1)
    pend = start - timedelta(days=1)
    pstart = pend - timedelta(days=weeks * 7 - 1)
    now, before = ds.facts_between(start, end), ds.facts_between(pstart, pend)
    active_accounts = {f.account_id for f in now if f.cases > 0}

    def segments(key, reach) -> list[Segment]:
        acc: dict[str, dict] = {}
        for period, facts in (("now", now), ("before", before)):
            for f in facts:
                name = key(f)
                if not name:
                    continue
                row = acc.setdefault(name, {"now": ZERO, "before": ZERO, "gp": ZERO, "cost_known": True,
                                            "buyers": set()})
                row[period] += f.net_sales
                if period == "now":
                    cost = ds.unit_cost(f.item_id)
                    if cost is None:
                        row["cost_known"] = False
                    else:
                        row["gp"] += f.net_sales - f.cases * cost
                    if f.cases > 0:
                        row["buyers"].add(f.account_id)
        return [Segment(name, r["now"], r["before"], r["gp"] if r["cost_known"] else None,
                        len(r["buyers"]), reach(name)) for name, r in acc.items()]

    def by_state(name):
        return sum(1 for a in active_accounts if ds.customers.get(a, {}).get("state") == name)

    def by_channel(name):
        return sum(1 for a in active_accounts if ds.customers.get(a, {}).get("channel") == name)

    policy = StrategyPolicy(min_margin_pct=Decimal(min_margin_pct))

    def ranked(segs):
        return [{**r, "score": num(r["score"], 1), "net_sales": num(r["net_sales"]),
                 "previous_net_sales": num(r["previous_net_sales"]), "growth_pct": num(r["growth_pct"], 1),
                 "margin_pct": num(r["margin_pct"], 1), "share_pct": num(r["share_pct"], 1),
                 "coverage_pct": num(r["coverage_pct"], 1)} for r in rank_segments(segs, policy)]

    channel_set = any(c.get("channel") for c in ds.customers.values())
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "previous_period": {"start": pstart.isoformat(), "end": pend.isoformat()},
        "policy": {"min_margin_pct": min_margin_pct},
        "brands": ranked(segments(lambda f: f.brand, lambda _n: len(active_accounts))),
        "states": ranked(segments(lambda f: f.state, by_state)),
        "channels": ranked(segments(lambda f: ds.customers.get(f.account_id, {}).get("channel", ""), by_channel))
        if channel_set else [],
        "channels_set_up": channel_set,
        "basis": ds.basis(),
    }
