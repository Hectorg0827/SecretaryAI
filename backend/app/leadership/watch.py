"""Watch items: topics the owner asked Lola to keep an eye on.

"Keep an eye on New Jersey rules for RTDs" becomes a structured, *proposed*
watch item (topic, region, product type, frequency). It is checked by the
background research job only after a person confirms it.
"""
from __future__ import annotations

import ipaddress
import logging
from datetime import datetime, timezone
from typing import Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

log = logging.getLogger(__name__)

TABLE = "watch_items"
_COLUMNS = (
    "id,company_id,topic,region,product_type,frequency,feed_urls,keywords,status,created_via,"
    "created_by,confirmed_by,confirmed_at,last_checked_at,created_at,updated_at"
)


class WatchNotFound(LookupError):
    pass


class WatchStoreUnavailable(RuntimeError):
    pass


def validate_feed_url(url: str) -> str:
    """HTTPS only, a real host name, no credentials, no private address literal."""
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Feed links must be https:// addresses")
    host = parts.hostname.lower()
    if host in {"localhost"} or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("Feed links must be public addresses")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("Feed links must use a host name, not an IP address")
    if len(url) > 2000:
        raise ValueError("Feed link is too long")
    return url


def _clean_words(values: list[str], limit: int, max_len: int) -> list[str]:
    out: list[str] = []
    for raw in values or []:
        text = " ".join(str(raw).split())[:max_len]
        if text and text.casefold() not in {o.casefold() for o in out}:
            out.append(text)
    if len(out) > limit:
        raise ValueError(f"At most {limit} values allowed")
    return out


class WatchFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    topic: str = Field(min_length=1, max_length=200)
    region: str = Field(default="", max_length=80)
    product_type: str = Field(default="", max_length=80)
    frequency: Literal["daily", "weekly", "monthly"] = "weekly"
    feed_urls: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)

    @field_validator("feed_urls")
    @classmethod
    def _feeds(cls, value: list[str]) -> list[str]:
        urls = [validate_feed_url(u) for u in value or [] if str(u).strip()]
        if len(urls) > 10:
            raise ValueError("At most 10 feeds per watch item")
        return list(dict.fromkeys(urls))

    @field_validator("keywords")
    @classmethod
    def _keywords(cls, value: list[str]) -> list[str]:
        return _clean_words(value, 20, 60)


class WatchCreate(WatchFields):
    pass


class WatchUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    topic: Optional[str] = Field(default=None, min_length=1, max_length=200)
    region: Optional[str] = Field(default=None, max_length=80)
    product_type: Optional[str] = Field(default=None, max_length=80)
    frequency: Optional[Literal["daily", "weekly", "monthly"]] = None
    feed_urls: Optional[list[str]] = None
    keywords: Optional[list[str]] = None
    status: Optional[Literal["active", "paused", "archived"]] = None

    @field_validator("feed_urls")
    @classmethod
    def _feeds(cls, value):
        return None if value is None else WatchFields._feeds(value)

    @field_validator("keywords")
    @classmethod
    def _keywords(cls, value):
        return None if value is None else _clean_words(value, 20, 60)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rows(result) -> list[dict]:
    data = getattr(result, "data", None)
    if not isinstance(data, list):
        raise WatchStoreUnavailable("Watch item storage returned no result")
    return [r for r in data if isinstance(r, dict)]


def _run(call, message: str) -> list[dict]:
    try:
        return _rows(call())
    except WatchStoreUnavailable:
        raise
    except Exception as exc:
        log.warning("Watch item storage unavailable")
        raise WatchStoreUnavailable(message) from exc


def list_watch_items(db, company_id: str, *, statuses: list[str] | None = None) -> list[dict]:
    def call():
        q = db.table(TABLE).select(_COLUMNS).eq("company_id", company_id)
        q = q.in_("status", statuses or ["proposed", "active", "paused"])
        return q.order("created_at", desc=True).limit(200).execute()
    return [r for r in _run(call, "Watch items unavailable") if r.get("company_id") == company_id]


def get_watch_item(db, company_id: str, item_id: str) -> dict:
    rows = _run(lambda: db.table(TABLE).select(_COLUMNS).eq("company_id", company_id)
                .eq("id", item_id).limit(1).execute(), "Watch items unavailable")
    if not rows or rows[0].get("company_id") != company_id:
        raise WatchNotFound(item_id)
    return rows[0]


def create_watch_item(db, company_id: str, user_id: str | None, body: WatchCreate, *,
                      created_via: str = "web", confirm: bool = False) -> dict:
    now = _now()
    record = {
        **body.model_dump(), "company_id": company_id, "created_by": user_id,
        "created_via": created_via, "status": "active" if confirm else "proposed",
        "confirmed_by": user_id if confirm else None, "confirmed_at": now if confirm else None,
        "created_at": now, "updated_at": now,
    }
    rows = _run(lambda: db.table(TABLE).insert(record).execute(), "Watch item could not be saved")
    if len(rows) != 1 or rows[0].get("company_id") != company_id:
        raise WatchStoreUnavailable("Watch item save not confirmed")
    return rows[0]


def _update(db, company_id: str, item_id: str, changes: dict) -> dict:
    changes = {**changes, "updated_at": _now()}
    rows = _run(lambda: db.table(TABLE).update(changes).eq("company_id", company_id)
                .eq("id", item_id).execute(), "Watch item could not be updated")
    if len(rows) != 1 or rows[0].get("company_id") != company_id:
        raise WatchNotFound(item_id)
    return rows[0]


def update_watch_item(db, company_id: str, item_id: str, body: WatchUpdate) -> dict:
    current = get_watch_item(db, company_id, item_id)
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        return current
    if changes.get("status") in ("active", "paused") and current.get("status") == "proposed":
        raise ValueError("Confirm a proposed watch item first")
    return _update(db, company_id, item_id, changes)


def confirm_watch_item(db, company_id: str, item_id: str, user_id: str | None) -> dict:
    current = get_watch_item(db, company_id, item_id)
    if current.get("status") != "proposed":
        raise ValueError("Only a proposed watch item can be confirmed")
    return _update(db, company_id, item_id,
                   {"status": "active", "confirmed_by": user_id, "confirmed_at": _now()})


def mark_checked(db, company_id: str, item_id: str, when: str) -> None:
    _update(db, company_id, item_id, {"last_checked_at": when})
