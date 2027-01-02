"""
QuickBooks Online connector via Intuit REST API + OAuth 2.0.
No desktop app required — all cloud-to-cloud.
"""
import json
import logging
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

import httpx

from app.connectors.base import (
    Customer,
    Invoice,
    InventoryItem,
    Payment,
    PurchaseOrder,
    QuickBooksAdapter,
)
from app.utils.qbo_token_store import QBOReconnectRequired
from app.connectors.delivery_address import delivered_to
from app.connectors.invoice_integrity import (
    decimal_field,
    invoice_balance,
    optional_decimal_field,
    require_invoice_lines,
    unique_line_id,
)

log = logging.getLogger(__name__)

# Starts the private note of an invoice Lion BI makes to a supplier. Such an
# invoice is money owed, not a sale.
BILL_BACK_MARK = "Lion BI bill back"

QBO_PRODUCTION_BASE = "https://quickbooks.api.intuit.com/v3/company"
QBO_SANDBOX_BASE = "https://sandbox-quickbooks.api.intuit.com/v3/company"
QBO_OAUTH_TOKEN_URL = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"


class QBOReportAuthenticationUnavailable(RuntimeError):
    """The read-only sandbox report could not obtain valid OAuth credentials."""


_SALES_REP_FIELD_NAMES = frozenset({
    "sales rep", "salesrep", "sales representative", "rep", "salesperson", "sales person",
})


_CUSTOM_FIELD_QUERY = re.compile(
    r"\s*select\s+\*\s+from\s+(Invoice|SalesReceipt|CreditMemo|RefundReceipt|PurchaseOrder)\b", re.IGNORECASE)


def _is_sales_rep_field(name: object) -> bool:
    return isinstance(name, str) and " ".join(name.casefold().split()) in _SALES_REP_FIELD_NAMES


def _source_currency(raw: dict) -> str | None:
    """QBO CurrencyRef.value when present (multicurrency companies), else None."""
    ref = raw.get("CurrencyRef")
    value = ref.get("value") if isinstance(ref, dict) else None
    if isinstance(value, str) and len(value.strip()) == 3 and value.strip().isalpha():
        return value.strip().upper()
    return None


def _invoice_sales_rep(raw: dict) -> str | None:
    """Value of the invoice's 'Sales Rep' custom field, or None when blank/absent."""
    fields = raw.get("CustomField")
    if not isinstance(fields, list):
        return None
    for field in fields:
        if not isinstance(field, dict) or not _is_sales_rep_field(field.get("Name")):
            continue
        value = field.get("StringValue")
        if isinstance(value, str):
            cleaned = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())
            if cleaned:
                return cleaned[:80]
    return None


def sales_rep_field_status_from_preferences(prefs: object) -> str:
    """'configured' when an enabled sales-form custom field is named Sales Rep,
    'missing' when sales-form custom fields are readable but none is, else 'unknown'."""
    if not isinstance(prefs, dict):
        return "unknown"
    sales_forms = prefs.get("SalesFormsPrefs")
    groups = sales_forms.get("CustomField") if isinstance(sales_forms, dict) else None
    if not isinstance(groups, list):
        return "unknown"
    names: dict[str, str] = {}
    enabled: dict[str, bool] = {}
    for group in groups:
        entries = group.get("CustomField") if isinstance(group, dict) else None
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict) or not isinstance(entry.get("Name"), str):
                continue
            key = entry["Name"]
            suffix = key[-1:] if key[-1:].isdigit() else ""
            if "UseSalesCustom" in key and suffix:
                enabled[suffix] = entry.get("BooleanValue") is True
            elif "SalesCustomName" in key and suffix:
                names[suffix] = entry.get("StringValue") or ""
    if not names and not enabled:
        return "unknown"
    for slot, name in names.items():
        if _is_sales_rep_field(name) and enabled.get(slot, True):
            return "configured"
    return "missing"


def item_brand_hint(raw: dict) -> str | None:
    """Auto brand for a QBO item: its parent item / category name, if any."""
    if not isinstance(raw, dict):
        return None
    parent = raw.get("ParentRef")
    name = parent.get("name") if isinstance(parent, dict) else None
    if not (isinstance(name, str) and name.strip()):
        full = raw.get("FullyQualifiedName")
        if isinstance(full, str) and ":" in full:
            name = full.split(":", 1)[0]
    if isinstance(name, str):
        name = " ".join(name.split())[:80]
        return name or None
    return None


_PAGING_ATTEMPTS = 3


class QBOPagesMoved(ValueError):
    """The same record came back on two pages, so this read is not usable."""


