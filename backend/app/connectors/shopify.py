"""
Shopify connector via Shopify Admin REST API.
Pulls orders and products to enrich QB data with e-commerce context.

Company config keys:
  shopify_shop_domain  (e.g. "mystore.myshopify.com")
  shopify_client_id + shopify_client_secret  (apps made since January 2026)
  shopify_access_token                       (older custom apps)
"""
from __future__ import annotations
import logging
from datetime import date, timedelta
from typing import Optional

log = logging.getLogger(__name__)


class ShopifyConnector:
    def __init__(self, shop_domain: str, access_token: str = "",
                 client_id: str = "", client_secret: str = ""):
        self._shop = shop_domain.rstrip("/")
        self._token = access_token
        self._client_id = client_id
        self._client_secret = client_secret
        self._base = f"https://{self._shop}/admin/api/2024-01"

    async def _headers(self) -> dict:
        """Request headers, exchanging the app's ID and secret for a 24-hour token if needed."""
        if not self._token:
            import httpx
            async with httpx.AsyncClient() as client:
                resp = await client.post(
                    f"https://{self._shop}/admin/oauth/access_token",
                    data={"grant_type": "client_credentials", "client_id": self._client_id,
                          "client_secret": self._client_secret},
                    timeout=15,
                )
                resp.raise_for_status()
                self._token = resp.json()["access_token"]
        return {"X-Shopify-Access-Token": self._token, "Content-Type": "application/json"}

    async def check_access(self) -> None:
        """Raise KeysRejected unless this store accepts the keys and lets us read orders."""
        import httpx
        from app.utils.provider_check import KeysRejected
        try:
            headers = await self._headers()
            async with httpx.AsyncClient() as client:
                resp = await client.get(f"https://{self._shop}/admin/oauth/access_scopes.json",
                                        headers=headers, timeout=15)
                resp.raise_for_status()
            scopes = {s.get("handle") for s in resp.json().get("access_scopes", [])}
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise KeysRejected("Shopify has no store at that address") from None
            if 400 <= exc.response.status_code < 500 and exc.response.status_code != 429:
                raise KeysRejected("Shopify did not accept these keys for that store") from None
            raise
        if not scopes & {"read_orders", "write_orders"}:
            raise KeysRejected("Shopify accepted the keys, but the app cannot read orders. "
                               "Give it the read_orders permission and try again.")

    async def get_recent_orders(self, days: int = 30) -> list[dict]:
        """Fetch recent Shopify orders as a list of dicts."""
        import httpx
        since = (date.today() - timedelta(days=days)).isoformat() + "T00:00:00Z"
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(
                    f"{self._base}/orders.json",
                    headers=await self._headers(),
                    params={
                        "status": "any",
                        "created_at_min": since,
                        "limit": 250,
                        "fields": "id,name,created_at,email,total_price,financial_status,line_items,customer",
                    },
                    timeout=15,
                )
                resp.raise_for_status()
                orders = resp.json().get("orders", [])

            return [
                {
                    "shopify_order_id": str(o["id"]),
                    "order_number": o.get("name", ""),
                    "customer_email": o.get("email", ""),
                    "customer_name": self._customer_name(o),
                    "order_date": o.get("created_at", "")[:10],
                    "total_amount": float(o.get("total_price", 0)),
                    "status": o.get("financial_status", ""),
                    "item_count": sum(li.get("quantity", 0) for li in o.get("line_items", [])),
                    "source": "shopify",
                }
                for o in orders
            ]
        except Exception as exc:
            log.error("Shopify get_recent_orders failed: %s", exc)
            return []

    async def get_recent_orders_with_lines(self, days: int = 7) -> list[dict]:
        """Read-only: recent orders in Shopify's REST shape, line items included.

        Used by the order queue. Unlike get_recent_orders, a failure is raised
        (not turned into an empty list) so the caller can report an outage.
        """
        import httpx
        since = (date.today() - timedelta(days=days)).isoformat() + "T00:00:00Z"
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{self._base}/orders.json",
                headers=await self._headers(),
                params={
                    "status": "open",
                    "created_at_min": since,
                    "limit": 250,
                    "fields": "id,name,created_at,email,line_items,customer,shipping_address",
                },
                timeout=15,
            )
            resp.raise_for_status()
            orders = resp.json().get("orders", [])
        if not isinstance(orders, list):
            raise ValueError("Shopify orders response is not a list")
        return [o for o in orders if isinstance(o, dict)]

    def _customer_name(self, order: dict) -> str:
        c = order.get("customer") or {}
        first = c.get("first_name", "")
        last = c.get("last_name", "")
        return f"{first} {last}".strip() or order.get("email", "Unknown")

    async def get_products(self, limit: int = 250) -> list[dict]:
        """Fetch product list — useful for cross-referencing with QB inventory."""
        import httpx
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(
                    f"{self._base}/products.json",
                    headers=await self._headers(),
                    params={"limit": limit, "fields": "id,title,handle,variants,status"},
                    timeout=15,
                )
                resp.raise_for_status()
                products = resp.json().get("products", [])

            result = []
            for p in products:
                for variant in p.get("variants", []):
                    result.append({
                        "shopify_product_id": str(p["id"]),
                        "shopify_variant_id": str(variant["id"]),
                        "title": p.get("title", ""),
                        "sku": variant.get("sku", ""),
                        "inventory_quantity": variant.get("inventory_quantity", 0),
                        "price": float(variant.get("price", 0)),
                        "source": "shopify",
                    })
            return result
        except Exception as exc:
            log.error("Shopify get_products failed: %s", exc)
            return []
