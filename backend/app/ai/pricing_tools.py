"""Lola's read-only pricing & cost tools (integrity, health, cost creep, state ladder).

Each tool reads only the caller's company (from the authenticated user), uses
the same deterministic engines as the web endpoints and returns plain text.
Nothing changes a price, writes to QuickBooks or contacts anyone.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Mapping

PRICING_TOOL_ROLES = frozenset({"owner", "manager", "pricing_billbacks"})

PRICING_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "inspect_pricing_integrity": {
        "name": "inspect_pricing_integrity",
        "description": (
            "Read-only pricing integrity check. Compares QuickBooks invoice line prices with the company's "
            "APPROVED price book and recorded special prices; reports under-priced lines, expired deals still "
            "being used, open-ended old deals, and exact $ given away per account, sales rep and brand. "
            "Lines that cannot be assessed are counted with the reason."
        ),
        "input_schema": {"type": "object", "properties": {
            "days": {"type": "integer", "description": "Look-back window in days (1-400, default 90)."}}},
    },
    "inspect_pricing_health": {
        "name": "inspect_pricing_health",
        "description": (
            "Read-only monthly pricing health: margin given away needing action, by rep/account/brand, "
            "6-month trend and top fixes (each needs human approval). Uses the stored monthly report."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    "inspect_cost_creep": {
        "name": "inspect_cost_creep",
        "description": (
            "Read-only cost creep check across recorded shipments: per-case trend for FOB, freight, duty, "
            "broker, insurance and port fees, with yearly impact = per-case change x annual volume."
        ),
        "input_schema": {"type": "object", "properties": {
            "window": {"type": "integer", "description": "Shipments to compare (2-12, default 3)."}}},
    },
    "build_state_price_ladder": {
        "name": "build_state_price_ladder",
        "description": (
            "Read-only landed cost per case/bottle for a SKU and the FOB -> landed -> importer -> wholesale -> "
            "retail shelf ladder for a state, using ONLY markups/taxes the company entered. Missing rates are "
            "reported as 'rate needed'; never supply a legal tax rate yourself."
        ),
        "input_schema": {"type": "object", "properties": {
            "sku": {"type": "string"}, "state": {"type": "string", "description": "2-letter state code."}},
            "required": ["sku", "state"]},
    },
}


def authorized_pricing_tools(role: str, *, has_adapter: bool, has_db: bool) -> list[str]:
    if role not in PRICING_TOOL_ROLES or not has_db:
        return []
    names = ["inspect_pricing_health", "inspect_cost_creep", "build_state_price_ladder"]
    if has_adapter:
        names.insert(0, "inspect_pricing_integrity")
    return names


def _rows(rows: list[dict], limit: int = 5) -> str:
    return "; ".join(f"{r['name']} ${r['giveaway']}" for r in rows[:limit]) or "none"


async def run_pricing_tool(name: str, params: Mapping[str, Any], *, user: dict, adapter, db, today: date) -> str:
    company_id = str(user.get("company_id") or "")
    if not company_id:
        return "[ACCESS DENIED] No company context."
    if name == "inspect_pricing_integrity":
        from app.api.insights._pricing_sources import run_integrity
        from app.intelligence.pricing.integrity import summarize

        try:
            days = max(1, min(400, int(params.get("days") or 90)))
        except (TypeError, ValueError):
            days = 90
        s = summarize(await run_integrity(adapter, db, company_id, days=days, today=today), max_lines=5)
        if s["settings_missing"]:
            return ("Pricing integrity not assessed: the company must first confirm "
                    + ", ".join(s["settings_missing"]) + " in Pricing integrity settings. Do not estimate.")
        lines = [
            f"Pricing integrity, last {days} days (QuickBooks invoices vs. approved price book; not GL-reconciled):",
            f"Lines checked {s['lines_checked']}, assessed {s['lines_assessed']}; not assessed: {s['not_assessed_reasons'] or 'none'}.",
            f"Margin given away needing action: ${s['giveaway_needing_action']} "
            f"(under price ${s['giveaway_by_class']['under_price']}, expired deals still used "
            f"${s['giveaway_by_class']['expired_deal_still_used']}, old open-ended deals "
            f"${s['giveaway_by_class']['stale_open_deal']}); current authorized specials ${s['giveaway_by_class']['authorized_special']}.",
            f"By rep: {_rows(s['by_rep'])}.", f"By account: {_rows(s['by_account'])}.",
            f"By brand: {_rows(s['by_brand'])}.",
        ]
        for f in s["flagged_lines"]:
            lines.append(f"  - {f['invoice_date']} invoice {f['invoice_id']} {f['customer_name']} {f['sku']}: "
                         f"charged ${f['charged_per_case']}/case vs ${f['reference_per_case']} ({f['classification']}).")
        if s["deal_reviews"]:
            lines.append(f"Special-price records needing review: {len(s['deal_reviews'])}.")
        lines.append("Price corrections are drafts for human approval; nothing was changed.")
        return "\n".join(lines)
    if name == "inspect_pricing_health":
        from app.intelligence.pricing.health_report import briefing_text
        from app.scheduler.pricing_health import latest_pricing_health_report

        row = latest_pricing_health_report(db, company_id)
        if not row:
            return "No monthly pricing health report has been generated yet. Do not estimate figures."
        report = row.get("payload") or {}
        text = briefing_text(report)
        trend = ", ".join(f"{t['month']} ${t['giveaway_needing_action']}" for t in report.get("trend", []))
        return f"{text}\nTrend (needing action): {trend}.\nGenerated at {row.get('generated_at')}."
    if name == "inspect_cost_creep":
        from app.scheduler.pricing_health import compute_cost_creep

        try:
            window = max(2, min(12, int(params.get("window") or 3)))
        except (TypeError, ValueError):
            window = 3
        result = compute_cost_creep(db, company_id, today=today, window=window)
        if not result["trends"]:
            return "No recorded shipment cost history was found. Do not estimate cost trends."
        lines = [f"Cost creep over the last {window} shipments ({result['series_count']} cost series):"]
        lines += [f"  - [{a['severity']}] {a['message']}" for a in result["alerts"][:8]] or ["  No component is creeping up."]
        return "\n".join(lines)
    if name == "build_state_price_ladder":
        from app.api.insights._pricing_sources import read_cost_records, read_sku_profiles, read_state_inputs
        from app.intelligence.pricing.price_builder import build_price_ladder, landed_costs

        sku = str(params.get("sku") or "").strip()
        state = str(params.get("state") or "").strip().upper()
        if not sku or len(state) != 2 or not state.isalpha():
            return "Provide a SKU and a 2-letter state code."
        snaps, cost_lines = read_cost_records(db, company_id)
        packs, _v, _r = read_sku_profiles(db, company_id)
        entry = landed_costs(snaps, cost_lines, packs).get(sku)
        if entry is None:
            return f"No recorded cost snapshot for SKU {sku}. Do not estimate landed cost."
        inputs, _rows2 = read_state_inputs(db, company_id)
        ladder = build_price_ladder(entry, inputs.get(state), state)
        lines = [f"{sku} in {state} (cost status {entry['status']}; missing cost components: "
                 f"{', '.join(entry['missing_components']) or 'none'}):"]
        for step in ladder["steps"]:
            if step["status"] == "calculated":
                lines.append(f"  {step['step']}: ${step['per_case']}/case"
                             + (f", ${step['per_bottle']}/bottle" if step["per_bottle"] else ""))
            else:
                lines.append(f"  {step['step']}: RATE NEEDED ({', '.join(step['missing_inputs']) or 'earlier step missing'})")
        lines.append("State rates are company-entered; Lion BI does not supply legal tax rates. Draft only.")
        return "\n".join(lines)
    return f"[UNKNOWN TOOL] '{name}' is not recognized."
