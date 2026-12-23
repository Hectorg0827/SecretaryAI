"""
JWT session token management with JTI-based revocation.

On logout, the token's JTI (unique ID) is written to Redis for as long as the
token could still be used OR refreshed: its remaining lifetime plus the
refresh window. get_current_user and /auth/refresh check the blacklist.

Redis can lose recent writes when it restarts, so a restarted store cannot
prove that an older session was never logged out. Sessions issued before the
running Redis started are therefore refused and the user signs in again.
"""
import uuid
import logging
import hmac
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from jwt.exceptions import PyJWTError
import bcrypt

from app.config import get_settings

settings = get_settings()
ALGORITHM = "HS256"

_REVOKE_PREFIX = "jwt_revoked:"
# Token iat and Redis uptime are both whole seconds; sessions issued this close
# to a Redis start are treated as older than it.
_STORE_START_MARGIN_SECONDS = 2
log = logging.getLogger(__name__)


class RevocationStoreUnavailable(RuntimeError):
    """A JWT cannot be trusted while the revocation backend is unavailable."""


def _revocation_alarm(operation: str, exc: Exception) -> None:
    # CRITICAL log goes to the production log stream; Sentry receives an event
    # when configured. Operations must page on this signal or /health failures.
    log.critical("SECURITY Redis revocation store unavailable during %s", operation, exc_info=True)
    try:
        import sentry_sdk
        sentry_sdk.capture_exception(exc)
    except Exception:
        log.exception("Sentry unavailable while reporting revocation outage")



def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    to_encode["exp"] = now + (
        expires_delta or timedelta(minutes=settings.access_token_expire_minutes)
    )
    # Compared with the Redis start time by is_token_revoked().
    to_encode.setdefault("iat", int(now.timestamp()))
    to_encode.setdefault("jti", str(uuid.uuid4()))  # unique token ID for revocation
    # Token *scope* separates full user sessions ("access") from special-purpose
    # tokens minted with the same key (2FA pre-auth "2fa_pending", long-lived
    # "connector"). get_current_user only accepts "access"; without this, any
    # HS256 token signed with SECRET_KEY was a full session.
    to_encode.setdefault("scope", "access")
    return jwt.encode(to_encode, settings.secret_key, algorithm=ALGORITHM)


# Reject unusually large caller-controlled JWTs before any signature operation.
# Ordinary HS256 session tokens are far smaller than 8 KiB.
MAX_TOKEN_LENGTH = 8192


def _decode_signed_token(token: str, *, allow_expired: bool = False) -> Optional[dict]:
    """Single signed-token validator for user sessions, 2FA and refresh.

    HS256 is the only allowed algorithm. Both fresh and expired decoders require
    an expiry and validate nbf/iat; the caller still enforces scope, actor
    revocation and the refresh window. Never parse JWTs without verifying HMAC.
    """
    if not isinstance(token, str) or not 0 < len(token) <= MAX_TOKEN_LENGTH:
        return None
    try:
        payload = jwt.decode(
            token, settings.secret_key, algorithms=[ALGORITHM],
            options={"verify_exp": not allow_expired, "require": ["exp"]},
        )
        # PyJWT validates expiry but accepts some numeric-string exp values;
        # the application requires an actual JSON integer timestamp.
        exp = payload.get("exp")
        if isinstance(exp, bool) or not isinstance(exp, int) or exp <= 0:
            return None
        return payload
    except (PyJWTError, TypeError, ValueError):
        return None


def decode_access_token(token: str) -> Optional[dict]:
    return _decode_signed_token(token)


def decode_refresh_candidate(token: str) -> Optional[dict]:
    """Verified-signature token, expiry unchecked ONLY for bounded rotation."""
    return _decode_signed_token(token, allow_expired=True)


def revoke_token(token: str) -> None:
    """
    Add the token's JTI to the Redis revocation blacklist (logout).

    The entry must outlive the token itself: /auth/refresh accepts a token
    that expired up to `refresh_token_expire_days` ago, so a blacklist entry
    that lapsed at the token's expiry would let a logged-out token be
    exchanged for a fresh session. TTL = remaining lifetime + refresh window.
    """
    payload = decode_access_token(token)
    if not payload:
        return

    jti = payload.get("jti")
    exp = payload.get("exp")
    if not jti or not exp:
        return

    remaining = max(1, int(exp - datetime.now(timezone.utc).timestamp()))
    ttl = remaining + int(settings.refresh_token_expire_days * 86400)
    try:
        import redis as redis_lib
        r = redis_lib.from_url(settings.redis_url, decode_responses=True)
        r.setex(f"{_REVOKE_PREFIX}{jti}", ttl, "1")
    except Exception as exc:
        _revocation_alarm("revoke_token", exc)
        raise RevocationStoreUnavailable("Redis revocation store unavailable") from exc


