"""
FastAPI dependencies shared across API routes.

  get_db()      → Supabase service-role client (module-level singleton — pooled)
  get_adapter() → UnifiedDataAdapter built from the current user's company row
"""
import logging
from typing import Optional

from fastapi import Depends, HTTPException

from app.auth.rbac import get_current_user
from app.config import get_settings
from app.utils.encryption import decrypt, encrypt
from app.utils.steady_db import steady

log = logging.getLogger(__name__)

# ── Module-level Supabase singleton (connection pooling) ──────────────────────
# Re-using one client avoids creating a new HTTP session per request.
# The supabase-py client is thread-safe for read operations.
_db_client = None


def get_db():
    """Return the module-level Supabase service-role client (pooled)."""
    global _db_client
    if _db_client is None:
        from supabase import create_client
        settings = get_settings()
        _db_client = steady(create_client(settings.supabase_url, settings.supabase_service_role_key))
    return _db_client


def _load_company(company_id: str, db):
    """Fetch company row from Supabase."""
    result = db.table("companies").select("*").eq("id", company_id).execute()
    if not result.data:
        raise HTTPException(status_code=404, detail="Company not found")
    return result.data[0]


def get_adapter(
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """
    Build a UnifiedDataAdapter for the authenticated user's company.
    Decrypts OAuth tokens before constructing the adapter.
    Raises 404 if company not found, 503 if QB not connected.
    """
    from app.connectors.unified_adapter import UnifiedDataAdapter

    settings = get_settings()
    company = _load_company(user["company_id"], db)

    cfg = dict(company)

    # Decrypt sensitive tokens
    if cfg.get("qbo_access_token"):
        cfg["qbo_access_token"] = decrypt(cfg["qbo_access_token"], settings.secret_key)
    if cfg.get("qbo_refresh_token"):
        cfg["_qbo_expected_refresh_ciphertext"] = cfg["qbo_refresh_token"]
        cfg["qbo_refresh_token"] = decrypt(cfg["qbo_refresh_token"], settings.secret_key)
    if cfg.get("google_access_token"):
        cfg["google_access_token"] = decrypt(cfg["google_access_token"], settings.secret_key)
    if cfg.get("google_refresh_token"):
        cfg["google_refresh_token"] = decrypt(cfg["google_refresh_token"], settings.secret_key)
    # Outlook rotation persists encrypted tokens; both must be decrypted before
    # UnifiedDataAdapter constructs the Graph connector. The client secret is
    # stored encrypted too and is sent to Microsoft on every token refresh.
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

    # Build the gmail_credentials dict that GmailConnector expects.
    # Refresh the access token proactively if it is expired before building the adapter.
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
            updated_creds, was_refreshed = refresh_google_token_if_needed(google_creds)
            if was_refreshed:
                new_encrypted = encrypt(updated_creds["token"], settings.secret_key)
                db.table("companies").update({
                    "google_access_token": new_encrypted,
                }).eq("id", user["company_id"]).execute()
                cfg["google_access_token"] = updated_creds["token"]
                google_creds["token"] = updated_creds["token"]
                from app.utils.log_safety import sanitize_log_value
                log.info("Google access token refreshed for company %s", sanitize_log_value(user["company_id"]))
        except Exception as exc:
            log.warning("Google token refresh failed (continuing with existing token): %s", type(exc).__name__)

        cfg["gmail_credentials"] = google_creds

    # Fill in app-level credentials
    cfg.setdefault("qbo_client_id", settings.intuit_client_id)
    cfg.setdefault("qbo_client_secret", settings.intuit_client_secret)
    cfg.setdefault("conductor_api_key", settings.conductor_api_key)

    adapter = UnifiedDataAdapter(cfg)
    adapter.set_db(db)
    return adapter


def verify_qbo_ar_preview_unique_realm(
    *, db, company_id: str, realm_id: str,
) -> None:
    """Fail closed if the same QBO realm is mapped to another tenant.

    Database is queried by service-role only after the authenticated Owner
    and staging checks. Return no other company's identity or ledger data.
    """
    if (not isinstance(company_id, str) or not company_id
            or not isinstance(realm_id, str) or not realm_id.strip()):
        raise PermissionError("AR preview realm identity not verified")
    rows = (
        db.table("companies")
        .select("id")
        .eq("qb_type", "online")
        .eq("qbo_realm_id", realm_id)
        .limit(2)
        .execute()
    )
    result = getattr(rows, "data", None)
    if (not isinstance(result, list) or len(result) != 1
            or not isinstance(result[0], dict)
            or result[0].get("id") != company_id):
        raise PermissionError("AR preview realm mapping is not exclusive")


def get_qbo_ar_preview_adapter(*, user: dict, db):
    """Build only the tenant's verified QBO connector for staging AR acceptance.

    Unlike the general-purpose adapter dependency, this deliberately skips
    Gmail OAuth refresh and omits all email, messaging, and other employees'
    connector credentials. QBO OAuth token rotation can still persist as
    necessary to execute a read-only provider query.
    """
    from app.connectors.unified_adapter import UnifiedDataAdapter

    company_id = user.get("company_id") if isinstance(user, dict) else None
    if not isinstance(company_id, str) or not company_id:
        raise PermissionError("AR preview company identity not verified")
    settings = get_settings()
    if (settings.secretaryai_deployment_env.strip().lower() != "staging"
            or settings.intuit_environment != "sandbox"):
        raise PermissionError("AR preview QBO connection requires staging sandbox")
    company = _load_company(company_id, db)
    if (not isinstance(company, dict) or company.get("id") != company_id
            or company.get("qb_type") != "online"
            or company.get("qb_connection_status") != "connected"):
        raise PermissionError("AR preview QBO connection not verified")

    verify_qbo_ar_preview_unique_realm(
        db=db, company_id=company_id, realm_id=company["qbo_realm_id"],
    )

    access_ciphertext = company.get("qbo_access_token")
    refresh_ciphertext = company.get("qbo_refresh_token")
    realm_id = company.get("qbo_realm_id")
    client_id = company.get("qbo_client_id") or settings.intuit_client_id
    client_secret = company.get("qbo_client_secret") or settings.intuit_client_secret
    if any(not isinstance(value, str) or not value.strip()
           for value in (
               access_ciphertext, refresh_ciphertext, realm_id,
               client_id, client_secret,
           )):
        raise PermissionError("AR preview QBO credentials not verified")

    access_token = decrypt(access_ciphertext, settings.secret_key)
    refresh_token = decrypt(refresh_ciphertext, settings.secret_key)
    if (not isinstance(access_token, str) or not access_token.strip()
            or not isinstance(refresh_token, str) or not refresh_token.strip()):
        raise PermissionError("AR preview QBO credentials could not be decoded")

    # Only these QBO keys cross into UnifiedDataAdapter. In particular no
    # gmail_credentials, ms_access_token or other unrelated integration token
    # can trigger work as a side effect of AR finance acceptance.
    qb_only_config = {
        "id": company_id,
        "company_id": company_id,
        "qb_type": "online",
        "_qbo_only": True,
        "qbo_client_id": client_id,
        "qbo_client_secret": client_secret,
        "qbo_access_token": access_token,
        "qbo_refresh_token": refresh_token,
        "_qbo_expected_refresh_ciphertext": refresh_ciphertext,
        "qbo_realm_id": realm_id,
    }
    # This preview uses QBO's direct GET reader. Do not attach AccessRouter,
    # which would retain a DB handle and enable unrelated data access paths.
    return UnifiedDataAdapter(qb_only_config)


def verify_qbo_ar_preview_connection(*, db, company_id: str, expected_realm: str):
    """Recheck the authoritative tenant's QBO realm after provider reads.

    An owner's QBO connection can be replaced mid-request; never return
    aggregates from the old realm as if they belong to the new connection.
    This is a synchronous DB read intended to be offloaded from the route.
    """
    if (not isinstance(company_id, str) or not company_id
            or not isinstance(expected_realm, str) or not expected_realm):
        raise PermissionError("AR preview connection identity not verified")
    company = _load_company(company_id, db)
    if (not isinstance(company, dict) or company.get("id") != company_id
            or company.get("qb_type") != "online"
            or company.get("qb_connection_status") != "connected"
            or company.get("qbo_realm_id") != expected_realm):
        raise PermissionError("AR preview QBO connection changed")
    verify_qbo_ar_preview_unique_realm(
        db=db, company_id=company_id, realm_id=expected_realm,
    )


def claim_qbo_ar_preview_window(*, company_id: str, seconds: int = 60) -> bool:
    """Cross-replica, fail-closed cooldown for expensive QBO sandbox GET passes.

    Redis keys contain only a SHA-256 company fingerprint, never a realm ID,
    token, customer identity, or financial result. Redis unavailability blocks
    the preview rather than bypassing the per-tenant throttle.
    """
    import hashlib
    import redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    if (not isinstance(company_id, str) or not company_id
            or not isinstance(seconds, int) or not 1 <= seconds <= 3600):
        raise PermissionError("AR preview cooldown identity not verified")
    key = "lionbi:staging:ar-preview:" + hashlib.sha256(
        company_id.encode("utf-8")
    ).hexdigest()
    try:
        # This method is offloaded to a thread by FastAPI. asyncio.wait_for
        # cannot cancel an already-running blocking Redis socket operation;
        # enforce the deadline *in the socket client* as well. Redis 6.1
        # otherwise defaults to no connect/read socket timeout.
        client = redis.from_url(
            get_settings().redis_url,
            decode_responses=True,
            socket_connect_timeout=0.75,
            socket_timeout=1.0,
            retry_on_timeout=False,
            # redis-py 6.1 defaults to retrying failed commands with
            # backoff; explicitly disable all retries to keep this call
            # within the 3-second FastAPI thread-await deadline.
            retry=Retry(NoBackoff(), 0),
        )
        try:
            return client.set(key, "1", nx=True, ex=seconds) is True
        finally:
            client.close()
    except Exception:
        # Fail closed; never expose Redis URLs, passwords, or connection errors.
        raise RuntimeError("AR preview cooldown unavailable") from None