class QBOnlineAdapter(QuickBooksAdapter):
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        access_token: str,
        refresh_token: str,
        realm_id: str,
        on_token_refresh=None,
    ):
        # Never accept a caller-supplied environment override: a staging caller
        # must not be able to send OAuth-bearing requests to a production API.
        # The deployment setting is validated at startup and is authoritative.
        from app.config import get_settings
        environment = get_settings().intuit_environment
        if environment not in ("sandbox", "production"):
            raise ValueError("Unsupported Intuit environment")
        self._base_url = (
            QBO_SANDBOX_BASE if environment == "sandbox" else QBO_PRODUCTION_BASE
        )
        self._client_id = client_id
        self._client_secret = client_secret
        self._access_token = access_token
        self._refresh_token = refresh_token
        self._realm_id = realm_id
        self._on_token_refresh = on_token_refresh  # callback to persist new tokens

    # ------------------------------------------------------------------
    # Token management
    # ------------------------------------------------------------------

    async def _refresh_access_token(self) -> None:
        from app.utils.qbo_token_store import QBOInvalidGrant, QBOReconnectRequired

        cfg = getattr(self, "_qbo_refresh_config", None)
        if (not self._refresh_token
                or (cfg and cfg.get("qb_connection_status") == "disconnected")):
            # A revoked connection must never send null/cleared credentials
            # to Intuit; the user must complete OAuth again.
            raise QBOReconnectRequired("QuickBooks needs to be reconnected")

        async def request_tokens() -> dict:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.post(
                    QBO_OAUTH_TOKEN_URL,
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": self._refresh_token,
                    },
                    auth=(self._client_id, self._client_secret),
                    headers={"Accept": "application/json"},
                )
                if response.status_code == 400:
                    # Never include the Intuit response in an exception or log.
                    try:
                        invalid = response.json().get("error") == "invalid_grant"
                    except (ValueError, AttributeError):
                        invalid = False
                    if invalid:
                        raise QBOInvalidGrant("QuickBooks needs to be reconnected")
                response.raise_for_status()
                return response.json()

        async def persist_tokens(tokens: dict) -> None:
            if self._on_token_refresh:
                await self._on_token_refresh(
                    access_token=tokens["access_token"],
                    refresh_token=tokens["refresh_token"],
                    expires_in=tokens.get("expires_in", 3600),
                )

        cfg = getattr(self, "_qbo_refresh_config", None)
        if cfg and cfg.get("id") and cfg.get("_qbo_expected_refresh_ciphertext"):
            from app.utils.qbo_refresh_coordination import refresh_qbo_web
            access, refresh = await refresh_qbo_web(cfg, request_tokens, persist_tokens)
            self._access_token, self._refresh_token = access, refresh
            return

        # Direct standalone adapters have no company row to coordinate. Keep
        # the existing callback-before-in-memory contract, failing closed.
        try:
            tokens = await request_tokens()
        except QBOInvalidGrant:
            raise QBOReconnectRequired("QuickBooks needs to be reconnected") from None
        await persist_tokens(tokens)
        self._access_token = tokens["access_token"]
        self._refresh_token = tokens["refresh_token"]

    def _headers(self) -> dict:
        cfg = getattr(self, "_qbo_refresh_config", None)
        if (not self._access_token
                or (cfg and cfg.get("qb_connection_status") == "disconnected")):
            raise QBOReconnectRequired("QuickBooks needs to be reconnected")
        return {
            "Authorization": f"Bearer {self._access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def _post(self, entity: str, payload: dict, *, request_id: Optional[str] = None) -> dict:
        """POST (create) a QBO entity. ``request_id`` makes a retry idempotent."""
        if self._recent is not None:
            self._recent.forget()
        url = f"{self._base_url}/{self._realm_id}/{entity}"
        params = {"minorversion": "70", **({"requestid": request_id} if request_id else {})}
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                url,
                json=payload,
                params=params,
                headers=self._headers(),
            )
            if response.status_code == 401:
                await self._refresh_access_token()
                response = await client.post(
                    url,
                    json=payload,
                    params=params,
                    headers=self._headers(),
                )
            response.raise_for_status()
            return response.json()

    async def _get_entity(self, entity: str, entity_id: str) -> dict:
        """GET a single QBO entity by ID (needed to obtain SyncToken for updates)."""
        url = f"{self._base_url}/{self._realm_id}/{entity}/{entity_id}"
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.get(
                url,
                params={"minorversion": "70"},
                headers=self._headers(),
            )
            if response.status_code == 401:
                await self._refresh_access_token()
                response = await client.get(
                    url,
                    params={"minorversion": "70"},
                    headers=self._headers(),
                )
            response.raise_for_status()
            return response.json()

    async def _query(self, sql: str) -> dict:
        """Execute a QBO query using Intuit's SQL-like query language."""
        url = f"{self._base_url}/{self._realm_id}/query"
        params = {"query": sql, "minorversion": "70"}
        # QuickBooks leaves fields made with its current custom fields page (a Sales Rep on
        # an invoice, say) out of the answer unless they are asked for.
        if _CUSTOM_FIELD_QUERY.match(sql) and not self._custom_fields_refused:
            params["include"] = "enhancedAllCustomFields"
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.get(url, params=params, headers=self._headers())
            if response.status_code == 401:
                await self._refresh_access_token()
                response = await client.get(url, params=params, headers=self._headers())
            if response.status_code in (400, 403) and params.pop("include", None):
                # Never lose the sales themselves over an optional field.
                response = await client.get(url, params=params, headers=self._headers())
                if response.is_success:
                    self._custom_fields_refused = True
                    log.warning("QuickBooks refused the custom field option; sales rep names may be missing")

            response.raise_for_status()
            return response.json()

    _custom_fields_refused = False

    async def get_profit_loss_report_read_only(
        self, date_from: date, date_to: date,
    ) -> dict:
        """GET the QBO accrual Profit & Loss report; never issue an entity POST.

        The report is an independent ledger-oriented comparison source, not a
        certification that invoice headers and recognized revenue must match.
        """
        if not isinstance(date_from, date) or not isinstance(date_to, date) or date_from >= date_to:
            raise ValueError("Profit and Loss requires an increasing date window")
        url = f"{self._base_url}/{self._realm_id}/reports/ProfitAndLoss"
        params = {
            "start_date": date_from.isoformat(),
            "end_date": date_to.isoformat(),
            "accounting_method": "Accrual",
            "summarize_column_by": "Total",
            "minorversion": "70",
        }
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.get(url, params=params, headers=self._headers())
            if response.status_code == 401:
                try:
                    await self._refresh_access_token()
                except QBOReconnectRequired:
                    raise
                except Exception:
                    # Report diagnostics must distinguish an OAuth refresh
                    # failure from a bad P&L query without exposing token data.
                    raise QBOReportAuthenticationUnavailable(
                        "QuickBooks sandbox authorization unavailable"
                    ) from None
                response = await client.get(url, params=params, headers=self._headers())
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or "Fault" in payload:
                raise ValueError("QBO Profit and Loss report envelope invalid")
            return payload

    _recent = None

    def reuse_recent_reads(self, scope: str) -> None:
        """Share unchanged pages between questions (see app.connectors.qbo_recent)."""
        from app.connectors.qbo_recent import RecentReads
        self._recent = RecentReads(self, f"{scope}|{self._base_url}|{self._realm_id}")

    async def changed_since(self, since: str, entities: str) -> tuple[bool, str]:
        """(whether any of ``entities`` changed since then, QuickBooks' own current time)."""
        url = f"{self._base_url}/{self._realm_id}/cdc"
        params = {"entities": entities, "changedSince": since, "minorversion": "70"}
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(url, params=params, headers=self._headers())
            if response.status_code == 401:
                await self._refresh_access_token()
                response = await client.get(url, params=params, headers=self._headers())
            response.raise_for_status()
            data = response.json()
        groups, now = data.get("CDCResponse"), data.get("time")
        if not isinstance(now, str) or not isinstance(groups, list) or not groups:
            raise ValueError("QBO change response is incomplete")
        changed = False
        for group in groups:
            answers = group.get("QueryResponse") if isinstance(group, dict) else None
            if not isinstance(answers, list) or "Fault" in group:
                raise ValueError("QBO change response is incomplete")
            changed = changed or any(answers)
        return changed, now

    async def _query_all(
        self, entity: str, where: str = "", *, record_limit: int | None = None,
    ) -> list[dict]:
        """Every record of a QBO entity, reusing unchanged pages when that is switched on."""
        if self._recent is not None:
            return await self._recent.read(entity, where, record_limit)
        return await self._read_pages(entity, where, record_limit=record_limit)

    async def _read_pages(
        self, entity: str, where: str = "", *, record_limit: int | None = None,
    ) -> list[dict]:
        """Every record of a QBO entity, each exactly once.

        QuickBooks pages by position. Records added or edited while pages are
        being read can move between pages, so a read that sees the same record
        twice is thrown away and started again instead of being used.
        """
        order = "ORDERBY Id "
        for attempt in range(_PAGING_ATTEMPTS):
            try:
                return await self._read_pages_once(entity, where, record_limit, order)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 400 or not order:
                    raise
                # This record type cannot be sorted by Id; read it unsorted.
                order = ""
            except QBOPagesMoved:
                if attempt == _PAGING_ATTEMPTS - 1:
                    raise
                log.info("QuickBooks records moved while reading %s; reading again", entity)
        return await self._read_pages_once(entity, where, record_limit, order)

    async def _read_pages_once(self, entity: str, where: str, record_limit: int | None, order: str) -> list[dict]:
        results: list[dict] = []
        seen_ids: set[str] = set()
        page_size = 1000
        start = 1

        while True:
            where_clause = f"WHERE {where} " if where else ""
            # Without a fixed order QuickBooks may repeat or skip records
            # between pages once there are more than page_size of them.
            sql = (f"SELECT * FROM {entity} {where_clause}{order}"
                   f"STARTPOSITION {start} MAXRESULTS {page_size}")
            data = await self._query(sql)

            if isinstance(data, dict) and "Fault" in data:
                raise ValueError("QBO provider returned a Fault")
            query_response = data.get("QueryResponse") if isinstance(data, dict) else None
            if not isinstance(query_response, dict):
                raise ValueError("QBO source response missing valid QueryResponse")
            if entity not in query_response:
                # Intuit also returns {"QueryResponse": {}, "time": ...}
                # for a successful empty page, including after a full page.
                # Require the provider response timestamp for that otherwise
                # ambiguous representation; faults and malformed envelopes fail.
                provider_empty = (
                    not query_response
                    and isinstance(data.get("time"), str)
                    and bool(data["time"].strip())
                )
                if query_response.get("totalCount") == 0 or provider_empty:
                    items = []
                else:
                    raise ValueError(f"QBO QueryResponse missing {entity} results")
            else:
                items = query_response[entity]
            if not isinstance(items, list):
                raise ValueError(f"QBO {entity} source results must be a list")
            for item in items:
                entity_id = item.get("Id") if isinstance(item, dict) else None
                if not entity_id:
                    raise ValueError(f"QBO {entity} record missing Id")
                if entity_id in seen_ids:
                    raise QBOPagesMoved(f"QBO {entity} pagination returned duplicate Id")
                seen_ids.add(entity_id)
            results.extend(items)
            if record_limit is not None and len(results) > record_limit:
                raise ValueError("QBO paginated read exceeds bounded document coverage")

            if len(items) < page_size:
                break
            start += page_size

        return results

    # ------------------------------------------------------------------
    # Normalizers
    # ------------------------------------------------------------------

    def _normalize_customer(self, raw: dict) -> Customer:
        billing = raw.get("BillAddr") or {}
        return Customer(
            id=raw["Id"],
            qb_id=raw["Id"],
            name=raw.get("DisplayName", ""),
            email=(raw.get("PrimaryEmailAddr") or {}).get("Address"),
            phone=(raw.get("PrimaryPhone") or {}).get("FreeFormNumber"),
            state=billing.get("CountrySubDivisionCode"),
            balance=Decimal(str(raw.get("Balance") or 0)),
            # BalanceWithJobs is the open balance including sub-customers,
            # not sales. QBO customer records carry no sales total.
            total_sales=None,
        )

    @staticmethod
    def _invoice_status(raw: dict, total: Decimal, balance: Decimal) -> str:
        """Preserve Intuit's void signal before deriving payment status.

        The QBO void operation retains an active invoice, zeros its amounts,
        and prepends "Voided" to PrivateNote (Intuit Invoice API reference).
        Zero-valued non-void invoices must not be mislabeled as void.
        """
        note = raw.get("PrivateNote")
        if (
            total == 0 and balance == 0
            and isinstance(note, str)
            and note.lstrip().casefold().startswith("voided")
        ):
            return "void"
        return "open" if balance > 0 else "paid"

    def _normalize_invoice(self, raw: dict) -> Invoice:
        # Missing financial source fields cannot be interpreted as paid/zero.
        for required in ("Id", "TxnDate", "TotalAmt", "Balance"):
            if raw.get(required) is None or raw.get(required) == "":
                raise ValueError(f"QBO invoice missing {required}")
        total = decimal_field(raw["TotalAmt"], "QBO TotalAmt")
        balance = decimal_field(raw["Balance"], "QBO Balance")
        invoice_balance(total, balance, "QBO Balance")

        raw_lines = require_invoice_lines(raw.get("Line"), total, "QBO")
        line_items: list[dict] = []
        seen_line_ids: set[str] = set()
        non_sales_types = {
            "TaxLineDetail", "DiscountLineDetail", "SubTotalLineDetail",
            "DescriptionOnly",
        }
        # A bundle holds its products in lines of its own.
        sold: list[dict] = []
        for line in raw_lines:
            if line.get("DetailType") != "GroupLineDetail":
                sold.append(line)
                continue
            inside = (line.get("GroupLineDetail") or {}).get("Line") or []
            if not isinstance(inside, list) or any(not isinstance(x, dict) for x in inside):
                raise ValueError("QBO invoice bundle lines are invalid")
            sold.extend(inside)
        for line in sold:
            kind = line.get("DetailType")
            if kind in non_sales_types:
                # Invoice total includes tax/discount/subtotal adjustments;
                # these are not sold inventory units and must not be counted.
                if "Amount" in line:
                    decimal_field(line["Amount"], "QBO invoice line adjustment Amount", signed=True)
                continue
            if kind != "SalesItemLineDetail":
                raise ValueError("QBO invoice line has unknown or missing DetailType")
            # QBO-generated subtotal/discount/description lines can omit Id;
            # sold-item identities still must be present and unique.
            line_id = unique_line_id(line, seen_line_ids, "QBO", key="Id")
            detail = line.get("SalesItemLineDetail")
            if not isinstance(detail, dict):
                raise ValueError("QBO invoice line missing SalesItemLineDetail")
            item_ref = detail.get("ItemRef")
            if not isinstance(item_ref, dict) or not isinstance(item_ref.get("value"), str) or not item_ref["value"].strip():
                raise ValueError("QBO invoice line missing ItemRef.value")
            if item_ref["value"] == "SHIPPING_ITEM_ID":
                # Freight charged on the invoice: in the total, not a product.
                decimal_field(line.get("Amount"), "QBO invoice shipping Amount", signed=True)
                continue
            line_items.append({
                "line_id": line_id,
                "item_id": item_ref["value"],
                "name": item_ref.get("name") or "",
                "description": line.get("Description") or "",
                # A line billed as a flat amount has no quantity: unknown, not zero.
                "quantity": optional_decimal_field(detail.get("Qty"), "QBO invoice line Qty"),
                "unit_price": optional_decimal_field(detail.get("UnitPrice"), "QBO invoice line UnitPrice"),
                "amount": decimal_field(line.get("Amount"), "QBO invoice line Amount", signed=True),
            })
        return Invoice(
            id=raw["Id"],
            qb_id=raw["Id"],
            customer_id=raw.get("CustomerRef", {}).get("value", ""),
            customer_name=raw.get("CustomerRef", {}).get("name", ""),
            date=date.fromisoformat(raw["TxnDate"]),
            due_date=date.fromisoformat(raw["DueDate"]) if raw.get("DueDate") else None,
            total=total,
            balance=balance,
            status=self._invoice_status(raw, total, balance),
            line_items=line_items,
            sales_rep=_invoice_sales_rep(raw),
            currency=_source_currency(raw),
            number=str(raw.get("DocNumber") or "") or None,
            **self._tax_and_rate(raw),
        )

    @staticmethod
    def _tax_and_rate(raw: dict) -> dict:
        detail = raw.get("TxnTaxDetail")
        return {
            "tax": optional_decimal_field(
                detail.get("TotalTax") if isinstance(detail, dict) else None, "QBO TotalTax"),
            "exchange_rate": optional_decimal_field(raw.get("ExchangeRate"), "QBO ExchangeRate"),
        }

    def _normalize_invoice_summary(self, raw: dict) -> Invoice:
        """Validate invoice *headers* for account and revenue summaries.

        QBO's Line collection may contain incomplete item-level projections or
        unsupported line types. Those must still fail full item-level reads,
        but they do not invalidate a separately observed QBO invoice total.
        Never manufacture a missing header, customer, or financial amount.
        """
        for required in ("Id", "TxnDate", "TotalAmt", "Balance"):
            if not isinstance(raw.get(required), (str, int, float, Decimal)) or raw[required] == "":
                raise ValueError(f"QBO invoice summary missing {required}")
        invoice_id = raw["Id"]
        if not isinstance(invoice_id, str) or not invoice_id.strip():
            raise ValueError("QBO invoice summary has invalid Id")
        customer_ref = raw.get("CustomerRef")
        customer_id = customer_ref.get("value") if isinstance(customer_ref, dict) else None
        if not isinstance(customer_id, str) or not customer_id.strip():
            raise ValueError("QBO invoice summary missing CustomerRef.value")
        try:
            issued = date.fromisoformat(raw["TxnDate"])
            due = date.fromisoformat(raw["DueDate"]) if raw.get("DueDate") else None
        except (TypeError, ValueError) as exc:
            raise ValueError("QBO invoice summary has invalid date") from exc
        total = decimal_field(raw["TotalAmt"], "QBO summary TotalAmt")
        balance = decimal_field(raw["Balance"], "QBO summary Balance")
        invoice_balance(total, balance, "QBO summary Balance")
        return Invoice(
            id=invoice_id, qb_id=invoice_id,
            customer_id=customer_id, customer_name=customer_ref.get("name") or "",
            date=issued, due_date=due, total=total, balance=balance,
            status=self._invoice_status(raw, total, balance),
            line_items=[],  # Not loaded by this explicitly header-only method.
            line_items_observed=False,
            currency=_source_currency(raw),
            number=str(raw.get("DocNumber") or "") or None,
            **self._tax_and_rate(raw),
        )

    def _normalize_inventory_item(self, raw: dict) -> InventoryItem:
        if raw.get("QtyOnHand") is None or raw.get("QtyOnHand") == "":
            raise ValueError("QBO inventory missing quantity_on_hand QtyOnHand")
        try:
            quantity_on_hand = Decimal(str(raw["QtyOnHand"]))
        except Exception as exc:
            raise ValueError("QBO inventory has invalid quantity_on_hand QtyOnHand") from exc
        if not quantity_on_hand.is_finite():
            raise ValueError("QBO inventory has invalid quantity_on_hand QtyOnHand")
        return InventoryItem(
            id=raw["Id"],
            qb_id=raw["Id"],
            name=raw.get("Name", ""),
            sku=raw.get("Sku"),
            quantity_on_hand=quantity_on_hand,
            unit_price=Decimal(str(raw.get("UnitPrice") or 0)),
            purchase_cost=Decimal(str(raw.get("PurchaseCost") or 0)),
            reorder_point=Decimal(str(raw["ReorderPoint"])) if raw.get("ReorderPoint") is not None else None,
        )

    def _normalize_purchase_order(self, raw: dict) -> PurchaseOrder:
        return PurchaseOrder(
            id=raw["Id"],
            qb_id=raw["Id"],
            vendor_id=raw.get("VendorRef", {}).get("value", ""),
            vendor_name=raw.get("VendorRef", {}).get("name", ""),
            date=date.fromisoformat(raw["TxnDate"]) if raw.get("TxnDate") else date.today(),
            expected_date=None,
            total=Decimal(str(raw.get("TotalAmt", 0))),
            status="open",
            line_items=raw.get("Line", []),
        )

    # ------------------------------------------------------------------
    # Adapter methods
    # ------------------------------------------------------------------

    async def get_customers(self) -> list[Customer]:
        raw = await self._query_all("Customer", "Active = True")
        return [self._normalize_customer(c) for c in raw]

    async def get_customer_addresses(self) -> list[dict]:
        """Active customers with the address goods go to, for matching orders."""
        out = []
        for raw in await self._query_all("Customer", record_limit=20000):
            if raw.get("Active") is False or not raw.get("DisplayName"):
                continue
            ship, bill = raw.get("ShipAddr") or {}, raw.get("BillAddr") or {}
            address = ship if ship.get("Line1") and (ship.get("City") or ship.get("PostalCode")) else bill
            out.append({
                "id": str(raw["Id"]), "name": " ".join(str(raw["DisplayName"]).split()),
                "email": (raw.get("PrimaryEmailAddr") or {}).get("Address") or "",
                "street": " ".join(str(address[k]) for k in ("Line1", "Line2", "Line3") if address.get(k)),
                "city": address.get("City") or "", "state": address.get("CountrySubDivisionCode") or "",
                "zip": address.get("PostalCode") or "",
                "phone": (raw.get("PrimaryPhone") or {}).get("FreeFormNumber") or "",
            })
        return out

    async def get_invoices(self, date_from: date, date_to: date) -> list[Invoice]:
        where = f"TxnDate >= '{date_from.isoformat()}' AND TxnDate <= '{date_to.isoformat()}'"
        raw = await self._query_all("Invoice", where)
        return [self._normalize_invoice(i) for i in raw if not str(i.get("PrivateNote") or "").startswith(BILL_BACK_MARK)]

    async def get_customer_invoices(self, customer_id: str, date_from: date, date_to: date) -> list[Invoice]:
        """One customer's full invoices, without reading everyone else's."""
        if not customer_id.isdigit():
            return []
        raw = await self._query_all("Invoice", f"CustomerRef = '{customer_id}' AND TxnDate >= '{date_from.isoformat()}' "
                                               f"AND TxnDate <= '{date_to.isoformat()}'")
        return [self._normalize_invoice(i) for i in raw if not str(i.get("PrivateNote") or "").startswith(BILL_BACK_MARK)]

    async def get_invoice_summaries(self, date_from: date, date_to: date) -> list[Invoice]:
        """Read verified invoice headers without implying item-line completeness."""
        where = f"TxnDate >= '{date_from.isoformat()}' AND TxnDate <= '{date_to.isoformat()}'"
        raw = await self._query_all("Invoice", where)
        return [self._normalize_invoice_summary(i) for i in raw if not str(i.get("PrivateNote") or "").startswith(BILL_BACK_MARK)]

    async def get_open_invoice_summaries(self) -> list[Invoice]:
        """Every unpaid invoice, however old."""
        raw = await self._query_all("Invoice", "Balance > '0'")
        return [self._normalize_invoice_summary(i) for i in raw]

    async def get_open_customer_invoices(self, today: date) -> list[Invoice]:
        """Unpaid invoices dated up to ``today``, without supplier bill backs.

        The unpaid part of ``get_invoice_summaries`` over all years, without
        downloading every invoice that was already paid.
        """
        raw = await self._query_all("Invoice", "Balance > '0'")
        return [self._normalize_invoice_summary(i) for i in raw
                if str(i.get("TxnDate") or "")[:10] <= today.isoformat()
                and not str(i.get("PrivateNote") or "").startswith(BILL_BACK_MARK)]

    async def get_invoices_by_id(self, ids: list[str]) -> list[Invoice]:
        """These invoices only; an id QuickBooks does not have is simply not returned."""
        wanted = sorted({i for i in ids if i.isdigit()}, key=int)
        found: list[dict] = []
        for start in range(0, len(wanted), 100):
            listed = ",".join(f"'{i}'" for i in wanted[start:start + 100])
            found.extend(await self._query_all("Invoice", f"Id IN ({listed})"))
        return [self._normalize_invoice_summary(i) for i in found
                if not str(i.get("PrivateNote") or "").startswith(BILL_BACK_MARK)]

    @staticmethod
    def _product_lines(raw: dict) -> list[dict]:
        """Products on a receipt, credit memo or refund.

        The document total is what counts. A line that cannot be read is left
        out here and stays in the total as an "other amount".
        """
        lines = [line for line in raw.get("Line") or [] if isinstance(line, dict)]
        for bundle in [line for line in lines if line.get("DetailType") == "GroupLineDetail"]:
            inside = (bundle.get("GroupLineDetail") or {}).get("Line") or []
            lines.extend(line for line in inside if isinstance(line, dict))
        result = []
        for line in lines:
            detail = line.get("SalesItemLineDetail")
            ref = detail.get("ItemRef") if isinstance(detail, dict) else None
            item_id = str(ref.get("value") or "") if isinstance(ref, dict) else ""
            if not item_id or item_id == "SHIPPING_ITEM_ID":
                continue
            try:
                result.append({
                    "item_id": item_id, "name": ref.get("name") or "",
                    "quantity": optional_decimal_field(detail.get("Qty"), "QBO line Qty"),
                    "amount": decimal_field(line.get("Amount"), "QBO line Amount", signed=True),
                })
            except ValueError:
                continue
        return result

    async def _money_documents(self, entity: str, date_from: date, date_to: date) -> list[dict]:
        """Sales receipts, credit memos or refunds, as positive totals, with product lines."""
        raw = await self._query_all(
            entity, f"TxnDate >= '{date_from.isoformat()}' AND TxnDate <= '{date_to.isoformat()}'")
        result = []
        for item in raw:
            customer_id, customer_name = self._ref(item, "CustomerRef")
            total = decimal_field(item.get("TotalAmt"), f"QBO {entity} TotalAmt")
            result.append({
                "id": str(item["Id"]), "txn_date": item.get("TxnDate"), "customer_id": customer_id,
                "customer_name": customer_name, "total": total, "number": str(item.get("DocNumber") or "") or None,
                "status": self._invoice_status(item, total, Decimal("0")), **self._tax_and_rate(item),
                "sales_rep": _invoice_sales_rep(item), "line_items": self._product_lines(item),
            })
        return result

    async def get_sales_receipts_read_only(self, date_from: date, date_to: date) -> list[dict]:
        return await self._money_documents("SalesReceipt", date_from, date_to)

    async def get_sales_credits_read_only(self, date_from: date, date_to: date) -> list[dict]:
        """Credit memos and refunds: money given back on earlier sales."""
        return [*await self._money_documents("CreditMemo", date_from, date_to),
                *await self._money_documents("RefundReceipt", date_from, date_to)]

    async def get_tax_sales_read_only(self, date_from: date, date_to: date) -> list[dict]:
        """Quantities sold and returned, with where each was delivered.

        For state tax reports. Unlike ``_product_lines`` a line that cannot be
        read raises: a tax report may not leave a sale out silently.
        """
        result = []
        for entity, sign in (("Invoice", 1), ("SalesReceipt", 1), ("CreditMemo", -1), ("RefundReceipt", -1)):
            raw = await self._query_all(
                entity, f"TxnDate >= '{date_from.isoformat()}' AND TxnDate <= '{date_to.isoformat()}'")
            for item in raw:
                total = decimal_field(item.get("TotalAmt"), f"QBO {entity} TotalAmt")
                balance = decimal_field(item.get("Balance") or 0, f"QBO {entity} Balance")
                if self._invoice_status(item, total, balance) == "void":
                    continue
                state, postal = delivered_to(item)
                lines = [ln for ln in item.get("Line") or [] if isinstance(ln, dict)]
                for bundle in [ln for ln in lines if ln.get("DetailType") == "GroupLineDetail"]:
                    lines.extend(ln for ln in (bundle.get("GroupLineDetail") or {}).get("Line") or [] if isinstance(ln, dict))
                sold = []
                for line in lines:
                    detail = line.get("SalesItemLineDetail")
                    if not isinstance(detail, dict):
                        continue
                    ref = detail.get("ItemRef") or {}
                    item_id = str(ref.get("value") or "")
                    if not item_id or item_id == "SHIPPING_ITEM_ID":
                        continue
                    sold.append({"item_id": item_id, "name": ref.get("name") or "",
                                 "quantity": optional_decimal_field(detail.get("Qty"), f"QBO {entity} line Qty")})
                result.append({"kind": entity, "sign": sign, "number": str(item.get("DocNumber") or item["Id"]),
                               "date": item.get("TxnDate"), "state": state, "zip": postal, "lines": sold})
        return result

    async def get_invoice_headers_read_only(self) -> list[Invoice]:
        """Bounded QBO invoice headers for count-only AR visibility."""
        raw = await self._query_all("Invoice", record_limit=5000)
        return [self._normalize_invoice_summary(item) for item in raw]

    async def get_ar_currency_context_read_only(self) -> dict:
        """GET one verified sandbox Preferences currency context; never assume USD."""
        from app.config import get_settings
        from app.connectors.qbo_ar_payment_evidence import (
            QBOARSourceInvalid, normalize_currency_preferences,
        )
        if get_settings().intuit_environment != "sandbox":
            raise RuntimeError("AR currency evidence requires QuickBooks sandbox")
        # Intuit Preferences supports a read-only query; pagination does not
        # apply to this singleton resource.
        response = await self._query("select * from Preferences")
        if not isinstance(response, dict) or "Fault" in response:
            raise QBOARSourceInvalid("QBO preferences response unverified")
        envelope = response.get("QueryResponse")
        records = envelope.get("Preferences") if isinstance(envelope, dict) else None
        if not isinstance(records, list) or len(records) != 1:
            raise QBOARSourceInvalid("QBO preferences source incomplete")
        return normalize_currency_preferences(records[0])

    async def get_ar_invoice_evidence_read_only(
        self, *, currency_context: dict | None = None,
    ) -> list[dict]:
        """Complete bounded QBO sandbox invoice headers for AR payment evidence.

        This intentionally uses the payment-evidence normalizer, not the
        operational Invoice model (which has no verified currency field).
        """
        from app.config import get_settings
        from app.connectors.qbo_ar_payment_evidence import normalize_invoice_for_ar
        if get_settings().intuit_environment != "sandbox":
            raise RuntimeError("AR invoice evidence requires QuickBooks sandbox")
        rows = await self._query_all("Invoice", record_limit=5000)
        return [normalize_invoice_for_ar(row, currency_context=currency_context)
                for row in rows]

    async def get_ar_payment_evidence_read_only(
        self, *, currency_context: dict | None = None,
    ) -> list[dict]:
        """GET and normalize all bounded QBO sandbox Payments, never post."""
        from app.config import get_settings
        from app.connectors.qbo_ar_payment_evidence import normalize_payment_for_ar
        if get_settings().intuit_environment != "sandbox":
            raise RuntimeError("AR payment evidence requires QuickBooks sandbox")
        rows = await self._query_all("Payment", record_limit=5000)
        return [normalize_payment_for_ar(row, currency_context=currency_context)
                for row in rows]

    async def get_ar_credit_memo_evidence_read_only(
        self, *, currency_context: dict | None = None,
    ) -> list[dict]:
        """GET and normalize all bounded QBO sandbox CreditMemos, never post."""
        from app.config import get_settings
        from app.connectors.qbo_ar_payment_evidence import normalize_credit_memo_for_ar
        if get_settings().intuit_environment != "sandbox":
            raise RuntimeError("AR credit memo evidence requires QuickBooks sandbox")
        rows = await self._query_all("CreditMemo", record_limit=5000)
        return [normalize_credit_memo_for_ar(row, currency_context=currency_context)
                for row in rows]

    async def get_ar_source_count_read_only(self, entity: str) -> int:
        """GET-only QBO COUNT check for bounded AR sandbox comparison.

        A page's QueryResponse.totalCount means page count, not the number of
        all records. The separate SELECT COUNT(*) query supplies that bound.
        """
        from app.config import get_settings
        from app.connectors.qbo_ar_payment_evidence import QBOARSourceInvalid

        if get_settings().intuit_environment != "sandbox":
            raise RuntimeError("AR source count requires QuickBooks sandbox")
        if entity not in {"Invoice", "Payment", "CreditMemo"}:
            raise QBOARSourceInvalid("Unsupported AR count entity")
        data = await self._query(f"SELECT COUNT(*) FROM {entity}")
        if not isinstance(data, dict) or "Fault" in data:
            raise QBOARSourceInvalid("QBO AR source count unavailable")
        envelope = data.get("QueryResponse")
        count = envelope.get("totalCount") if isinstance(envelope, dict) else None
        if type(count) is not int or not 0 <= count <= 5000:
            raise QBOARSourceInvalid("QBO AR source count invalid or unbounded")
        return count

    async def get_bill_headers_read_only(self) -> list[dict]:
        """Bounded QBO bill headers; never fetch details or issue writes."""
        raw = await self._query_all("Bill", record_limit=5000)
        results: list[dict] = []
        for item in raw:
            if any(item.get(k) in (None, "") for k in ("Id", "TxnDate", "TotalAmt", "Balance")):
                raise ValueError("QBO bill header missing required financial fields")
            total = decimal_field(item["TotalAmt"], "QBO Bill TotalAmt")
            balance = decimal_field(item["Balance"], "QBO Bill Balance")
            invoice_balance(total, balance, "QBO Bill Balance")
            try:
                date.fromisoformat(item["TxnDate"])
                due = date.fromisoformat(item["DueDate"]) if item.get("DueDate") else None
            except (TypeError, ValueError) as exc:
                raise ValueError("QBO bill header has invalid dates") from exc
            results.append({"id": item["Id"], "balance": balance, "due_date": due})
        return results

    async def get_item_brand_hints(self) -> dict[str, dict]:
        """GET every item's name/SKU and auto brand (parent item or category)."""
        raw = await self._query_all("Item", record_limit=20000)
        result: dict[str, dict] = {}
        for item in raw:
            item_id = item.get("Id")
            if not isinstance(item_id, str) or item.get("Type") == "Category":
                continue
            result[item_id] = {
                "name": " ".join(str(item.get("Name") or "").split())[:120],
                "sku": " ".join(str(item.get("Sku") or "").split())[:60],
                "brand": item_brand_hint(item),
            }
        return result

    async def get_sales_rep_field_status(self) -> str:
        """Whether a 'Sales Rep' custom field is set up on QBO sales forms."""
        response = await self._query("select * from Preferences")
        envelope = response.get("QueryResponse") if isinstance(response, dict) else None
        records = envelope.get("Preferences") if isinstance(envelope, dict) else None
        if not isinstance(records, list) or len(records) != 1:
            return "unknown"
        return sales_rep_field_status_from_preferences(records[0])

    async def get_home_currency_read_only(self) -> str | None:
        """The company's home currency, or None when QuickBooks does not say plainly.

        With multicurrency on, balances may be in other currencies, so the
        user still confirms which one to report.
        """
        response = await self._query("select * from Preferences")
        envelope = response.get("QueryResponse") if isinstance(response, dict) else None
        records = envelope.get("Preferences") if isinstance(envelope, dict) else None
        if not isinstance(records, list) or len(records) != 1 or not isinstance(records[0], dict):
            return None
        prefs = records[0].get("CurrencyPrefs")
        if not isinstance(prefs, dict) or prefs.get("MultiCurrencyEnabled") is not False:
            return None
        home = prefs.get("HomeCurrency")
        value = home.get("value") if isinstance(home, dict) else None
        return value if isinstance(value, str) and len(value) == 3 else None

    async def get_inventory(self) -> list[InventoryItem]:
        raw = await self._query_all("Item", "Type = 'Inventory'")
        return [self._normalize_inventory_item(i) for i in raw]

    async def get_purchase_orders(self) -> list[PurchaseOrder]:
        raw = await self._query_all("PurchaseOrder")
        return [self._normalize_purchase_order(p) for p in raw]

    async def get_bill_read_only(self, bill_id: str) -> dict:
        """Fetch one QBO Bill. Never invokes create/update/delete endpoints."""
        if not isinstance(bill_id, str) or not bill_id.isascii() or not bill_id.isdigit():
            raise ValueError("QBO Bill ID must be numeric")
        result = await self._get_entity("bill", bill_id)
        if not isinstance(result, dict) or not isinstance(result.get("Bill"), dict):
            raise ValueError("QBO Bill response missing Bill")
        bill = result["Bill"]
        if str(bill.get("Id")) != bill_id:
            raise ValueError("QBO Bill identifier mismatch")
        return bill

    # ------------------------------------------------------------------
    # Finance planning reads (GET-only; never create/update/delete)
    # ------------------------------------------------------------------

    @staticmethod
    def _ref(raw: dict, key: str) -> tuple[str, str]:
        ref = raw.get(key)
        if not isinstance(ref, dict):
            return "", ""
        return str(ref.get("value") or ""), str(ref.get("name") or "")

    @staticmethod
    def _currency(raw: dict) -> str | None:
        ref = raw.get("CurrencyRef")
        value = ref.get("value") if isinstance(ref, dict) else None
        return value if isinstance(value, str) and value.strip() else None

    def _normalize_open_bill(self, raw: dict) -> dict:
        for required in ("Id", "TotalAmt", "Balance"):
            if raw.get(required) in (None, ""):
                raise ValueError(f"QBO bill missing {required}")
        total = decimal_field(raw["TotalAmt"], "QBO Bill TotalAmt")
        balance = decimal_field(raw["Balance"], "QBO Bill Balance")
        invoice_balance(total, balance, "QBO Bill Balance")
        vendor_id, vendor_name = self._ref(raw, "VendorRef")
        accounts: list[str] = []
        descriptions: list[str] = []
        for line in raw.get("Line") or []:
            if not isinstance(line, dict):
                continue
            detail = line.get("AccountBasedExpenseLineDetail") or {}
            account = detail.get("AccountRef") if isinstance(detail, dict) else None
            if isinstance(account, dict) and account.get("name"):
                accounts.append(str(account["name"]))
            item_detail = line.get("ItemBasedExpenseLineDetail") or {}
            item = item_detail.get("ItemRef") if isinstance(item_detail, dict) else None
            if isinstance(item, dict) and item.get("name"):
                descriptions.append(str(item["name"]))
            if line.get("Description"):
                descriptions.append(str(line["Description"]))
        lines = []
        for line in raw.get("Line") or []:
            if not isinstance(line, dict) or line.get("Amount") in (None, ""):
                continue
            item, spent = (line.get(k) if isinstance(line.get(k), dict) else {}
                           for k in ("ItemBasedExpenseLineDetail", "AccountBasedExpenseLineDetail"))
            lines.append({"name": self._ref(item, "ItemRef")[1] or self._ref(spent, "AccountRef")[1], "detail": line.get("Description"),
                          "quantity": item.get("Qty"), "amount": line["Amount"]})
        return {
            "source_bill_id": str(raw["Id"]), "doc_number": raw.get("DocNumber"),
            "vendor_id": vendor_id, "vendor_name": vendor_name,
            "txn_date": raw.get("TxnDate"), "due_date": raw.get("DueDate"),
            "total": total, "balance": balance, "currency": self._currency(raw),
            "line_accounts": accounts[:20], "line_descriptions": descriptions[:20], "lines": lines,
        }

    async def get_open_bills_read_only(self) -> list[dict]:
        """Every bill with an open balance, normalized; bounded GET-only read."""
        raw = await self._query_all("Bill", record_limit=20000)
        bills = [self._normalize_open_bill(item) for item in raw]
        return [b for b in bills if b["balance"] > 0]

    async def get_vendor_credits_read_only(self) -> list[dict]:
        """Vendor credits; ``balance`` is the unapplied amount or None if absent."""
        raw = await self._query_all("VendorCredit", record_limit=20000)
        result = []
        for item in raw:
            vendor_id, vendor_name = self._ref(item, "VendorRef")
            result.append({
                "source_credit_id": str(item["Id"]), "vendor_id": vendor_id,
                "vendor_name": vendor_name,
                "total": optional_decimal_field(item.get("TotalAmt"), "QBO VendorCredit TotalAmt"),
                "balance": optional_decimal_field(item.get("Balance"), "QBO VendorCredit Balance"),
                "reference": str(item.get("DocNumber") or ""), "txn_date": item.get("TxnDate"),
                "memo": str(item.get("PrivateNote") or "")[:500],
                "currency": self._currency(item),
            })
        return result

    async def get_suppliers(self) -> list[dict]:
        return [{"id": str(v["Id"]), "name": " ".join(str(v["DisplayName"]).split()), "email": (v.get("PrimaryEmailAddr") or {}).get("Address") or "",
                 "currency": str((v.get("CurrencyRef") or {}).get("value") or "")}
                for v in await self._query_all("Vendor", "Active = True", record_limit=20000) if v.get("DisplayName")]

    async def get_item_suppliers(self) -> dict[str, list[str]]:
        """Who sells us each product: its preferred supplier, else whoever we bought it from in two years."""
        since = (date.today() - timedelta(days=730)).isoformat()
        preferred: dict[str, str] = {}
        for item in await self._query_all("Item", record_limit=20000):
            name = self._ref(item, "PrefVendorRef")[1] if item.get("PrefVendorRef") else None
            if name:
                preferred[str(item["Id"])] = name
        bought: dict[str, list[str]] = {}
        for entity in ("PurchaseOrder", "Bill"):
            for raw in await self._query_all(entity, f"TxnDate >= '{since}'", record_limit=20000):
                vendor = self._ref(raw, "VendorRef")[1]
                for line in self._purchase_lines(raw):
                    names = bought.setdefault(line["item_id"], [])
                    if vendor and vendor not in names:
                        names.append(vendor)
        return {**bought, **{item: [name] for item, name in preferred.items()}}

    # ------------------------------------------------------------------
    # Bill back invoices to suppliers (app/bill_backs/send.py)
    # ------------------------------------------------------------------

    async def get_income_accounts(self) -> list[dict]:
        raw = await self._query_all("Account", "Active = True", record_limit=20000)
        return sorted(({"id": str(a["Id"]), "name": str(a.get("FullyQualifiedName") or a.get("Name"))} for a in raw
                       if a.get("AccountType") == "Income"), key=lambda a: a["name"])

    async def bill_back_item(self, account_id: str, *, request_id: str) -> str:
        """The one service used on every bill back invoice."""
        name = "Supplier bill back"
        for item in await self._read_pages("Item", "", record_limit=20000):
            if str(item.get("Name") or "").casefold() == name.casefold() and item.get("Active") is not False:
                if item.get("Type") != "Service":
                    raise ValueError("Supplier bill back is not a service in QuickBooks")
                if str((item.get("IncomeAccountRef") or {}).get("value")) != account_id:
                    raise ValueError("Supplier bill back uses another account in QuickBooks")
                return str(item["Id"])
        data = await self._post("item", {"Name": name, "Type": "Service", "IncomeAccountRef": {"value": account_id}}, request_id=request_id)
        return str(data["Item"]["Id"])

    async def bill_back_customer(self, supplier: str, email: str, *, request_id: str) -> str:
        """QuickBooks invoices customers only, and a name can be used once, so
        each supplier gets a customer called "<name> (bill backs)"."""
        name = f"{supplier.replace(':', ' ')[:85].strip()} (bill backs)"
        for customer in await self._read_pages("Customer", "", record_limit=20000):
            if " ".join(str(customer.get("DisplayName") or "").split()).casefold() == name.casefold():
                if customer.get("Active") is False:
                    raise ValueError("That customer is inactive in QuickBooks")
                return str(customer["Id"])
        data = await self._post("customer", {"DisplayName": name, "CompanyName": supplier[:100], "PrimaryEmailAddr": {"Address": email}},
                                request_id=request_id)
        return str(data["Customer"]["Id"])

    @staticmethod
    def _bill_back_invoice(raw: dict) -> dict:
        tax = optional_decimal_field((raw.get("TxnTaxDetail") or {}).get("TotalTax"), "QBO Invoice TotalTax") or Decimal("0")
        return {"id": str(raw["Id"]), "number": str(raw.get("DocNumber") or raw["Id"]), "customer_id": str(raw["CustomerRef"]["value"]),
                "total": decimal_field(raw.get("TotalAmt"), "QBO Invoice TotalAmt"), "tax": tax,
                "balance": decimal_field(raw.get("Balance"), "QBO Invoice Balance"), "emailed": raw.get("EmailStatus") == "EmailSent",
                "sent_to": str((raw.get("BillEmail") or {}).get("Address") or "")}

    async def create_bill_back_invoice(self, values: dict, *, request_id: str) -> dict:
        payload = {
            "CustomerRef": {"value": values["customer_id"]}, "TxnDate": values["date"], "DueDate": values["due"], "DocNumber": values["number"],
            "PrivateNote": f"{BILL_BACK_MARK} {values['number']}", "CustomerMemo": {"value": values["memo"][:1000]},
            "BillEmail": {"Address": values["email"]},
            "Line": [{"DetailType": "SalesItemLineDetail", "Amount": float(x["amount"]), "Description": x["description"][:4000],
                      "SalesItemLineDetail": {"ItemRef": {"value": values["item_id"]}, "Qty": 1, "UnitPrice": float(x["amount"]),
                                              "TaxCodeRef": {"value": "NON"}}} for x in values["lines"]]}
        data = await self._post("invoice", payload, request_id=request_id)
        return self._bill_back_invoice(data["Invoice"])

    async def find_bill_back_invoice(self, number: str, since: date) -> Optional[dict]:
        """The invoice an earlier, interrupted try may have left behind. Always a fresh read."""
        for raw in await self._read_pages("Invoice", f"TxnDate >= '{since.isoformat()}'", record_limit=20000):
            if str(raw.get("PrivateNote") or "").startswith(f"{BILL_BACK_MARK} {number}"):
                return self._bill_back_invoice(raw)
        return None

    async def read_bill_back_invoice(self, invoice_id: str) -> dict:
        return self._bill_back_invoice((await self._get_entity("invoice", invoice_id))["Invoice"])

    async def attached_files(self, invoice_id: str) -> list[str]:
        raw = await self._read_pages("Attachable", f"AttachableRef.EntityRef.Type = 'invoice' AND AttachableRef.EntityRef.value = '{int(invoice_id)}'",
                                     record_limit=1000)
        return [str(a.get("FileName") or "") for a in raw]

    async def attach_file(self, invoice_id: str, name: str, mime: str, data: bytes) -> str:
        """Put one document on an invoice, marked to go out with its email."""
        metadata = {"AttachableRef": [{"EntityRef": {"type": "Invoice", "value": invoice_id}, "IncludeOnSend": True}],
                    "FileName": name, "ContentType": mime}

        async def send(client: httpx.AsyncClient) -> httpx.Response:
            headers = {k: v for k, v in self._headers().items() if k.lower() != "content-type"}
            return await client.post(f"{self._base_url}/{self._realm_id}/upload", params={"minorversion": "70"}, headers=headers, files={
                "file_metadata_01": (None, json.dumps(metadata), "application/json; charset=UTF-8"),
                "file_content_01": (name, data, mime)})
        async with httpx.AsyncClient(timeout=120) as client:
            response = await send(client)
            if response.status_code == 401:
                await self._refresh_access_token()
                response = await send(client)
            response.raise_for_status()
        answer = (response.json().get("AttachableResponse") or [{}])[0]
        if "Attachable" not in answer:
            raise ValueError("QuickBooks did not keep the document")
        return str(answer["Attachable"]["Id"])

    async def email_document(self, entity: str, entity_id: str, to: str) -> dict:
        """Have QuickBooks email an invoice or purchase order, with its files."""
        if self._recent is not None:
            self._recent.forget()
        headers = {**self._headers(), "Content-Type": "application/octet-stream"}
        url = f"{self._base_url}/{self._realm_id}/{entity}/{int(entity_id)}/send"
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(url, params={"minorversion": "70", "sendTo": to}, headers=headers)
            if response.status_code == 401:
                await self._refresh_access_token()
                headers["Authorization"] = self._headers()["Authorization"]
                response = await client.post(url, params={"minorversion": "70", "sendTo": to}, headers=headers)
            response.raise_for_status()
            return response.json()

    async def get_vendor_names_read_only(self) -> list[str]:
        """Active supplier names."""
        raw = await self._query_all("Vendor", "Active = True", record_limit=20000)
        return [name for item in raw if (name := str(item.get("DisplayName") or "").strip())]

    async def get_vendor_deposits_read_only(self, date_from: date) -> list[dict]:
        """Money received from suppliers: deposit lines whose payer is a vendor."""
        raw = await self._query_all("Deposit", f"TxnDate >= '{date_from.isoformat()}'", record_limit=20000)
        result = []
        for item in raw:
            for index, line in enumerate(item.get("Line") or []):
                detail = line.get("DepositLineDetail") if isinstance(line, dict) else None
                entity = detail.get("Entity") if isinstance(detail, dict) else None
                if not isinstance(entity, dict) or str(entity.get("type") or "").upper() != "VENDOR":
                    continue
                result.append({
                    "source_id": f"{item['Id']}-{line.get('Id') or index}", "vendor_name": str(entity.get("name") or ""),
                    "total": decimal_field(line.get("Amount"), "QBO Deposit line Amount", signed=True),
                    "reference": str(detail.get("CheckNum") or item.get("DocNumber") or ""), "txn_date": item.get("TxnDate"),
                    "memo": str(line.get("Description") or item.get("PrivateNote") or "")[:500],
                    "currency": self._currency(item),
                })
        return result

    async def get_bank_balances_read_only(self) -> list[dict]:
        """Active bank accounts and their current QuickBooks balance (read-only)."""
        raw = await self._query_all("Account", "AccountType = 'Bank'", record_limit=500)
        result = []
        for item in raw:
            if item.get("Active") is False:
                continue
            result.append({
                "id": str(item["Id"]), "name": item.get("Name") or "",
                "balance": decimal_field(item.get("CurrentBalance"), "QBO Account CurrentBalance",
                                         signed=True),
                "currency": self._currency(item),
            })
        return result

    @staticmethod
    def paid_invoice_ids(raw: dict) -> list[str]:
        return [str(linked["TxnId"])
                for line in raw.get("Line") or [] if isinstance(line, dict)
                for linked in line.get("LinkedTxn") or []
                if isinstance(linked, dict) and linked.get("TxnType") == "Invoice" and linked.get("TxnId")]

    async def get_customer_payments_read_only(self, date_from: date, date_to: date) -> list[dict]:
        """Customer payments with the invoices each one was applied to."""
        raw = await self._query_all(
            "Payment",
            f"TxnDate >= '{date_from.isoformat()}' AND TxnDate <= '{date_to.isoformat()}'",
            record_limit=20000,
        )
        result = []
        for item in raw:
            customer_id, _ = self._ref(item, "CustomerRef")
            result.append({
                "source_payment_id": str(item["Id"]), "customer_id": customer_id,
                "paid_date": item.get("TxnDate"), "invoice_ids": self.paid_invoice_ids(item),
            })
        return result

    async def get_credit_memos_read_only(self, date_from: date, date_to: date) -> list[dict]:
        """Credit memos (credits and returns) with their product lines."""
        raw = await self._query_all(
            "CreditMemo",
            f"TxnDate >= '{date_from.isoformat()}' AND TxnDate <= '{date_to.isoformat()}'",
            record_limit=20000,
        )
        result = []
        for item in raw:
            customer_id, customer_name = self._ref(item, "CustomerRef")
            lines = []
            raw_lines = [line for line in item.get("Line") or [] if isinstance(line, dict)]
            for bundle in [line for line in raw_lines if line.get("DetailType") == "GroupLineDetail"]:
                raw_lines.extend((bundle.get("GroupLineDetail") or {}).get("Line") or [])
            for line in raw_lines:
                if line.get("DetailType") != "SalesItemLineDetail":
                    continue
                detail = line.get("SalesItemLineDetail") or {}
                item_ref = detail.get("ItemRef") or {}
                if item_ref.get("value") == "SHIPPING_ITEM_ID":
                    continue
                lines.append({
                    "item_id": str(item_ref.get("value") or ""),
                    "quantity": optional_decimal_field(detail.get("Qty"), "QBO CreditMemo Qty") or Decimal("0"),
                    "amount": decimal_field(line.get("Amount"), "QBO CreditMemo line Amount", signed=True),
                })
            result.append({
                "source_credit_memo_id": str(item["Id"]), "customer_id": customer_id,
                "customer_name": customer_name, "txn_date": item.get("TxnDate"),
                "sales_rep": _invoice_sales_rep(item),
                "total": decimal_field(item.get("TotalAmt"), "QBO CreditMemo TotalAmt"),
                "currency": self._currency(item), "line_items": lines,
            })
        return result

    async def get_stock_items_read_only(self) -> list[dict]:
        """Active stock items with quantity, reorder point, current cost and preferred supplier."""
        raw = await self._query_all("Item", "Type = 'Inventory'", record_limit=20000)
        result = []
        for item in raw:
            supplier_id, supplier = self._ref(item, "PrefVendorRef")
            result.append({
                "id": str(item.get("Id") or ""),
                "name": " ".join(str(item.get("Name") or item.get("Id") or "").split())[:120],
                "sku": " ".join(str(item.get("Sku") or "").split())[:60] or None,
                "brand": item_brand_hint(item), "supplier_id": supplier_id, "supplier": supplier,
                "on_hand": optional_decimal_field(item.get("QtyOnHand"), "QBO Item QtyOnHand"),
                "reorder_point": optional_decimal_field(item.get("ReorderPoint"), "QBO Item ReorderPoint"),
                # Zero usually means "never entered" in QBO; treat it as unknown.
                "unit_cost": optional_decimal_field(item.get("PurchaseCost"), "QBO Item PurchaseCost") or None,
            })
        return result

    async def get_item_costs_read_only(self) -> dict[str, dict]:
        """Item name/SKU/brand hint and current PurchaseCost (None when unset)."""
        raw = await self._query_all("Item", record_limit=20000)
        result: dict[str, dict] = {}
        for item in raw:
            item_id = item.get("Id")
            if not isinstance(item_id, str) or item.get("Type") == "Category":
                continue
            cost = optional_decimal_field(item.get("PurchaseCost"), "QBO Item PurchaseCost")
            result[item_id] = {
                "name": " ".join(str(item.get("Name") or "").split())[:120],
                "sku": " ".join(str(item.get("Sku") or "").split())[:60],
                "brand": item_brand_hint(item),
                # Zero usually means "never entered" in QBO; treat it as unknown.
                "unit_cost": cost if cost else None,
                "unit_price": optional_decimal_field(item.get("UnitPrice"), "QBO Item UnitPrice") or None,
            }
        return result

    async def get_open_purchase_orders_read_only(self) -> list[dict]:
        """Open POs with expected (due) date and whether a bill is already linked."""
        raw = await self._query_all("PurchaseOrder", record_limit=20000)
        result = []
        for item in raw:
            if item.get("POStatus") not in (None, "Open"):
                continue
            vendor_id, vendor_name = self._ref(item, "VendorRef")
            billed = any(
                isinstance(linked, dict) and linked.get("TxnType") == "Bill"
                for linked in item.get("LinkedTxn") or []
            )
            result.append({
                "source_po_id": str(item["Id"]), "vendor_id": vendor_id, "vendor_name": vendor_name,
                "total": decimal_field(item.get("TotalAmt"), "QBO PurchaseOrder TotalAmt"),
                "expected_date": item.get("DueDate") or self._expected_date_field(item), "billed": billed,
                "memo": " ".join(filter(None, (
                    str(item.get(k) or "").strip() for k in ("PrivateNote", "Memo")))) or None,
                "currency": self._currency(item),
                "number": str(item.get("DocNumber") or "") or None, "order_date": item.get("TxnDate"),
                "lines": self._purchase_lines(item),
            })
        return result

    @staticmethod
    def _expected_date_field(raw: dict) -> str | None:
        """QuickBooks Online has no expected date on purchase orders; companies add a custom field for it."""
        for field in raw.get("CustomField") or []:
            name = str(field.get("Name") or "").casefold() if isinstance(field, dict) else ""
            if not any(word in name.split() for word in ("expected", "delivery", "eta", "arrival", "due")):
                continue
            text = str(field.get("StringValue") or "").strip()
            for pattern in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
                try:
                    return datetime.strptime(text, pattern).date().isoformat()
                except ValueError:
                    continue
        return None

    @staticmethod
    def _purchase_lines(raw: dict) -> list[dict]:
        """Products on a purchase order or bill; account-only lines are left out."""
        result = []
        for line in raw.get("Line") or []:
            detail = line.get("ItemBasedExpenseLineDetail") if isinstance(line, dict) else None
            ref = detail.get("ItemRef") if isinstance(detail, dict) else None
            if not isinstance(ref, dict) or not ref.get("value"):
                continue
            result.append({
                "item_id": str(ref["value"]), "name": ref.get("name") or "",
                "quantity": optional_decimal_field(detail.get("Qty"), "QBO purchase line Qty"),
                "unit_price": optional_decimal_field(detail.get("UnitPrice"), "QBO purchase line UnitPrice"),
            })
        return result

    async def get_bill_lines_read_only(self, date_from: date) -> list[dict]:
        """Supplier bills dated from ``date_from`` on, with their product lines."""
        raw = await self._query_all("Bill", f"TxnDate >= '{date_from.isoformat()}'", record_limit=20000)
        return [{
            "number": str(item.get("DocNumber") or "") or None, "vendor_id": self._ref(item, "VendorRef")[0],
            "date": item.get("TxnDate"), "lines": self._purchase_lines(item),
        } for item in raw]

    async def test_connection(self) -> bool:
        try:
            await self._query("SELECT COUNT(*) FROM Customer")
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Product sync (pricing desk)
    # ------------------------------------------------------------------

    @staticmethod
    def _product(raw: dict) -> dict:
        return {
            "id": str(raw["Id"]), "name": " ".join(str(raw.get("Name") or "").split()),
            "sku": " ".join(str(raw.get("Sku") or "").split()),
            "price": optional_decimal_field(raw.get("UnitPrice"), "QBO Item UnitPrice"),
            "cost": optional_decimal_field(raw.get("PurchaseCost"), "QBO Item PurchaseCost"),
            "brand": item_brand_hint(raw), "active": raw.get("Active") is not False,
        }

    async def get_product_items(self) -> list[dict]:
        raw = await self._query_all("Item", record_limit=20000)
        return [self._product(i) for i in raw if i.get("Type") in ("Inventory", "NonInventory")]

    async def get_order_catalog(self) -> list[dict]:
        """Products for matching orders."""
        return await self.get_product_items()

    async def create_product_item(self, values: dict, *, idempotency_key: str) -> dict:
        """Create a product set up like the company's existing ones.

        The accounts are copied from a current product, never guessed. The
        request id makes QuickBooks return the first result on a retry.
        """
        from app.pricing_desk.quickbooks_sync import ProductSyncError

        existing = [i for i in await self._query_all("Item", record_limit=20000)
                    if i.get("Type") == "Inventory" and i.get("Active") is not False
                    and all(isinstance(i.get(k), dict) and i[k].get("value") for k in
                            ("IncomeAccountRef", "ExpenseAccountRef", "AssetAccountRef"))]
        if not existing:
            raise ProductSyncError("Create your first product in QuickBooks, so Lion BI can copy its accounts")
        accounts = [tuple(i[k]["value"] for k in ("IncomeAccountRef", "ExpenseAccountRef", "AssetAccountRef")) for i in existing]
        usual = max(set(accounts), key=accounts.count)
        payload = {
            "Name": values["name"], "Type": "Inventory", "TrackQtyOnHand": True, "QtyOnHand": 0,
            "InvStartDate": date.today().isoformat(),
            "IncomeAccountRef": {"value": usual[0]}, "ExpenseAccountRef": {"value": usual[1]}, "AssetAccountRef": {"value": usual[2]},
        }
        if values.get("sku"):
            payload["Sku"] = values["sku"]
        if values.get("price") is not None:
            payload["UnitPrice"] = float(values["price"])
        data = await self._post("item", payload, request_id=idempotency_key)
        return self._product(data["Item"])

    async def update_product_item(self, item_id: str, values: dict) -> dict:
        """Change only name, code or price; every other field is sent back as read."""
        if not item_id.isdigit():
            raise ValueError("QBO Item ID must be numeric")
        current = (await self._get_entity("item", item_id))["Item"]
        for key, name in (("name", "Name"), ("sku", "Sku")):
            if values.get(key) is not None:
                current[name] = values[key]
        if values.get("price") is not None:
            current["UnitPrice"] = float(values["price"])
        data = await self._post("item", current)
        return self._product(data["Item"])

    # ------------------------------------------------------------------
    # Write-back methods
    # ------------------------------------------------------------------

    @staticmethod
    def _estimate(raw: dict) -> dict:
        """What QuickBooks holds: number, customer, lines and total before tax."""
        tax = optional_decimal_field((raw.get("TxnTaxDetail") or {}).get("TotalTax"), "QBO Estimate TotalTax") or Decimal("0")
        lines = []
        for line in raw.get("Line") or []:
            detail = line.get("SalesItemLineDetail") or {}
            if line.get("DetailType") == "SalesItemLineDetail" and detail.get("ItemRef"):
                lines.append((str(detail["ItemRef"]["value"]), decimal_field(detail.get("Qty"), "QBO Estimate Qty"),
                              decimal_field(line.get("Amount"), "QBO Estimate Amount")))
        return {"id": str(raw["Id"]), "number": str(raw.get("DocNumber") or ""), "customer_id": str(raw["CustomerRef"]["value"]),
                "lines": lines, "total": decimal_field(raw.get("TotalAmt"), "QBO Estimate TotalAmt") - tax}

    async def create_estimate(self, values: dict, *, request_id: str) -> dict:
        """An estimate only: no bill to the customer and no stock change.

        ``request_id`` makes QuickBooks return the first result on a repeat.
        """
        if not str(values["customer_id"]).isdigit() or any(not str(x["item_id"]).isdigit() for x in values["lines"]):
            raise ValueError("QBO ids must be numeric")
        payload: dict = {
            "CustomerRef": {"value": values["customer_id"]}, "TxnDate": values["date"], "TxnStatus": "Pending",
            "PrivateNote": values["private_note"][:4000],
            "Line": [{"DetailType": "SalesItemLineDetail", "Amount": float(x["amount"]),
                      "SalesItemLineDetail": {"ItemRef": {"value": x["item_id"]}, "Qty": float(x["qty"]), "UnitPrice": float(x["price"])}}
                     for x in values["lines"]]}
        if values.get("customer_note"):
            payload["CustomerMemo"] = {"value": values["customer_note"][:1000]}
        data = await self._post("estimate", payload, request_id=request_id)
        return self._estimate(data["Estimate"])

    async def find_estimate(self, marker: str, since: date) -> Optional[dict]:
        """The estimate an earlier, interrupted try may have left behind."""
        # Always a fresh read: a repeated estimate must not be missed.
        for raw in await self._read_pages("Estimate", f"TxnDate >= '{since.isoformat()}'", record_limit=20000):
            if marker in str(raw.get("PrivateNote") or ""):
                return self._estimate(raw)
        return None

    # ------------------------------------------------------------------
    # Orders to suppliers (app/supplier_orders/send.py)
    # ------------------------------------------------------------------

    def _supplier_order(self, raw: dict) -> dict:
        lines = [(str(d["ItemRef"]["value"]), decimal_field(d.get("Qty"), "QBO PurchaseOrder Qty"), decimal_field(x.get("Amount"), "QBO PurchaseOrder Amount"))
                 for x in raw.get("Line") or [] if (d := x.get("ItemBasedExpenseLineDetail")) and d.get("ItemRef")]
        return {"id": str(raw["Id"]), "number": str(raw.get("DocNumber") or raw["Id"]), "vendor_id": str(raw["VendorRef"]["value"]), "lines": lines,
                "total": decimal_field(raw.get("TotalAmt"), "QBO PurchaseOrder TotalAmt"), "emailed": raw.get("EmailStatus") == "EmailSent",
                "sent_to": str((raw.get("POEmail") or {}).get("Address") or "")}

    async def create_supplier_order(self, values: dict, *, request_id: str) -> dict:
        """A purchase order. It changes nothing in the books until a bill comes in."""
        payload: dict = {
            "VendorRef": {"value": values["vendor_id"]}, "TxnDate": values["date"], "DocNumber": values["number"], "POStatus": "Open",
            "Memo": values["memo"][:4000], "PrivateNote": f"Lion BI supplier order {values['number']}", "POEmail": {"Address": values["email"]},
            "Line": [{"DetailType": "ItemBasedExpenseLineDetail", "Amount": float(x["amount"]), "Description": x["name"][:4000],
                      "ItemBasedExpenseLineDetail": {"ItemRef": {"value": x["item_id"]}, "Qty": float(x["qty"]), "UnitPrice": float(x["cost"])}}
                     for x in values["lines"]]}
        if values["currency"] != "USD":
            payload["CurrencyRef"] = {"value": values["currency"]}
        # QuickBooks wants the payables account in the supplier's own currency.
        accounts = [a for a in await self._query_all("Account", "Active = True", record_limit=20000) if a.get("AccountType") == "Accounts Payable"
                    and str((a.get("CurrencyRef") or {}).get("value") or "USD") == values["currency"]]
        if len(accounts) == 1:
            payload["APAccountRef"] = {"value": str(accounts[0]["Id"])}
        return self._supplier_order((await self._post("purchaseorder", payload, request_id=request_id))["PurchaseOrder"])

    async def find_supplier_order(self, number: str, since: date) -> Optional[dict]:
        """The purchase order an earlier, interrupted try may have left behind. Always a fresh read."""
        for raw in await self._read_pages("PurchaseOrder", f"TxnDate >= '{since.isoformat()}'", record_limit=20000):
            if raw.get("DocNumber") == number or str(raw.get("PrivateNote") or "").startswith(f"Lion BI supplier order {number}"):
                return self._supplier_order(raw)
        return None

    async def read_supplier_order(self, order_id: str) -> dict:
        return self._supplier_order((await self._get_entity("purchaseorder", order_id))["PurchaseOrder"])

    async def create_purchase_order(
        self,
        vendor_id: str,
        line_items: list[dict],
        ship_date: Optional[date] = None,
        memo: Optional[str] = None,
    ) -> PurchaseOrder:
        """Create a PurchaseOrder in QBO."""
        qbo_lines = []
        for i, item in enumerate(line_items):
            line: dict = {
                "Id": str(i + 1),
                "DetailType": "ItemBasedExpenseLineDetail",
                "Amount": float(item.get("unit_cost", 0)) * float(item.get("quantity", 1)),
                "ItemBasedExpenseLineDetail": {
                    "ItemRef": {"value": item["item_id"]},
                    "Qty": float(item.get("quantity", 1)),
                    "UnitPrice": float(item.get("unit_cost", 0)),
                },
            }
            if item.get("description"):
                line["Description"] = item["description"]
            qbo_lines.append(line)

        payload: dict = {
            "VendorRef": {"value": vendor_id},
            "Line": qbo_lines,
            "TxnDate": date.today().isoformat(),
        }
        if ship_date:
            payload["ShipDate"] = ship_date.isoformat()
        if memo:
            payload["Memo"] = memo

        data = await self._post("purchaseorder", payload)
        raw = data.get("PurchaseOrder", data)
        return self._normalize_purchase_order(raw)

    async def update_invoice_status(
        self,
        invoice_id: str,
        status: str,
    ) -> Invoice:
        """
        Update invoice status in QBO.
        - "void": voids the invoice using QBO's void operation.
        Any other status raises ValueError (use create_payment() to mark as paid).
        """
        if status != "void":
            raise ValueError(
                f"QBO only supports status='void' via update_invoice_status. "
                f"To mark as paid use create_payment(). Got: {status!r}"
            )

        # QBO requires the current SyncToken to void
        data = await self._get_entity("invoice", invoice_id)
        inv = data.get("Invoice", data)
        sync_token = inv.get("SyncToken", "0")

        payload = {
            "Id": invoice_id,
            "SyncToken": sync_token,
            "sparse": True,
        }
        url = f"{self._base_url}/{self._realm_id}/invoice"
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                url,
                json=payload,
                params={"minorversion": "70", "operation": "void"},
                headers=self._headers(),
            )
            if response.status_code == 401:
                await self._refresh_access_token()
                response = await client.post(
                    url,
                    json=payload,
                    params={"minorversion": "70", "operation": "void"},
                    headers=self._headers(),
                )
            response.raise_for_status()
            raw = response.json().get("Invoice", response.json())
        return self._normalize_invoice(raw)

    async def create_payment(
        self,
        customer_id: str,
        amount: Decimal,
        invoice_id: Optional[str] = None,
        payment_method: str = "check",
        memo: Optional[str] = None,
    ) -> Payment:
        """Record a customer payment in QBO, optionally linked to an invoice."""
        payload: dict = {
            "CustomerRef": {"value": customer_id},
            "TotalAmt": float(amount),
            "TxnDate": date.today().isoformat(),
        }

        if invoice_id:
            payload["Line"] = [
                {
                    "Amount": float(amount),
                    "LinkedTxn": [{"TxnId": invoice_id, "TxnType": "Invoice"}],
                }
            ]

        # Map payment method string to QBO PaymentMethodRef (best-effort lookup)
        _PM_MAP = {
            "check": "1",
            "cash": "2",
            "credit_card": "3",
            "ach": "4",
            "wire": "4",
        }
        pm_ref = _PM_MAP.get(payment_method.lower())
        if pm_ref:
            payload["PaymentMethodRef"] = {"value": pm_ref}

        if memo:
            payload["PrivateNote"] = memo

        data = await self._post("payment", payload)
        raw = data.get("Payment", data)
        return Payment(
            id=raw["Id"],
            qb_id=raw["Id"],
            customer_id=raw.get("CustomerRef", {}).get("value", customer_id),
            customer_name=raw.get("CustomerRef", {}).get("name", ""),
            date=date.fromisoformat(raw["TxnDate"]) if raw.get("TxnDate") else date.today(),
            amount=Decimal(str(raw.get("TotalAmt", amount))),
            invoice_id=invoice_id,
            payment_method=payment_method,
            memo=raw.get("PrivateNote"),
        )