def _predates_revocation_store(client, issued_at: Optional[int]) -> bool:
    """True when the running Redis cannot vouch for a session this old.

    A logout recorded before Redis last started may have been lost with it.
    A missing issue time is treated as too old.
    """
    if isinstance(issued_at, bool) or not isinstance(issued_at, int):
        return True
    uptime = int(client.info("server")["uptime_in_seconds"])
    store_started_at = datetime.now(timezone.utc).timestamp() - uptime
    return issued_at < store_started_at + _STORE_START_MARGIN_SECONDS


def is_token_revoked(jti: str, issued_at: Optional[int] = None) -> bool:
    """True if the JTI is blacklisted, or was issued before Redis last started."""
    try:
        import redis as redis_lib
        r = redis_lib.from_url(settings.redis_url, decode_responses=True)
        if r.exists(f"{_REVOKE_PREFIX}{jti}") == 1:
            return True
        return _predates_revocation_store(r, issued_at)
    except Exception as exc:
        _revocation_alarm("is_token_revoked", exc)
        raise RevocationStoreUnavailable("Redis revocation store unavailable") from exc


def blacklist_jti(jti: str, ttl_seconds: int) -> None:
    """
    Directly blacklist a JTI for `ttl_seconds`.

    Unlike revoke_token(), this does not decode/verify a token, so it works for
    already-expired tokens — required for single-use refresh-token rotation
    (invalidating the presented token when a new one is issued).
    """
    if not jti or ttl_seconds <= 0:
        return
    try:
        import redis as redis_lib
        r = redis_lib.from_url(settings.redis_url, decode_responses=True)
        r.setex(f"{_REVOKE_PREFIX}{jti}", int(ttl_seconds), "1")
    except Exception as exc:
        _revocation_alarm("blacklist_jti", exc)
        raise RevocationStoreUnavailable("Redis revocation store unavailable") from exc


def claim_jti_once(jti: str, ttl_seconds: int) -> bool:
    """Atomically consume a refresh JTI; exactly one concurrent caller wins."""
    if not jti or not isinstance(ttl_seconds, int) or ttl_seconds <= 0:
        return False
    try:
        import redis as redis_lib
        r = redis_lib.from_url(settings.redis_url, decode_responses=True)
        # The very same Redis key is consulted by all authenticated routes.
        return r.set(f"{_REVOKE_PREFIX}{jti}", "1", nx=True, ex=ttl_seconds) is True
    except Exception as exc:
        _revocation_alarm("claim_jti_once", exc)
        raise RevocationStoreUnavailable("Redis revocation store unavailable") from exc


def password_session_version(user_id: str, hashed_password: str) -> str:
    """Bind a session to durable credentials without publishing their bcrypt hash.

    The keyed digest changes whenever the password hash changes. No DB schema
    migration or process-local revocation state is required. Staging sessions
    without this claim must re-authenticate when enforcement is enabled.
    """
    if not user_id or not hashed_password:
        raise ValueError("Missing account credential state")
    message = f"{user_id}:{hashed_password}".encode("utf-8")
    return hmac.new(settings.secret_key.encode("utf-8"), message, hashlib.sha256).hexdigest()


def hash_password(password: str) -> str:
    encoded = password.encode("utf-8")
    if len(encoded) > 72 or b"\x00" in encoded:
        raise ValueError("Password must be at most 72 UTF-8 bytes and contain no null characters")
    return bcrypt.hashpw(encoded, bcrypt.gensalt(rounds=12)).decode("ascii")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        encoded = plain.encode("utf-8")
        if len(encoded) > 72 or b"\x00" in encoded:
            return False  # Never silently truncate a submitted credential.
        return bcrypt.checkpw(encoded, hashed.encode("ascii"))
    except (ValueError, TypeError, UnicodeError):
        return False  # Malformed stored hashes cannot authenticate or crash login.
