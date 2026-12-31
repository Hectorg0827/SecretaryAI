"""Store and read a company's own Shopify and parcel-carrier keys.

Keys live in existing ``companies`` columns and are always encrypted. They are
write-only for people: no endpoint ever returns one.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Mapping

from app.utils.encryption import decrypt, encrypt

log = logging.getLogger(__name__)

# provider -> {key name typed by the owner: companies column}
CARRIER_COLUMNS: dict[str, dict[str, str]] = {
    "fedex": {"client_id": "fedex_api_key", "client_secret": "fedex_secret_key"},
    "ups": {"client_id": "ups_client_id", "client_secret": "ups_client_secret"},
    "dhl": {"client_id": "dhl_api_key"},
}
CARRIER_SECRET_COLUMNS = tuple(c for cols in CARRIER_COLUMNS.values() for c in cols.values())

# Only a real Shopify store address: the store's keys are sent to this host.
_SHOP = re.compile(r"[a-z0-9][a-z0-9-]{0,60}\.myshopify\.com")


def clean_shop_domain(raw: str) -> str | None:
    value = (raw or "").strip().lower()
    value = re.sub(r"^https?://", "", value).rstrip("/")
    return value if _SHOP.fullmatch(value) else None


def pack_shopify(*, access_token: str = "", client_id: str = "", client_secret: str = "") -> str:
    """One text value for the single Shopify key column (encrypted by the caller)."""
    if access_token:
        return json.dumps({"access_token": access_token})
    return json.dumps({"client_id": client_id, "client_secret": client_secret})


def _unpack_shopify(text: str) -> dict:
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Unexpected Shopify key format")
    return {k: str(data.get(k) or "") for k in ("access_token", "client_id", "client_secret")}


def seal(value: str, secret_key: str) -> str:
    return encrypt(value, secret_key)


def open_saved_keys(cfg: dict, secret_key: str) -> None:
    """Decrypt this company's saved keys in ``cfg`` for the connectors.

    A key that cannot be read counts as not connected; it never breaks the
    rest of the company's connections.
    """
    for column in CARRIER_SECRET_COLUMNS:
        if cfg.get(column):
            try:
                cfg[column] = decrypt(cfg[column], secret_key)
            except ValueError:
                log.warning("A saved carrier key could not be read")
                cfg[column] = ""
    if cfg.get("shopify_access_token"):
        try:
            keys = _unpack_shopify(decrypt(cfg["shopify_access_token"], secret_key))
        except ValueError:
            log.warning("The saved Shopify key could not be read")
            keys = {}
        cfg["shopify_access_token"] = keys.get("access_token", "")
        cfg["shopify_client_id"] = keys.get("client_id", "")
        cfg["shopify_client_secret"] = keys.get("client_secret", "")


def connection_status(row: Mapping) -> dict:
    """What people may see: whether each connection is set up, never its keys."""
    shop = bool(row.get("shopify_shop_domain") and row.get("shopify_access_token"))
    status: dict = {"shopify": {"connected": shop,
                                "shop_domain": row.get("shopify_shop_domain") if shop else None}}
    for provider, columns in CARRIER_COLUMNS.items():
        status[provider] = {"connected": all(row.get(c) for c in columns.values())}
    return status
