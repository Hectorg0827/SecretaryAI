"""Daily low-cash alert: threshold, missing data, dedupe, language, plan gate, tenant isolation."""
import asyncio
import inspect
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.scheduler import cash_alert_check as job

NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)
D = Decimal


class Q:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.op, self.payload = db, name, [], "select", None

    def select(self, *_a, **_k): return self
    def eq(self, k, v): self.filters.append(lambda r, k=k, v=v: str(r.get(k)) == str(v)); return self
    def in_(self, k, vs): self.filters.append(lambda r, k=k, vs=vs: r.get(k) in vs); return self
    def order(self, *_a, **_k): return self
    def limit(self, *_): return self
    def insert(self, p): self.op, self.payload = "insert", p; return self
    def upsert(self, p, **_): self.op, self.payload = "upsert", p; return self

    def execute(self):
        if self.name in self.db.fail:
            raise ConnectionError("db down")
        rows = self.db.tables.setdefault(self.name, [])
        if self.op == "insert":
            rows.append(dict(self.payload))
            return SimpleNamespace(data=[self.payload])
        if self.op == "upsert":
            rows[:] = [r for r in rows if not (r.get("company_id") == self.payload["company_id"]
                                               and r.get("report_type") == self.payload.get("report_type"))]
            rows.append(dict(self.payload))
            return SimpleNamespace(data=[self.payload])
        return SimpleNamespace(data=[r for r in rows if all(f(r) for f in self.filters)])


class DB:
    def __init__(self):
        self.fail: set[str] = set()
        self.tables = {
            "users": [
                {"id": "a-owner", "company_id": "A", "role": "owner", "is_active": True},
                {"id": "a-cfo", "company_id": "A", "role": "finance_controller", "is_active": True},
                {"id": "a-ar", "company_id": "A", "role": "ar_specialist", "is_active": True},
                {"id": "a-rep", "company_id": "A", "role": "sales_rep", "is_active": True},
                {"id": "a-gone", "company_id": "A", "role": "manager", "is_active": False},
                {"id": "b-owner", "company_id": "B", "role": "owner", "is_active": True},
            ],
            "finance_planning_settings": [
                {"company_id": "A", "currency": "USD", "low_cash_threshold": "10000.00"},
                {"company_id": "B", "currency": "USD", "low_cash_threshold": "500.00"},
            ],
            "lola_alert_preferences": [],
        }

    def table(self, name):
        return Q(self, name)


class Adapter:
    def __init__(self, banks, fail=False):
        self.banks, self.fail, self.calls = banks, fail, 0

    def finance_source_system(self):
        return "quickbooks_online"

    async def get_bank_balances_read_only(self):
        self.calls += 1
        if self.fail:
            raise ConnectionError("QuickBooks unreachable")
        return self.banks


BANKS = {
    "A": [{"id": "1", "name": "Checking", "balance": D("6000.10"), "currency": "USD"},
          {"id": "2", "name": "Savings", "balance": D("2000.20"), "currency": "USD"}],
    "B": [{"id": "9", "name": "Operating", "balance": D("98765.43"), "currency": "USD"}],
}


@pytest.fixture
def pushes(monkeypatch):
    sent = []

    async def fake_push(*, db, company_id, title, body, data=None, user_ids=None):
        sent.append({"company_id": company_id, "title": title, "body": body,
                     "data": data, "user_ids": user_ids})
        return True

    from app.api import notifications
    monkeypatch.setattr(notifications, "send_push_notifications", fake_push)
    return sent


def run(db, company, banks=None, *, fail=False, billing_enabled=False, now=NOW):
    adapter = Adapter(BANKS[company["id"]] if banks is None else banks, fail=fail)
    result = asyncio.run(job.check_company_cash(db, company, lambda _c: adapter,
                                                billing_enabled=billing_enabled, now=now))
    return result, adapter


def test_alert_fires_below_threshold_to_owner_and_finance_only(pushes):
    db = DB()
    result, _ = run(db, {"id": "A", "preferred_language": "English"})
    assert result["status"] == "low" and result["notified"] is True
    assert len(pushes) == 1
    push = pushes[0]
    assert push["company_id"] == "A"
    # owner + finance_controller only: no AR clerk, sales rep or inactive user.
    assert sorted(push["user_ids"]) == ["a-cfo", "a-owner"]
    assert push["title"] == "Cash is running low"
    assert "USD 8,000.30" in push["body"] and "USD 10,000.00" in push["body"]
    assert push["data"]["cash"] == "8000.30" and push["data"]["threshold"] == "10000.00"
    assert isinstance(push["data"]["cash"], str)  # exact string, never a float
    # Marker stores no balances.
    marker = db.tables["report_snapshots"][0]
    assert marker["company_id"] == "A" and marker["payload"]["notified_on"] == "2026-12-22"
    assert "cash" not in marker["payload"] and "threshold" not in marker["payload"]


def test_no_alert_at_or_above_threshold(pushes):
    db = DB()
    result, _ = run(db, {"id": "A"}, banks=[{"id": "1", "balance": D("10000.00"), "currency": "USD"}])
    assert result["status"] == "ok"
    result, _ = run(db, {"id": "B"})
    assert result["status"] == "ok"
    assert pushes == [] and not db.tables.get("report_snapshots")


