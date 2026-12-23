"""Connect a company's own Shopify store and FedEx / UPS / DHL accounts.

Only the owner may connect or disconnect. Keys are checked with the provider
first and saved only when the provider accepts them. Everything here reads from
the providers; nothing ships, buys or changes an order.
"""
from __future__ import annotations

import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db
from app.auth.rbac import get_current_user, require_permission
from app.config import get_settings
from app.connectors.saved_keys import (
    CARRIER_COLUMNS,
    CARRIER_SECRET_COLUMNS,
    clean_shop_domain,
    connection_status,
    open_saved_keys,
    pack_shopify,
    seal,
)
from app.connectors.shiptrack import ShipTrackConnector, clean_tracking_number
from app.connectors.shopify import ShopifyConnector
from app.middleware.module_guard import require_module_enabled
from app.services.entitlements import require_entitlement
from app.utils.audit import write_audit_event
from app.utils.provider_check import KeysRejected
from app.utils.rate_limiter import RedisRateLimiter, require_rate_limit

log = logging.getLogger(__name__)
router = APIRouter()

Provider = Literal["shopify", "fedex", "ups", "dhl"]
_COLUMNS = ("shopify_shop_domain", "shopify_access_token", *CARRIER_SECRET_COLUMNS)
_TRACKING_ROLES = {"owner", "manager", "back_office"}  # the roles that can open Logistics
_connect_limiter = RedisRateLimiter(max_calls=10, window_seconds=300, prefix="rl:connect-keys")
_track_limiter = RedisRateLimiter(max_calls=30, window_seconds=60, prefix="rl:track-parcel")


class ConnectBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    shop_domain: str = Field(default="", max_length=120)
    access_token: str = Field(default="", max_length=500)
    client_id: str = Field(default="", max_length=500)
    client_secret: str = Field(default="", max_length=500)


class TrackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tracking_number: str = Field(min_length=6, max_length=60)
    carrier: Optional[Literal["fedex", "ups", "dhl"]] = None


def _company_row(db, company_id: str) -> dict:
    try:
        rows = (db.table("companies").select(", ".join(_COLUMNS))
                .eq("id", company_id).limit(1).execute().data)
    except Exception as exc:
        log.error("Connections read failed (%s)", type(exc).__name__)
        raise HTTPException(503, "Connections are unavailable right now") from exc
    if not rows:
        raise HTTPException(404, "Company not found")
    return dict(rows[0])


def _save(db, user: dict, provider: str, values: dict, event: str) -> None:
    try:
        db.table("companies").update(values).eq("id", user["company_id"]).execute()
    except Exception as exc:
        log.error("Connection change failed (%s)", type(exc).__name__)
        raise HTTPException(503, "The change could not be saved. Try again.") from exc
    write_audit_event(db, company_id=user["company_id"], event_type=event,
                      actor_id=user["sub"], metadata={"provider": provider})


@router.get("")
async def list_connections(user: dict = Depends(get_current_user), db=Depends(get_db)):
    return connection_status(_company_row(db, user["company_id"]))


@router.put("/{provider}", dependencies=[Depends(require_rate_limit(_connect_limiter))])
async def connect(provider: Provider, body: ConnectBody,
                  user: dict = Depends(require_permission("manage_users")), db=Depends(get_db)):
    """Check the keys with the provider, then save them encrypted."""
    secret_key = get_settings().secret_key
    if provider == "shopify":
        shop = clean_shop_domain(body.shop_domain)
        if not shop:
            raise HTTPException(422, "Enter your store address, such as mystore.myshopify.com")
        if not body.access_token and not (body.client_id and body.client_secret):
            raise HTTPException(422, "Enter the client ID and secret, or an access token")
        keys = ({"access_token": body.access_token} if body.access_token
                else {"client_id": body.client_id, "client_secret": body.client_secret})
        check = ShopifyConnector(shop_domain=shop, **keys).check_access
        values = {"shopify_shop_domain": shop,
                  "shopify_access_token": seal(pack_shopify(**keys), secret_key)}
    else:
        columns = CARRIER_COLUMNS[provider]
        typed = {name: getattr(body, name) for name in columns}
        if not all(typed.values()):
            raise HTTPException(422, "Enter every key for this carrier")
        plain = {columns[name]: value for name, value in typed.items()}
        tracker = ShipTrackConnector(**plain)

        async def check() -> None:
            await tracker.check_access(provider)

        values = {column: seal(value, secret_key) for column, value in plain.items()}
    try:
        await check()
    except KeysRejected as exc:
        raise HTTPException(400, str(exc)) from None
    except Exception as exc:
        log.warning("Could not check provider keys (%s)", type(exc).__name__)
        raise HTTPException(503, "The service could not be reached to check the keys. "
                                 "Nothing was saved; try again.") from None
    _save(db, user, provider, values, "connection_added")
    return {"status": "connected"}


@router.delete("/{provider}")
async def disconnect(provider: Provider, user: dict = Depends(require_permission("manage_users")),
                     db=Depends(get_db)):
    columns = (("shopify_shop_domain", "shopify_access_token") if provider == "shopify"
               else tuple(CARRIER_COLUMNS[provider].values()))
    _save(db, user, provider, {c: None for c in columns}, "connection_removed")
    return {"status": "disconnected"}


# Same switch and plan as the rest of Logistics, where this is shown.
@router.post("/track", dependencies=[
    Depends(require_module_enabled("logistics_enabled", "Logistics")),
    Depends(require_entitlement("logistics_pipeline")),
    Depends(require_rate_limit(_track_limiter)),
])
async def track_parcel(body: TrackBody, user: dict = Depends(get_current_user), db=Depends(get_db)):
    """Look up one parcel with the company's own carrier account."""
    if user.get("role") not in _TRACKING_ROLES:
        raise HTTPException(403, "Your role cannot look up parcels")
    number = clean_tracking_number(body.tracking_number)
    if not number:
        raise HTTPException(422, "Enter a tracking number using only letters and numbers")
    cfg = _company_row(db, user["company_id"])
    open_saved_keys(cfg, get_settings().secret_key)
    tracker = ShipTrackConnector(**{c: cfg.get(c) or "" for c in CARRIER_SECRET_COLUMNS})
    carrier = body.carrier or tracker.detect_carrier(number)
    if carrier == "unknown":
        raise HTTPException(422, "Choose the carrier for this tracking number")
    return await tracker.track(number, carrier)
