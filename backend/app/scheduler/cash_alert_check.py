"""Daily low-cash alert from the company's QuickBooks bank balances.

Once a day, per company:

1. Skip unless the plan includes the finance workspace (always allowed while
   billing is off).
2. Read the company's finance planning settings. No ``low_cash_threshold``
   means no alert: Lola never invents a minimum. No confirmed currency means
   no alert either (balances in different currencies are never added up).
3. Skip if this company was already warned today (one alert per company per
   UTC day; the marker is a ``report_snapshots`` row).
4. Read the bank account balances live from QuickBooks (read-only). If the
   read fails, or no bank account in the confirmed currency is observed, the
   result is "unavailable" and nothing is sent: no made-up numbers.
5. If cash (exact Decimal sum of the observed bank balances) is below the
   threshold, warn the owner and the finance roles that may see ledger data
   (owner, manager, finance_controller). Other employees are never told the
   company's cash position. Each recipient's quiet hours are honoured.

The dedupe marker stores status and dates only, never balances.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from app.domain.finance_access import FINANCE_SCOPES
from app.intelligence.finance._money import ZERO, clean_text, money, to_decimal

log = logging.getLogger(__name__)

ALERT_TYPE = "cash_low_alert"
REPORT_TYPE = "cash_low_alert"
ENTITLEMENT = "finance_workspace"
# Roles allowed to see the company's cash (finance "ledger" scope).
CASH_ROLES = frozenset(role for role, scopes in FINANCE_SCOPES.items() if "ledger" in scopes)


def display_money(value: Decimal) -> str:
    """Exact 2-decimal display with thousands separators (display only)."""
    return f"{Decimal(money(value)):,.2f}"


def evaluate_cash(bank_accounts: Any, *, currency: str, threshold: Decimal) -> dict:
    """Sum observed bank balances in ``currency`` and compare with ``threshold``.

    Returns ``status`` "low", "ok" or "unavailable" (no readable balance in the
    confirmed currency). Accounts in another currency or with an unreadable
    balance are excluded and counted, never guessed.
    """
    total = ZERO
    used = excluded = 0
    if not isinstance(bank_accounts, list):
        return {"status": "unavailable", "reason": "no_bank_balance_observed",
                "accounts_used": 0, "accounts_excluded": 0}
    for acct in bank_accounts:
        if not isinstance(acct, dict):
            excluded += 1
            continue
        acct_currency = acct.get("currency")
        if acct_currency and acct_currency != currency:
            excluded += 1
            continue
        try:
            balance = to_decimal(acct.get("balance"), "bank balance", allow_negative=True)
        except ValueError:
            excluded += 1
            continue
        total += balance
        used += 1
    if used == 0:
        return {"status": "unavailable", "reason": "no_bank_balance_observed",
                "accounts_used": 0, "accounts_excluded": excluded}
    return {"status": "low" if total < threshold else "ok", "cash": total,
            "threshold": threshold, "currency": currency,
            "accounts_used": used, "accounts_excluded": excluded}


def entitled(db, company_id: str, *, billing_enabled: bool) -> bool:
    """Finance workspace plan check; everything is allowed while billing is off.

    An unreadable plan counts as not entitled (no alert), never as allowed."""
    if not billing_enabled:
        return True
    from app.services.entitlements import company_plan_id, has_feature
    try:
        return has_feature(company_plan_id(company_id, db), ENTITLEMENT)
    except Exception:
        log.warning("Cash alert: plan lookup failed; skipping company")
        return False


def already_alerted(db, company_id: str, today: date) -> Optional[bool]:
    """True/False, or None when the marker cannot be read (then do not send)."""
    try:
        rows = (db.table("report_snapshots").select("company_id,payload")
                .eq("company_id", company_id).eq("report_type", REPORT_TYPE)
                .limit(1).execute().data)
    except Exception:
        return None
    if not isinstance(rows, list):
        return None
    for row in rows:
        if str(row.get("company_id")) != str(company_id):
            continue
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if payload.get("notified_on") == today.isoformat():
            return True
    return False


def claim_alert(db, company_id: str, *, today: date, now: datetime, currency: str,
                source_system: str) -> bool:
    """Write today's marker before sending, so a retry never sends twice."""
    payload = {"notified_on": today.isoformat(), "status": "low", "currency": currency,
               "source_system": source_system, "as_of": now.isoformat()}
    try:
        result = db.table("report_snapshots").upsert({
            "company_id": company_id, "report_type": REPORT_TYPE, "payload": payload,
            "generated_at": now.isoformat(), "generated_by": "cash_alerts",
        }, on_conflict="company_id,report_type").execute()
        return bool(getattr(result, "data", None))
    except Exception:
        return False


