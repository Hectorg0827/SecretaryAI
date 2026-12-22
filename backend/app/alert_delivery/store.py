"""Database access. Every query is scoped by company_id (and user_id where per-user)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.alert_delivery.channels import ALL_CHANNELS, DEFAULT_PREFERENCES, LANGUAGES


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def is_unique_violation(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    return code == "23505" or "23505" in str(exc) or "duplicate key" in str(exc).lower()


def rows(result: Any) -> list[dict]:
    data = getattr(result, "data", None)
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def get_preferences(db, company_id: str, user_id: str) -> dict:
    found = rows(
        db.table("alert_channel_preferences").select("*")
        .eq("company_id", company_id).eq("user_id", user_id).execute()
    )
    prefs = dict(DEFAULT_PREFERENCES)
    if found:
        row = found[0]
        if row.get("language") in LANGUAGES:
            prefs["language"] = row["language"]
        for key in ("urgent_channels", "routine_channels"):
            value = row.get(key)
            if isinstance(value, list):
                prefs[key] = [c for c in value if c in ALL_CHANNELS]
    return prefs


def save_preferences(db, company_id: str, user_id: str, prefs: dict) -> None:
    db.table("alert_channel_preferences").upsert(
        {
            "company_id": company_id,
            "user_id": user_id,
            "language": prefs["language"],
            "urgent_channels": prefs["urgent_channels"],
            "routine_channels": prefs["routine_channels"],
            "updated_at": iso(utcnow()),
        },
        on_conflict="company_id,user_id",
    ).execute()


def contact_points(db, company_id: str, user_id: str) -> list[dict]:
    return rows(
        db.table("alert_contact_points").select("*")
        .eq("company_id", company_id).eq("user_id", user_id).execute()
    )


def active_contact(db, company_id: str, user_id: str, channel: str) -> dict | None:
    found = rows(
        db.table("alert_contact_points").select("*")
        .eq("company_id", company_id).eq("user_id", user_id)
        .eq("channel", channel).eq("status", "active").execute()
    )
    return found[0] if found else None


def invalidate_pending_codes(db, company_id: str, user_id: str, channel: str, now: str) -> None:
    """A revocation must not be undone by a code issued before it (phone or Telegram link)."""
    db.table("alert_verification_codes").update({"consumed_at": now}) \
        .eq("company_id", company_id).eq("user_id", user_id).eq("channel", channel) \
        .is_("consumed_at", "null").execute()


def revoke_contact(db, company_id: str, user_id: str, channel: str, via: str) -> None:
    now = iso(utcnow())
    db.table("alert_contact_points").update(
        {"status": "revoked", "revoked_at": now, "revoked_via": via, "updated_at": now}
    ).eq("company_id", company_id).eq("user_id", user_id).eq("channel", channel).execute()
    invalidate_pending_codes(db, company_id, user_id, channel, now)


def revoke_by_address(db, channel: str, address: str, via: str) -> list[tuple[str, str]]:
    """Inbound STOP: revoke every active contact point using this address on this channel.

    The address comes from a signature-verified provider webhook, so it is the
    real sender; it may be registered by more than one user/company and all of
    them stop.
    """
    matches = rows(
        db.table("alert_contact_points").select("id,company_id,user_id")
        .eq("channel", channel).eq("address", address).execute()
    )
    now = iso(utcnow())
    for row in matches:
        db.table("alert_contact_points").update(
            {"status": "revoked", "revoked_at": now, "revoked_via": via, "updated_at": now}
        ).eq("id", row["id"]).eq("company_id", row["company_id"]).execute()
        invalidate_pending_codes(db, row["company_id"], row["user_id"], channel, now)
    return [(row["company_id"], row["user_id"]) for row in matches]


def recent_deliveries(db, company_id: str, user_id: str, limit: int = 20) -> list[dict]:
    return rows(
        db.table("alert_deliveries")
        .select("id,channel,alert_type,severity,status,attempts,error_code,created_at,sent_at")
        .eq("company_id", company_id).eq("user_id", user_id)
        .order("created_at", desc=True).limit(limit).execute()
    )


def log_action(db, company_id: str, actor: str, action_type: str, status: str, data: dict) -> None:
    """Best-effort audit row in action_log (never contains message text or full numbers)."""
    try:
        db.table("action_log").insert({
            "company_id": company_id,
            "actor": actor,
            "action_type": action_type,
            "autonomy_level": "notify",
            "description": f"{actor} → {action_type}",
            "data_involved": data,
            "status": status,
            "created_at": iso(utcnow()),
        }).execute()
    except Exception:
        import logging
        logging.getLogger(__name__).warning("alert delivery audit write failed")
