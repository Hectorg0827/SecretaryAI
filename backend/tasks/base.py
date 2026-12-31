"""
Shared helpers for Celery tasks — DB connection, adapter factory, task locks.
"""
import contextlib
import logging
from datetime import date
from supabase import create_client, Client
from app.config import get_settings
from app.connectors.unified_adapter import UnifiedDataAdapter

log = logging.getLogger(__name__)
settings = get_settings()

# ── Supabase singleton for tasks (pooled) ─────────────────────────────────────
_supabase_client: Client | None = None


def get_supabase() -> Client:
    global _supabase_client
    if _supabase_client is None:
        _supabase_client = create_client(
            settings.supabase_url, settings.supabase_service_role_key
        )
    return _supabase_client


# ── Redis-backed task idempotency lock ────────────────────────────────────────

@contextlib.contextmanager
def task_lock(task_name: str, ttl_seconds: int = 3600):
    """
    Acquire a Redis distributed lock for a task (keyed by task_name + today's date).
    Yields True if the lock was acquired, False if another worker already holds it.

    Prefer the `locked_task` decorator below for Celery tasks — it keeps the
    lock held for the whole run. If you use this context manager directly, the
    ENTIRE body must sit inside the `with` block:

        with task_lock("overnight_scan") as acquired:
            if not acquired:
                log.info("Already running — skipping")
                return
            ... do work (still inside the with) ...

    The lock is released automatically on exit (or after ttl_seconds if the
    process dies before the context manager exits).
    """
    import redis as redis_lib

    lock_key = f"task_lock:{task_name}:{date.today().isoformat()}"
    r = redis_lib.from_url(settings.redis_url, decode_responses=True)

    acquired = r.set(lock_key, "1", nx=True, ex=ttl_seconds)
    try:
        yield bool(acquired)
    finally:
        if acquired:
            try:
                r.delete(lock_key)
            except Exception:
                pass  # Lock TTL will expire it anyway


def locked_task(task_name, ttl_seconds: int = 3600):
    """
    Decorator: hold the idempotency lock for the ENTIRE task run.

    The previous call-site pattern
        with task_lock(name) as acquired:
            if not acquired: return {"skipped": True}
        ...work...
    released the lock at the end of the `with` block — i.e. before the work
    started — so two workers could still process the same files/jobs. This
    keeps the lock held until the wrapped function returns.

    `task_name` may be a str or a callable(*args, **kwargs) -> str (for tasks
    whose lock key depends on their arguments, e.g. per-company runs).
    """
    import functools
    import sys as _sys

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            name = task_name(*args, **kwargs) if callable(task_name) else task_name
            # Resolve task_lock through the task's own module so test patches
            # like patch("tasks.overnight.task_lock") still take effect.
            mod = _sys.modules.get(fn.__module__)
            _lock = getattr(mod, "task_lock", task_lock)
            with _lock(name, ttl_seconds=ttl_seconds) as acquired:
                if not acquired:
                    log.info("%s already running — skipping", name)
                    return {"skipped": True}
                return fn(*args, **kwargs)
        return wrapper
    return deco


def get_active_companies(db: Client) -> list[dict]:
    """Companies with an active QuickBooks connection and a live subscription."""
    from app.middleware.subscription_guard import companies_with_access

    result = (
        db.table("companies")
        .select("*")
        .neq("qb_connection_status", "disconnected")
        .execute()
    )
    return companies_with_access(db, result.data or [])


def _refresh_qbo_if_needed(company: dict, cfg: dict, db) -> None:
    """
    Proactively refresh the QBO access token if it expires within 10 minutes.
    Updates cfg in-place and persists new tokens + expiry to the DB.
    """
    import asyncio
    from datetime import datetime, timezone, timedelta
    from app.utils.qbo_refresh_coordination import refresh_qbo_task
    from app.utils.qbo_token_store import QBOReconnectRequired

    expires_at_str = company.get("qbo_token_expires_at")
    if not expires_at_str:
        return  # No expiry tracked — skip (will refresh on next QBO API 401)

    try:
        expires_at = datetime.fromisoformat(expires_at_str)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
    except ValueError:
        return

    if datetime.now(timezone.utc) < expires_at - timedelta(minutes=10):
        return  # Still valid for >10 minutes — no refresh needed

    refresh_token = cfg.get("qbo_refresh_token")
    if not refresh_token:
        return

    try:
        from app.auth.oauth import refresh_qbo_token
        rotated = refresh_qbo_task(company, cfg, db, refresh_qbo_token)
        if rotated:
            log.info("QBO access token refreshed for company %s", company["id"])
    except QBOReconnectRequired:
        log.warning("QBO needs reconnect for company %s", company["id"])
        raise
    except Exception:
        # Never log provider messages: HTTP exceptions can contain credentials.
        log.warning("QBO token refresh failed for company %s", company["id"])
        raise RuntimeError("QBO proactive token refresh failed") from None


