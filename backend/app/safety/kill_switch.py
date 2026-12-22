"""Company-wide automation kill switch.

One tap by the owner (or a manager, if the owner allows it) stops ALL
automation for the company: Lola's actions, policy-approved commits, workflow
runs, approved-email delivery, alert/briefing tasks, computer use and every
outbound channel. Reads (dashboards, chat answers, reports on screen) stay
allowed.

* Source of truth: ``public.automation_controls`` (one row per company).
* Cache: Redis key ``lionbi:automation:{company_id}`` with a short TTL, so a
  stale cache can never outlive ``CACHE_TTL_SECONDS``. Pausing writes the DB
  first, then overwrites the cache.
* Fail closed: if neither Redis nor the database can say "running", the
  company is treated as paused.
* Platform-wide emergency stop: ``SECRETARYAI_EMERGENCY_STOP=true`` pauses
  every company at once without touching the database.
* Every pause/resume/permission change is written to ``action_log``.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from typing import Any, Optional

log = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 30
_REDIS_PREFIX = "lionbi:automation:"
_TRUE = {"1", "true", "yes", "on"}


class AutomationPausedError(RuntimeError):
    """Raised when automation is paused for the company (or the platform)."""

    def __init__(self, company_id: str | None, operation: str, source: str):
        self.company_id = company_id
        self.operation = operation
        self.source = source
        super().__init__(
            f"Automation is paused ({source}); '{operation}' was not performed"
        )


class KillSwitchPermissionError(PermissionError):
    """The caller may not change the kill switch."""


@dataclass(frozen=True)
class AutomationState:
    paused: bool
    source: str  # "company" | "platform" | "unavailable" | "default"
    reason: Optional[str] = None
    changed_by: Optional[str] = None
    changed_at: Optional[str] = None
    allow_manager_toggle: bool = False

    def to_public(self) -> dict[str, Any]:
        data = asdict(self)
        data["platform_emergency_stop"] = self.source == "platform"
        return data


def platform_emergency_stop() -> bool:
    return os.getenv("SECRETARYAI_EMERGENCY_STOP", "").strip().lower() in _TRUE


def _default_redis():
    import redis as redis_lib
    from app.config import get_settings

    return redis_lib.from_url(
        get_settings().redis_url, decode_responses=True,
        socket_connect_timeout=1, socket_timeout=1,
    )


class KillSwitch:
    """Reads and changes the automation state of one company at a time."""

    def __init__(self, db: Any, redis_client: Any = None):
        self._db = db
        self._redis = redis_client

    # ── Reading ──────────────────────────────────────────────────────────────

    def _database(self):
        if self._db is None:
            from app.api.deps import get_db
            self._db = get_db()
        return self._db

    def _r(self):
        if self._redis is None:
            self._redis = _default_redis()
        return self._redis

    def state(self, company_id: str | None) -> AutomationState:
        if platform_emergency_stop():
            return AutomationState(True, "platform", "Platform emergency stop is on")
        if not company_id or not isinstance(company_id, str):
            return AutomationState(True, "unavailable", "Company is unknown")

        key = _REDIS_PREFIX + company_id
        try:
            cached = self._r().get(key)
            if cached:
                data = json.loads(cached)
                if isinstance(data, dict) and isinstance(data.get("paused"), bool):
                    return AutomationState(
                        paused=data["paused"], source=data.get("source", "company"),
                        reason=data.get("reason"), changed_by=data.get("changed_by"),
                        changed_at=data.get("changed_at"),
                        allow_manager_toggle=bool(data.get("allow_manager_toggle")),
                    )
        except Exception:
            log.warning("Kill-switch cache unavailable; reading database")

        try:
            result = (
                self._database().table("automation_controls")
                .select("paused,reason,changed_by,changed_at,allow_manager_toggle")
                .eq("company_id", company_id)
                .limit(1)
                .execute()
            )
            rows = result.data
            if not isinstance(rows, list):
                raise TypeError("unexpected kill-switch response")
        except Exception:
            log.error("Kill-switch state unreadable; failing closed")
            return AutomationState(True, "unavailable", "Automation state could not be read")

        if rows:
            row = rows[0]
            paused = row.get("paused")
            if not isinstance(paused, bool):
                return AutomationState(True, "unavailable", "Automation state is invalid")
            state = AutomationState(
                paused=paused, source="company" if paused else "default",
                reason=row.get("reason"), changed_by=row.get("changed_by"),
                changed_at=str(row["changed_at"]) if row.get("changed_at") else None,
                allow_manager_toggle=bool(row.get("allow_manager_toggle")),
            )
        else:
            state = AutomationState(False, "default")
        self._cache(company_id, state)
        return state

    def _cache(self, company_id: str, state: AutomationState) -> None:
        try:
            self._r().set(
                _REDIS_PREFIX + company_id, json.dumps(asdict(state)),
                ex=CACHE_TTL_SECONDS,
            )
        except Exception:
            log.warning("Kill-switch cache write failed")

    def is_paused(self, company_id: str | None) -> bool:
        return self.state(company_id).paused

    def ensure_allowed(self, company_id: str | None, operation: str) -> None:
        state = self.state(company_id)
        if state.paused:
            raise AutomationPausedError(company_id, operation, state.source)

    # ── Changing ─────────────────────────────────────────────────────────────

    def _authorize(self, company_id: str, role: str, *, owner_only: bool) -> AutomationState:
        if role == "owner":
            return self.state(company_id)
        if owner_only or role != "manager":
            raise KillSwitchPermissionError("Only the owner can do this")
        current = self._read_row(company_id)
        if not current.get("allow_manager_toggle"):
            raise KillSwitchPermissionError("The owner has not allowed managers to do this")
        return self.state(company_id)

    def _read_row(self, company_id: str) -> dict:
        result = (
            self._database().table("automation_controls")
            .select("paused,allow_manager_toggle")
            .eq("company_id", company_id).limit(1).execute()
        )
        rows = result.data if isinstance(result.data, list) else []
        return rows[0] if rows else {}

    def _change(
        self, company_id: str, *, actor_id: str, actor_role: str,
        paused: bool | None = None, allow_manager_toggle: bool | None = None,
        reason: str | None = None,
    ) -> None:
        """Change the state and write its audit row in ONE database transaction.

        ``public.change_automation_control`` (migration 20261221120400) updates
        automation_controls and inserts the action_log row together and
        re-checks the owner/manager permission under a row lock. If the audit
        insert fails, the state change is rolled back.
        """
        result = self._database().rpc("change_automation_control", {
            "p_company_id": company_id,
            "p_actor_id": actor_id,
            "p_actor_role": actor_role,
            "p_paused": paused,
            "p_allow_manager_toggle": allow_manager_toggle,
            "p_reason": reason,
        }).execute()
        if not isinstance(getattr(result, "data", None), dict):
            raise RuntimeError("unexpected automation-control response")
        # Only after the transaction committed: drop the cache so every worker
        # reloads the DB truth (the TTL bounds staleness if Redis is down).
        try:
            self._r().delete(_REDIS_PREFIX + company_id)
        except Exception:
            log.warning("Kill-switch cache invalidation failed; TTL bounds staleness")

    def set_paused(
        self, company_id: str, *, paused: bool, actor_id: str, actor_role: str,
        reason: str | None = None,
    ) -> AutomationState:
        self._authorize(company_id, actor_role, owner_only=False)
        reason = (reason or "").strip()[:500] or None
        self._change(company_id, actor_id=actor_id, actor_role=actor_role,
                     paused=bool(paused), reason=reason)
        return self.state(company_id)

    def set_manager_allowed(
        self, company_id: str, *, allowed: bool, actor_id: str, actor_role: str,
    ) -> AutomationState:
        self._authorize(company_id, actor_role, owner_only=True)
        self._change(company_id, actor_id=actor_id, actor_role=actor_role,
                     allow_manager_toggle=bool(allowed))
        return self.state(company_id)


# ── Module-level helpers used at every enforcement point ────────────────────

def get_kill_switch(db: Any = None) -> KillSwitch:
    # db=None resolves lazily to the service client on the first DB read, so a
    # misconfigured client also fails closed instead of crashing the caller.
    return KillSwitch(db)


def ensure_automation_allowed(company_id: str | None, operation: str, db: Any = None) -> None:
    """Raise AutomationPausedError unless automation may run for the company."""
    get_kill_switch(db).ensure_allowed(company_id, operation)


def automation_paused(company_id: str | None, db: Any = None) -> bool:
    return get_kill_switch(db).is_paused(company_id)
