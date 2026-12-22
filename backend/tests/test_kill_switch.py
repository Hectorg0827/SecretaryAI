"""Automation kill switch: state reading, fail-closed, audit and enforcement points."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import fakeredis
import pytest

from app.safety.kill_switch import (
    AutomationPausedError,
    KillSwitch,
    KillSwitchPermissionError,
)

pytestmark = pytest.mark.real_kill_switch

COMPANY = "11111111-1111-4111-8111-111111111111"


class FakeTable:
    def __init__(self, store, name):
        self.store, self.name = store, name
        self._filters = {}
        self._op = None
        self._payload = None

    def select(self, *_a, **_k):
        self._op = "select"
        return self

    def eq(self, col, val):
        self._filters[col] = val
        return self

    def limit(self, *_a):
        return self

    def upsert(self, row, **_k):
        self._op, self._payload = "upsert", row
        return self

    def insert(self, row):
        self._op, self._payload = "insert", row
        return self

    def execute(self):
        rows = self.store.setdefault(self.name, [])
        if self._op == "select":
            data = [r for r in rows if all(r.get(k) == v for k, v in self._filters.items())]
            return MagicMock(data=[dict(r) for r in data])
        if self._op == "upsert":
            for r in rows:
                if r["company_id"] == self._payload["company_id"]:
                    r.update(self._payload)
                    break
            else:
                rows.append({"paused": False, "allow_manager_toggle": False, **self._payload})
            return MagicMock(data=[self._payload])
        if self._op == "insert":
            rows.append(dict(self._payload))
            return MagicMock(data=[self._payload])
        raise AssertionError(self._op)


class FakeDB:
    """In-memory stand-in. ``rpc('change_automation_control')`` mirrors the SQL
    function: state change and audit row commit together or not at all
    (the real transaction is proven in scripts/test_atomic_kill_switch_change.sql)."""

    def __init__(self):
        self.store: dict[str, list] = {}
        self.fail_audit = False

    def table(self, name):
        return FakeTable(self.store, name)

    def rpc(self, name, params):
        assert name == "change_automation_control"
        db = self

        class Call:
            def execute(self_inner):
                return MagicMock(data=db._change_control(**params))
        return Call()

    def _change_control(self, p_company_id, p_actor_id, p_actor_role, p_paused,
                        p_allow_manager_toggle, p_reason):
        rows = self.store.setdefault("automation_controls", [])
        current = next((r for r in rows if r["company_id"] == p_company_id),
                       {"company_id": p_company_id, "paused": False,
                        "allow_manager_toggle": False})
        new = dict(current)
        if p_allow_manager_toggle is not None:
            if p_actor_role != "owner":
                raise PermissionError("owner only")
            new["allow_manager_toggle"] = p_allow_manager_toggle
            action = "automation_manager_toggle_changed"
        else:
            if p_actor_role == "manager" and not current.get("allow_manager_toggle"):
                raise PermissionError("manager not allowed")
            new.update(paused=p_paused, reason=p_reason, changed_by=p_actor_id,
                       changed_by_role=p_actor_role)
            action = "automation_paused" if p_paused else "automation_resumed"
        if self.fail_audit:  # transaction rolls back: nothing is stored
            raise ConnectionError("audit store down")
        rows[:] = [r for r in rows if r["company_id"] != p_company_id] + [new]
        self.store.setdefault("action_log", []).append({
            "company_id": p_company_id, "actor": p_actor_id, "action_type": action,
            "autonomy_level": "control", "status": "executed", "reason": p_reason,
            "data_involved": {"role": p_actor_role},
        })
        return dict(new)


class BrokenDB:
    def table(self, name):
        raise ConnectionError("database down")


class BrokenRedis:
    def get(self, *_a):
        raise ConnectionError("redis down")

    set = delete = get


@pytest.fixture
def redis():
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture(autouse=True)
def no_emergency_stop(monkeypatch):
    monkeypatch.delenv("SECRETARYAI_EMERGENCY_STOP", raising=False)


def test_no_row_means_running_and_is_cached(redis):
    ks = KillSwitch(FakeDB(), redis)
    assert ks.is_paused(COMPANY) is False
    cached = json.loads(redis.get(f"lionbi:automation:{COMPANY}"))
    assert cached["paused"] is False
    assert 0 < redis.ttl(f"lionbi:automation:{COMPANY}") <= 30


def test_owner_pause_and_resume_are_audited(redis):
    db = FakeDB()
    ks = KillSwitch(db, redis)
    state = ks.set_paused(COMPANY, paused=True, actor_id="owner-1",
                          actor_role="owner", reason="Something looks wrong")
    assert state.paused and state.reason == "Something looks wrong"
    with pytest.raises(AutomationPausedError):
        ks.ensure_allowed(COMPANY, "send_low_stock_alert")
    ks.set_paused(COMPANY, paused=False, actor_id="owner-1", actor_role="owner")
    assert ks.is_paused(COMPANY) is False
    audit = db.store["action_log"]
    assert [a["action_type"] for a in audit] == ["automation_paused", "automation_resumed"]
    assert audit[0]["actor"] == "owner-1"
    assert audit[0]["reason"] == "Something looks wrong"
    assert audit[0]["autonomy_level"] == "control"


def test_pause_invalidates_stale_cache_immediately(redis):
    db = FakeDB()
    other_worker = KillSwitch(db, redis)
    assert other_worker.is_paused(COMPANY) is False  # caches "running"
    KillSwitch(db, redis).set_paused(COMPANY, paused=True, actor_id="o", actor_role="owner")
    # The other worker must see the pause at once, not after the TTL.
    assert other_worker.is_paused(COMPANY) is True


def test_manager_needs_owner_permission(redis):
    db = FakeDB()
    ks = KillSwitch(db, redis)
    with pytest.raises(KillSwitchPermissionError):
        ks.set_paused(COMPANY, paused=True, actor_id="m", actor_role="manager")
    with pytest.raises(KillSwitchPermissionError):
        ks.set_manager_allowed(COMPANY, allowed=True, actor_id="m", actor_role="manager")
    ks.set_manager_allowed(COMPANY, allowed=True, actor_id="o", actor_role="owner")
    assert ks.set_paused(COMPANY, paused=True, actor_id="m", actor_role="manager").paused
    for role in ("sales_rep", "viewer", "back_office", ""):
        with pytest.raises(KillSwitchPermissionError):
            ks.set_paused(COMPANY, paused=False, actor_id="x", actor_role=role)


def test_fail_closed_when_state_unreadable():
    ks = KillSwitch(BrokenDB(), BrokenRedis())
    state = ks.state(COMPANY)
    assert state.paused is True and state.source == "unavailable"


def test_fail_closed_on_malformed_db_response(redis):
    db = MagicMock()  # .data is a MagicMock, not a list
    assert KillSwitch(db, redis).is_paused(COMPANY) is True


def test_redis_down_falls_back_to_database():
    db = FakeDB()
    db.store["automation_controls"] = [{"company_id": COMPANY, "paused": True,
                                        "allow_manager_toggle": False}]
    assert KillSwitch(db, BrokenRedis()).is_paused(COMPANY) is True
    db.store["automation_controls"][0]["paused"] = False
    assert KillSwitch(db, BrokenRedis()).is_paused(COMPANY) is False


def test_missing_company_is_paused(redis):
    assert KillSwitch(FakeDB(), redis).is_paused("") is True
    assert KillSwitch(FakeDB(), redis).is_paused(None) is True


def test_platform_emergency_stop(monkeypatch, redis):
    monkeypatch.setenv("SECRETARYAI_EMERGENCY_STOP", "true")
    state = KillSwitch(FakeDB(), redis).state(COMPANY)
    assert state.paused and state.source == "platform"


def test_emergency_stop_applies_even_with_autouse_override(monkeypatch):
    """The suite-wide 'running' fixture must never mask the platform stop."""
    monkeypatch.setenv("SECRETARYAI_EMERGENCY_STOP", "1")
    assert KillSwitch(FakeDB(), fakeredis.FakeRedis(decode_responses=True)).is_paused(COMPANY)


# ── Enforcement points ──────────────────────────────────────────────────────

def _paused(monkeypatch):
    from app.safety import kill_switch as ks_mod
    from app.safety.kill_switch import AutomationState

    monkeypatch.setattr(ks_mod.KillSwitch, "state",
                        lambda self, cid: AutomationState(True, "company", "stop"))


@pytest.mark.asyncio
async def test_action_engine_blocks_every_level_when_paused(monkeypatch):
    from app.actions.engine import ActionEngine

    _paused(monkeypatch)
    db = FakeDB()
    engine = ActionEngine(db)
    engine._execute = AsyncMock()
    engine._create_draft = AsyncMock()
    for action in ("calculate_health_score", "send_low_stock_alert", "draft_customer_email"):
        with pytest.raises(AutomationPausedError):
            await engine.process(action, {}, COMPANY, "user-1")
    engine._execute.assert_not_awaited()
    engine._create_draft.assert_not_awaited()
    statuses = {r["status"] for r in db.store["action_log"]}
    assert statuses == {"blocked"}


@pytest.mark.asyncio
async def test_policy_engine_denies_non_reads_but_allows_reads(monkeypatch):
    from app.domain.contracts import ActionClass, ActionProposal
    from app.domain.policy import PolicyEngine

    _paused(monkeypatch)
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.eq.return_value \
        .order.return_value.execute.return_value = MagicMock(data=[])
    db.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    engine = PolicyEngine(COMPANY, db)
    for cls in (ActionClass.DRAFT, ActionClass.COMMIT, ActionClass.DESTRUCTIVE):
        decision = await engine.evaluate(ActionProposal(
            action_type="send_email", action_class=cls, description="x",
            company_id=COMPANY, requested_by="system"))
        assert decision.effect == "deny" and decision.rule_name == "automation_paused"
    decision = await engine.evaluate(ActionProposal(
        action_type="read_invoices", action_class=ActionClass.READ, description="x",
        company_id=COMPANY, requested_by="system"))
    assert decision.effect == "allow"


@pytest.mark.asyncio
async def test_execution_gateway_stops_before_enqueue_when_paused(monkeypatch):
    from app.safety.outbound_watchdog import OutboundMessage
    from app.workflows.approved_execution import run_approved_external_action

    _paused(monkeypatch)
    gateway = MagicMock()
    gateway.enqueue = AsyncMock()
    effect = AsyncMock()
    with pytest.raises(AutomationPausedError):
        await run_approved_external_action(
            gateway=gateway, company_id=COMPANY, draft_id="d", idempotency_key="k",
            worker_id="w", external_action=effect,
            outbound=OutboundMessage(company_id=COMPANY, channel="email",
                                     recipients=("a@b.test",), approval_id="d"),
            watchdog=MagicMock(),
        )
    gateway.enqueue.assert_not_called()
    effect.assert_not_awaited()


@pytest.mark.asyncio
async def test_execution_gateway_rechecks_after_claim(monkeypatch):
    """A pause pressed while the job waited in the queue still stops the send."""
    from app.safety.outbound_watchdog import OutboundMessage
    from app.workflows.approved_execution import run_approved_external_action

    calls = []

    def guard(company_id, op):
        calls.append(op)
        if len(calls) > 1:
            raise AutomationPausedError(company_id, op, "company")

    gateway = MagicMock()
    gateway.enqueue = AsyncMock(return_value="e1")
    gateway.claim = AsyncMock(return_value="t1")
    gateway.finish = AsyncMock(return_value=True)
    effect = AsyncMock()
    with pytest.raises(AutomationPausedError):
        await run_approved_external_action(
            gateway=gateway, company_id=COMPANY, draft_id="d", idempotency_key="k",
            worker_id="w", external_action=effect,
            outbound=OutboundMessage(company_id=COMPANY, channel="email",
                                     recipients=("a@b.test",), approval_id="d"),
            watchdog=MagicMock(), automation_guard=guard,
        )
    effect.assert_not_awaited()
    gateway.finish.assert_awaited_once_with(COMPANY, "e1", "t1", "failed")


@pytest.mark.asyncio
async def test_approved_email_worker_stops_when_paused(monkeypatch):
    from app.workflows.approved_email_worker import simulate_approved_email

    monkeypatch.setenv("SECRETARYAI_EMAIL_WORKER_MODE", "simulate")
    monkeypatch.setenv("SECRETARYAI_TEST_DATABASE_ONLY", "1")
    _paused(monkeypatch)
    g = MagicMock()
    g.claim_email = AsyncMock(return_value={
        "claimed": True, "claim_token": "c", "recipient": "a@b.test",
        "subject": "s", "body": "b", "payload_sha256": "a" * 64})
    g.finish = AsyncMock(return_value=True)
    send = AsyncMock()
    with pytest.raises(AutomationPausedError):
        await simulate_approved_email(gateway=g, company_id=COMPANY, execution_id="e",
                                      worker_id="w", synthetic_delivery=send,
                                      watchdog=MagicMock())
    send.assert_not_awaited()
    g.finish.assert_awaited_once_with(COMPANY, "e", "c", "failed")


# ── More enforcement points: outbound channels, workflows, tasks, computer use ─

@pytest.mark.asyncio
async def test_alert_email_not_sent_when_paused(monkeypatch):
    from app.actions import email_actions

    _paused(monkeypatch)
    post = AsyncMock()
    monkeypatch.setattr(email_actions.httpx, "AsyncClient", MagicMock(side_effect=AssertionError))
    result = await email_actions.send_alert_email(
        {"to_email": "owner@ourco.test", "subject": "s", "body": "b"}, COMPANY)
    assert result["status"] == "blocked"
    post.assert_not_awaited()


@pytest.mark.asyncio
async def test_push_notifications_not_sent_when_paused(monkeypatch):
    from app.api import notifications

    _paused(monkeypatch)
    monkeypatch.setattr(notifications, "get_settings",
                        lambda: MagicMock(secretaryai_push_delivery_enabled=True))
    db = MagicMock()
    assert await notifications.send_push_notifications(db, COMPANY, "t", "b") is False
    db.table.assert_not_called()


def test_workflow_engine_refuses_start_and_advance_when_paused(monkeypatch):
    from app.workflows.engine import WorkflowEngine

    _paused(monkeypatch)
    db = MagicMock()
    engine = WorkflowEngine(db, COMPANY)
    with pytest.raises(AutomationPausedError):
        engine.start("low_stock_reorder", {})
    with pytest.raises(AutomationPausedError):
        engine.advance("run-1", {})
    db.table.assert_not_called()


@pytest.mark.parametrize("module", [
    "morning_briefing", "weekly_report", "inventory_alerts",
    "compliance_alerts", "workflow_runner", "cu_worker", "cash_alerts",
])
def test_acting_celery_tasks_check_kill_switch_per_company(module):
    import importlib
    import inspect

    mod = importlib.import_module(f"tasks.{module}")
    source = inspect.getsource(mod)
    assert f'automation_paused_for(db, company["id"], "{module}")' in source


def test_task_helper_skips_paused_company(monkeypatch):
    from tasks.base import automation_paused_for

    _paused(monkeypatch)
    assert automation_paused_for(MagicMock(), COMPANY, "x") is True


def test_task_helper_fails_closed_on_unreadable_state():
    from tasks.base import automation_paused_for

    assert automation_paused_for(BrokenDB(), COMPANY, "x") is True


@pytest.mark.asyncio
async def test_computer_use_engine_refuses_when_paused(monkeypatch):
    import sys
    import types

    _paused(monkeypatch)
    if "anthropic" not in sys.modules:
        monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(AsyncAnthropic=MagicMock()))
    from app.computer_use import engine as cu_engine

    monkeypatch.setattr(cu_engine.anthropic, "AsyncAnthropic", MagicMock())
    eng = cu_engine.ComputerUseEngine({"id": COMPANY}, db=MagicMock())
    eng._audit = AsyncMock()
    with pytest.raises(AutomationPausedError):
        await eng.extract_data("ScribeBase", "read orders")
    eng._audit.assert_not_awaited()


@pytest.mark.asyncio
async def test_computer_use_pause_mid_session_stops_before_next_action(monkeypatch):
    """Pausing while a session is running must stop the very next click."""
    import sys
    import types
    from types import SimpleNamespace

    from app.safety import kill_switch as ks_mod
    from app.safety.kill_switch import AutomationState

    if "anthropic" not in sys.modules:
        monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(AsyncAnthropic=MagicMock()))
    from app.computer_use import engine as cu_engine
    from app.computer_use import action_executor, screenshot_manager

    checks = []

    def state(self, cid):
        checks.append(cid)
        # Running at session start, paused from then on.
        return AutomationState(len(checks) > 1, "company")

    monkeypatch.setattr(ks_mod.KillSwitch, "state", state)
    monkeypatch.setattr(cu_engine.anthropic, "AsyncAnthropic", MagicMock())
    shots = MagicMock()
    shots.capture_b64 = AsyncMock(return_value="png")
    monkeypatch.setattr(screenshot_manager, "ScreenshotManager", lambda: shots)
    execute = AsyncMock()
    monkeypatch.setattr(action_executor.ActionExecutor, "execute", execute)

    eng = cu_engine.ComputerUseEngine({"id": COMPANY}, db=MagicMock())
    eng._audit = AsyncMock()
    eng.safety = MagicMock()
    eng.safety.check_action.return_value = (True, "")
    click = SimpleNamespace(type="tool_use", name="computer", id="t1",
                            input={"action": "left_click", "coordinate": [10, 10]})
    eng.client = MagicMock()
    eng.client.messages.create = AsyncMock(
        return_value=SimpleNamespace(content=[click], stop_reason="tool_use"))

    with pytest.raises(AutomationPausedError):
        await eng.extract_data("ScribeBase", "read orders")
    execute.assert_not_awaited()
    assert len(checks) == 2
    events = [c.args[0] for c in eng._audit.await_args_list]
    assert "computer_use_stopped_by_kill_switch" in events


def test_failed_audit_leaves_state_unchanged_and_cache_valid(redis):
    """A restart whose audit record cannot be written must not take effect."""
    db = FakeDB()
    ks = KillSwitch(db, redis)
    ks.set_paused(COMPANY, paused=True, actor_id="owner-1", actor_role="owner", reason="stop")
    db.fail_audit = True
    with pytest.raises(ConnectionError):
        ks.set_paused(COMPANY, paused=False, actor_id="owner-1", actor_role="owner")
    assert ks.is_paused(COMPANY) is True
    assert KillSwitch(db, fakeredis.FakeRedis(decode_responses=True)).is_paused(COMPANY) is True
    assert [a["action_type"] for a in db.store["action_log"]] == ["automation_paused"]


def test_change_uses_single_atomic_call_not_separate_writes(redis):
    db = MagicMock()
    db.rpc.return_value.execute.return_value = MagicMock(data={"paused": True})
    db.table.return_value.select.return_value.eq.return_value.limit.return_value \
        .execute.return_value = MagicMock(data=[{"paused": True, "allow_manager_toggle": False}])
    KillSwitch(db, redis).set_paused(COMPANY, paused=True, actor_id="o", actor_role="owner",
                                     reason="r")
    db.rpc.assert_called_once_with("change_automation_control", {
        "p_company_id": COMPANY, "p_actor_id": "o", "p_actor_role": "owner",
        "p_paused": True, "p_allow_manager_toggle": None, "p_reason": "r"})
    for call in db.table.call_args_list:
        assert call.args[0] != "action_log"
    assert not db.table.return_value.upsert.called