def build_adapter(company: dict) -> UnifiedDataAdapter:
    """Build a UnifiedDataAdapter from a company row."""
    from app.utils.encryption import decrypt
    cfg: dict = dict(company)

    # Decrypt sensitive fields
    if cfg.get("qbo_access_token"):
        cfg["qbo_access_token"] = decrypt(cfg["qbo_access_token"], settings.secret_key)
    if cfg.get("qbo_refresh_token"):
        cfg["_qbo_expected_refresh_ciphertext"] = cfg["qbo_refresh_token"]
        cfg["qbo_refresh_token"] = decrypt(cfg["qbo_refresh_token"], settings.secret_key)
    if cfg.get("google_access_token"):
        cfg["google_access_token"] = decrypt(cfg["google_access_token"], settings.secret_key)
    if cfg.get("google_refresh_token"):
        cfg["google_refresh_token"] = decrypt(cfg["google_refresh_token"], settings.secret_key)
    # Match the request adapter: Outlook's persisted rotated tokens and client
    # secret are ciphertext.
    if cfg.get("ms_access_token"):
        cfg["ms_access_token"] = decrypt(cfg["ms_access_token"], settings.secret_key)
    if cfg.get("ms_refresh_token"):
        cfg["_ms_expected_refresh_ciphertext"] = cfg["ms_refresh_token"]
        cfg["ms_refresh_token"] = decrypt(cfg["ms_refresh_token"], settings.secret_key)
    if cfg.get("ms_client_secret"):
        cfg["ms_client_secret"] = decrypt(cfg["ms_client_secret"], settings.secret_key)
    from app.connectors.saved_keys import open_saved_keys
    open_saved_keys(cfg, settings.secret_key)
    cfg["ms_client_id"] = cfg.get("ms_client_id") or getattr(settings, "ms_client_id", "")
    cfg["ms_client_secret"] = cfg.get("ms_client_secret") or getattr(settings, "ms_client_secret", "")

    # Proactively refresh QBO access token if close to expiry
    if cfg.get("qbo_access_token") and cfg.get("qbo_refresh_token"):
        _refresh_qbo_if_needed(company, cfg, get_supabase())

    # Build gmail_credentials dict that GmailConnector expects (refresh token if expired)
    if cfg.get("google_access_token") and cfg.get("google_refresh_token"):
        google_creds = {
            "token":         cfg["google_access_token"],
            "refresh_token": cfg["google_refresh_token"],
            "client_id":     settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "token_uri":     "https://oauth2.googleapis.com/token",
        }
        try:
            from app.auth.oauth import refresh_google_token_if_needed
            from app.utils.encryption import encrypt
            updated_creds, was_refreshed = refresh_google_token_if_needed(google_creds)
            if was_refreshed:
                db = get_supabase()
                new_encrypted = encrypt(updated_creds["token"], settings.secret_key)
                db.table("companies").update({
                    "google_access_token": new_encrypted,
                }).eq("id", company["id"]).execute()
                google_creds["token"] = updated_creds["token"]
        except Exception as exc:
            # Never log provider messages: OAuth errors can contain
            # credential-bearing URLs and tokens. The class name is enough
            # to tell a network failure from a rejected grant.
            log.warning("Google token refresh failed in task (%s)", type(exc).__name__)
        cfg["gmail_credentials"] = google_creds

    # Map column names to adapter config keys
    cfg.setdefault("qbo_client_id", settings.intuit_client_id)
    cfg.setdefault("qbo_client_secret", settings.intuit_client_secret)
    cfg.setdefault("conductor_api_key", settings.conductor_api_key)

    return UnifiedDataAdapter(cfg)


# ── Kill switch for scheduled tasks ───────────────────────────────────────────

def automation_paused_for(db, company_id: str, task_name: str) -> bool:
    """True if the company's automation is paused (or its state is unreadable).

    Every Celery task that acts or notifies calls this per company and skips
    the company when it returns True. Reads elsewhere are unaffected.
    """
    from app.safety.kill_switch import KillSwitch

    state = KillSwitch(db).state(company_id)
    if state.paused:
        log.info("%s skipped for a paused company (%s)", task_name, state.source)
        return True
    return False