def test_no_alert_when_no_threshold_set(pushes):
    db = DB()
    db.tables["finance_planning_settings"][0]["low_cash_threshold"] = None
    result, adapter = run(db, {"id": "A"}, banks=[{"id": "1", "balance": D("1.00"), "currency": "USD"}])
    assert result == {"status": "no_threshold"}
    assert adapter.calls == 0 and pushes == []
    # No settings row at all: also no alert.
    db.tables["finance_planning_settings"] = []
    assert run(db, {"id": "A"})[0] == {"status": "no_threshold"}
    assert pushes == []


@pytest.mark.parametrize("banks,fail,reason", [
    (None, True, "bank_balances_unavailable"),           # QuickBooks read failed
    ([], False, "no_bank_balance_observed"),             # no bank accounts
    ([{"id": "1", "balance": None, "currency": "USD"}], False, "no_bank_balance_observed"),
    ([{"id": "1", "balance": "abc", "currency": "USD"}], False, "no_bank_balance_observed"),
    ([{"id": "1", "balance": D("5.00"), "currency": "EUR"}], False, "no_bank_balance_observed"),
])
def test_no_alert_on_missing_or_unusable_cash_data(pushes, banks, fail, reason):
    db = DB()
    result, _ = run(db, {"id": "A"}, banks=banks if banks is not None else [], fail=fail)
    assert result == {"status": "unavailable", "reason": reason}
    assert pushes == [] and not db.tables.get("report_snapshots")


def test_no_alert_without_confirmed_currency_or_settings(pushes):
    db = DB()
    db.tables["finance_planning_settings"][0]["currency"] = None
    assert run(db, {"id": "A"})[0] == {"status": "unavailable", "reason": "currency_unverified"}
    db.fail.add("finance_planning_settings")
    assert run(db, {"id": "A"})[0] == {"status": "unavailable", "reason": "settings_unavailable"}
    assert pushes == []


def test_foreign_currency_accounts_are_excluded_not_added():
    result = job.evaluate_cash(
        [{"balance": D("50.00"), "currency": "USD"}, {"balance": D("1000000"), "currency": "MXN"}],
        currency="USD", threshold=D("100"))
    assert result["status"] == "low" and result["cash"] == D("50.00")
    assert result["accounts_used"] == 1 and result["accounts_excluded"] == 1


def test_once_per_day_dedupe(pushes):
    db = DB()
    company = {"id": "A"}
    assert run(db, company)[0]["notified"] is True
    second, adapter = run(db, company)
    assert second == {"status": "already_alerted"} and adapter.calls == 0
    assert len(pushes) == 1
    # Next day it may warn again.
    tomorrow = NOW.replace(day=23)
    assert run(db, company, now=tomorrow)[0]["notified"] is True
    assert len(pushes) == 2


def test_dedupe_failures_never_send(pushes):
    db = DB()
    db.fail.add("report_snapshots")
    result, adapter = run(db, {"id": "A"})
    assert result == {"status": "unavailable", "reason": "dedupe_unreadable"}
    assert adapter.calls == 0 and pushes == []


def test_spanish_text(pushes):
    db = DB()
    run(db, {"id": "A", "preferred_language": "Spanish"})
    push = pushes[0]
    assert push["title"] == "El efectivo está bajo"
    assert push["body"].startswith("El efectivo en bancos es USD 8,000.30")
    assert "mínimo de USD 10,000.00" in push["body"]


def test_i18n_keys_have_both_languages():
    from app.i18n import template_keys
    keys = template_keys()
    for key in ("cash.low.title", "cash.low.body"):
        assert set(keys[key]) == {"English", "Spanish"}


def test_tenant_isolation(pushes):
    db = DB()
    # B is set low too, with different numbers; each push carries only its own data.
    db.tables["finance_planning_settings"][1]["low_cash_threshold"] = "99999999.00"
    run(db, {"id": "A"})
    run(db, {"id": "B"})
    assert len(pushes) == 2
    a, b = pushes
    assert a["company_id"] == "A" and set(a["user_ids"]) <= {"a-owner", "a-cfo"}
    assert b["company_id"] == "B" and b["user_ids"] == ["b-owner"]
    assert "8,000.30" not in b["body"] and "8000.30" not in str(b["data"])
    assert "98,765.43" not in a["body"] and "98765.43" not in str(a["data"])
    # A's dedupe marker does not suppress B, and vice versa.
    markers = {m["company_id"] for m in db.tables["report_snapshots"]}
    assert markers == {"A", "B"}
    # Company B's settings never apply to company A.
    db2 = DB()
    db2.tables["finance_planning_settings"] = [db2.tables["finance_planning_settings"][1]]
    assert run(db2, {"id": "A"})[0] == {"status": "no_threshold"}


def test_no_recipients_never_widens_to_company_wide_push(pushes):
    db = DB()
    db.tables["users"] = [u for u in db.tables["users"] if u["role"] not in job.CASH_ROLES]
    result, _ = run(db, {"id": "A"})
    assert result == {"status": "low", "notified": False, "reason": "no_recipients"}
    assert pushes == []