def cash_recipients(db, company_id: str) -> Optional[list[str]]:
    """Active users of this company who may see cash; None if unreadable."""
    try:
        rows = (db.table("users").select("id,company_id,role,is_active")
                .eq("company_id", company_id).eq("is_active", True).execute().data)
    except Exception:
        return None
    if not isinstance(rows, list):
        return None
    return [str(r["id"]) for r in rows
            if isinstance(r, dict) and r.get("id") and str(r.get("company_id")) == str(company_id)
            and r.get("is_active") is True and r.get("role") in CASH_ROLES]


def alert_text(result: dict, *, language: str, as_of: date) -> tuple[str, str]:
    from app.i18n import t
    currency = result["currency"]
    title = t("cash.low.title", language)
    body = t("cash.low.body", language, currency=currency,
             cash=display_money(result["cash"]), threshold=display_money(result["threshold"]),
             as_of=as_of.isoformat())
    return title, body


async def send_cash_alert(db, company_id: str, user_ids: list[str], *, title: str, body: str,
                          data: dict, held_body: str, now: datetime) -> dict:
    """Push only to ``user_ids``, honouring each one's quiet hours.

    Held (quiet-hours) alerts are stored in ``lola_deferred_alerts``, which every
    user of the company can read and which feeds the company briefing. So the
    held copy gets ``held_body`` and ``data`` without any balance or amount;
    only the live push to an eligible recipient carries the numbers."""
    from app.api.notifications import send_push_notifications
    from app.scheduler.alert_routing import route_recipients

    if not user_ids:  # Never widen to a company-wide push.
        return {"sent": False, "immediate": [], "deferred": []}
    routed = route_recipients(db, company_id, user_ids, title=title, body=held_body,
                              data={"type": ALERT_TYPE}, alert_type=ALERT_TYPE, now=now)
    sent = False
    if routed["immediate"]:
        sent = await send_push_notifications(db=db, company_id=company_id, title=title,
                                             body=body, data=data, user_ids=routed["immediate"])
    return {"sent": sent, **routed}


async def check_company_cash(db, company: dict, adapter_factory, *, billing_enabled: bool,
                             now: Optional[datetime] = None) -> dict:
    """Run the low-cash check for one company. Never raises for data problems."""
    from app.api.finance_planning import load_settings

    now = now or datetime.now(timezone.utc)
    today = now.date()
    company_id = str(company["id"])

    if not entitled(db, company_id, billing_enabled=billing_enabled):
        return {"status": "not_entitled"}
    settings = load_settings(db, company_id)
    if not settings.get("settings_available"):
        return {"status": "unavailable", "reason": "settings_unavailable"}
    threshold = settings.get("low_cash_threshold")
    if threshold is None:
        return {"status": "no_threshold"}
    currency = settings.get("currency")
    if not currency:
        return {"status": "unavailable", "reason": "currency_unverified"}

    seen = already_alerted(db, company_id, today)
    if seen is None:
        return {"status": "unavailable", "reason": "dedupe_unreadable"}
    if seen:
        return {"status": "already_alerted"}

    try:
        # The factory is synchronous and may refresh a QuickBooks token with
        # asyncio.run(), which fails inside this running loop: run it in a thread.
        adapter = await asyncio.to_thread(adapter_factory, company)
        source_system = adapter.finance_source_system()
        banks = await adapter.get_bank_balances_read_only()
    except Exception as exc:
        log.warning("Cash alert: QuickBooks bank balances unavailable (%s)", type(exc).__name__)
        return {"status": "unavailable", "reason": "bank_balances_unavailable"}

    result = evaluate_cash(banks, currency=currency, threshold=threshold)
    if result["status"] != "low":
        return {"status": result["status"], **({"reason": result["reason"]} if "reason" in result else {})}

    recipients = cash_recipients(db, company_id)
    if recipients is None:
        return {"status": "low", "notified": False, "reason": "recipients_unavailable"}
    if not recipients:
        return {"status": "low", "notified": False, "reason": "no_recipients"}
    if not claim_alert(db, company_id, today=today, now=now, currency=currency,
                       source_system=clean_text(source_system, 40)):
        return {"status": "low", "notified": False, "reason": "dedupe_write_failed"}

    language = company.get("preferred_language") or "English"
    title, body = alert_text(result, language=language, as_of=today)
    data = {"type": ALERT_TYPE, "currency": currency, "cash": money(result["cash"]),
            "threshold": money(result["threshold"]), "as_of": today.isoformat(),
            "source_system": clean_text(source_system, 40)}
    from app.i18n import t
    sent = await send_cash_alert(db, company_id, recipients, title=title, body=body, data=data,
                                 held_body=t("cash.low.held", language), now=now)
    return {"status": "low", "notified": True, "sent": sent.get("sent"),
            "recipients": len(recipients), "deferred": len(sent.get("deferred") or [])}
