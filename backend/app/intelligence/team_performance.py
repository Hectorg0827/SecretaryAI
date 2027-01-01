"""Field Sales management view. No customer details or cost fields leave this module."""
from collections import defaultdict
from decimal import Decimal

from app.intelligence.day_plan import month_pace
from app.intelligence.home_figures import customer_figures
from app.intelligence.net_sales import detailed_sales
from app.intelligence.sales_ops.facts import build_sales_lines
from app.intelligence.sales_report import prior_period


def reporting_reps(ctx):
    _, actor, role, names, settings, paths, visible, assigned = ctx
    if role in ("manager", "owner"):
        # Do not count non-selling hierarchy nodes as unassigned frontline reps.
        leaders = {leader for path in paths.values() for leader in path}
        sellers = set(assigned.values()) | set(paths)
        return {k for k in names if k not in leaders or k in sellers or settings.get("goal", {}).get(k, {}).get("amount")}
    if role == "sales_rep":
        return (visible & names.keys()) - {actor}
    return set()


def progress(target, actual):
    if actual is None:
        return dict(target=target, actual=None, remaining=None, percent=None)
    value = Decimal(actual)
    return dict(target=target, actual=str(value), remaining=str(max(Decimal(0), target - value)),
                percent=float(round(100 * value / target, 2)))


def dashboard(ctx, inputs, today):
    reps = reporting_reps(ctx)
    names, goals = ctx[3], ctx[4].get("goal", {})
    assignments = {k: v for k, v in ctx[7].items() if v in reps}
    start = today.replace(day=1)
    prior = prior_period(start, today)
    docs = detailed_sales(inputs["current_invoices"], inputs["current_receipts"],
                          inputs["current_credits"], period_start=start)
    lines, quality = build_sales_lines(
        invoices=[doc for doc in docs if doc.customer_id in assignments],
        accounts={key: {"assigned_rep_id": rep} for key, rep in assignments.items()},
        items={}, unit_costs={})
    if quality["invoices_invalid"] or quality["lines_skipped"] or quality["invoices_duplicate"]:
        raise ValueError("Incomplete sales detail")
    accounts, sales = defaultdict(set), defaultdict(list)
    for key, rep in assignments.items():
        accounts[rep].add(key)
    for line in lines:
        sales[assignments[line.account_id]].append(line)

    rows, groups = [], defaultdict(list)
    for rep in sorted(reps, key=lambda k: (names[k].casefold(), k)):
        figures = customer_figures(sales[rep], accounts[rep], start=start, end=today, prior=prior)
        goal = goals.get(rep) or {}
        unit, amount = goal.get("unit"), goal.get("amount")
        metric = None
        if unit in ("cases", "dollars") and isinstance(amount, int) and amount > 0:
            metric = dict(unit=unit, **progress(amount, figures["cases" if unit == "cases" else "sales"]))
            groups[unit].append(metric)
        pace = month_pace(goal, figures, today) if metric else None
        rows.append(dict(id=rep, name=names[rep], sales=figures["sales"], cases=figures["cases"],
                         assigned=len(accounts[rep]), ordered=figures["customers_ordered"],
                         late=figures["late_count"], goal=metric, gap=pace["gap"] if pace else None))

    totals = []
    for unit, metrics in sorted(groups.items()):
        actual = None if any(m["actual"] is None for m in metrics) else sum(Decimal(m["actual"]) for m in metrics)
        totals.append(dict(unit=unit, reps=len(metrics), **progress(sum(m["target"] for m in metrics), actual)))
    return dict(start=start, through=today, rows=rows, goals=totals,
                sales=str(sum((Decimal(r["sales"]) for r in rows), Decimal(0))),
                assigned=len(assignments), ordered=sum(r["ordered"] for r in rows))