def test_quiet_hours_defer_routine_cash_alert(pushes):
    db = DB()
    db.tables["lola_alert_preferences"] = [{
        "user_id": "a-owner", "company_id": "A", "timezone": "UTC",
        "quiet_hours_enabled": True, "quiet_start": "13:00", "quiet_end": "15:00",
        "quiet_weekends": False,
    }]
    result, _ = run(db, {"id": "A"})
    assert result["deferred"] == 1
    assert pushes[0]["user_ids"] == ["a-cfo"]
    held = db.tables["lola_deferred_alerts"]
    assert len(held) == 1 and held[0]["user_id"] == "a-owner" and held[0]["company_id"] == "A"


def test_plan_gate_when_billing_enabled(pushes, monkeypatch):
    from app.services import entitlements
    db = DB()
    monkeypatch.setattr(entitlements, "company_plan_id", lambda cid, _db: "starter")
    monkeypatch.setattr(entitlements, "has_feature", lambda plan, feat: False)
    result, adapter = run(db, {"id": "A"}, billing_enabled=True)
    assert result == {"status": "not_entitled"} and adapter.calls == 0
    monkeypatch.setattr(entitlements, "has_feature", lambda plan, feat: feat == "finance_workspace")
    assert run(db, {"id": "A"}, billing_enabled=True)[0]["notified"] is True

    def broken(*_):
        raise RuntimeError("plan store down")
    monkeypatch.setattr(entitlements, "company_plan_id", broken)
    assert run(DB(), {"id": "A"}, billing_enabled=True)[0] == {"status": "not_entitled"}
    assert len(pushes) == 1


def test_task_checks_kill_switch_and_is_scheduled_daily():
    import celery_app
    from tasks import cash_alerts
    source = inspect.getsource(cash_alerts)
    assert 'automation_paused_for(db, company["id"], "cash_alerts")' in source
    assert "tasks.cash_alerts" in celery_app.app.conf.include
    entry = celery_app.app.conf.beat_schedule["cash-alerts"]
    assert entry["task"] == "tasks.cash_alerts.check_all"
    assert entry["schedule"].hour == {8} and entry["schedule"].minute == {25}


def test_task_skips_paused_company(monkeypatch):
    from tasks import cash_alerts
    calls = []
    monkeypatch.setattr(cash_alerts, "get_supabase", lambda: DB())
    monkeypatch.setattr(cash_alerts, "get_active_companies", lambda _db: [{"id": "A"}, {"id": "B"}])
    monkeypatch.setattr(cash_alerts, "automation_paused_for", lambda _db, cid, _n: cid == "A")

    async def fake_check(db, company, factory, *, billing_enabled):
        calls.append(company["id"])
        return {"status": "ok"}
    monkeypatch.setattr(job, "check_company_cash", fake_check)

    class NoLock:
        def __init__(self, *_a, **_k): pass
        def __enter__(self): return True
        def __exit__(self, *_): return False
    monkeypatch.setattr(cash_alerts, "task_lock", NoLock, raising=False)
    summary = cash_alerts.check_all.run()
    assert calls == ["B"] and summary["checked"] == 1


def test_held_cash_alert_never_stores_balance_or_amount(pushes):
    """lola_deferred_alerts is readable by every user of the company and feeds
    the company briefing, so a held copy must carry no money at all."""
    db = DB()
    db.tables["lola_alert_preferences"] = [{
        "user_id": uid, "company_id": "A", "timezone": "UTC",
        "quiet_hours_enabled": True, "quiet_start": "13:00", "quiet_end": "15:00",
        "quiet_weekends": False,
    } for uid in ("a-owner", "a-cfo")]
    for language in ("English", "Spanish"):
        db.tables.pop("report_snapshots", None)
        db.tables["lola_deferred_alerts"] = []
        result, _ = run(db, {"id": "A", "preferred_language": language})
        assert result["deferred"] == 2 and pushes == []
        held = db.tables["lola_deferred_alerts"]
        assert len(held) == 2
        for row in held:
            text = f'{row["title"]} {row["body"]} {row["data"]}'
            for amount in ("8,000.30", "8000.30", "8000.3", "10,000.00", "10000.00", "10000",
                           "6000.10", "2000.20", "USD"):
                assert amount not in text
            assert row["data"] == {"type": "cash_low_alert"}
    assert "Lion BI" in held[0]["body"]


def test_adapter_factory_that_uses_asyncio_run_still_works(pushes):
    """build_adapter may refresh a QBO token via asyncio.run(); that must not
    fail because the check itself runs inside an event loop."""
    db = DB()
    adapter = Adapter(BANKS["A"])

    async def token_refresh():
        return "fresh-token"

    def factory(_company):
        assert asyncio.run(token_refresh()) == "fresh-token"
        return adapter

    result = asyncio.run(job.check_company_cash(db, {"id": "A"}, factory,
                                                billing_enabled=False, now=NOW))
    assert result["status"] == "low" and result["notified"] is True
    assert adapter.calls == 1 and len(pushes) == 1
