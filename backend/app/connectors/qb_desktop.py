"""
QuickBooks Desktop connector via Conductor API.
Conductor abstracts the QBXML/SOAP Web Connector protocol into clean JSON REST.
See: https://docs.conductor.is
"""
from datetime import date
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
from app.connectors.invoice_integrity import (
    decimal_field,
    invoice_balance,
    optional_decimal_field,
    require_invoice_lines,
    unique_line_id,
)


class QBDesktopAdapter(QuickBooksAdapter):
    BASE_URL = "https://api.conductor.is/v1"

    def __init__(self, api_key: str, end_user_id: str):
        self._api_key = api_key
        self._end_user_id = end_user_id
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Conductor-End-User-Id": end_user_id,
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _get(self, path: str, params: Optional[dict] = None) -> dict:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.get(
                f"{self.BASE_URL}{path}",
                headers=self._headers,
                params=params or {},
            )
            response.raise_for_status()
            return response.json()

    async def _post(self, path: str, payload: dict) -> dict:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                f"{self.BASE_URL}{path}",
                headers={**self._headers, "Content-Type": "application/json"},
                json=payload,
            )
            response.raise_for_status()
            return response.json()

    async def _paginate(self, path: str, params: Optional[dict] = None) -> list[dict]:
        """Fetch all pages from a Conductor endpoint."""
        results: list[dict] = []
        cursor: Optional[str] = None
        seen_cursors: set[str] = set()
        seen_ids: set[str] = set()
        base_params = params or {}

        while True:
            page_params = {**base_params}
            if cursor:
                page_params["cursor"] = cursor

            data = await self._get(path, page_params)
            if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                raise ValueError("Conductor response missing valid data list")
            if not isinstance(data.get("hasMore"), bool):
                raise ValueError("Conductor response missing valid hasMore flag")
            for item in data["data"]:
                item_id = item.get("id") if isinstance(item, dict) else None
                if not item_id:
                    raise ValueError("Conductor source record missing id")
                if item_id in seen_ids:
                    raise ValueError("Conductor pagination returned duplicate id")
                seen_ids.add(item_id)
            results.extend(data["data"])

            if not data["hasMore"]:
                break
            if not data["data"]:
                raise ValueError("Conductor pagination hasMore with empty page")
            next_cursor = data.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor.strip():
                raise ValueError("Conductor pagination missing next cursor")
            if next_cursor in seen_cursors:
                raise ValueError("Conductor pagination repeated continuation cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        return results

    # ------------------------------------------------------------------
    # Adapter methods
    # ------------------------------------------------------------------

    def _normalize_customer(self, raw: dict) -> Customer:
        return Customer(
            id=raw["id"],
            qb_id=raw["id"],
            name=raw.get("name", ""),
            email=raw.get("email"),
            phone=raw.get("phone"),
            state=(raw.get("billingAddress") or {}).get("state"),
            # A blank balance is unknown, not $0.
            balance=optional_decimal_field(raw.get("balance"), "Conductor customer balance"),
            # totalBalance is the open balance including sub-customers
            # (jobs), not sales. Conductor customers carry no sales total.
            total_sales=None,
        )

    @staticmethod
    def _sold_lines(raw: dict) -> list[dict]:
        """Every line on the invoice that can carry a sale, bundles included."""
        lines, groups = raw.get("lines"), raw.get("lineGroups") or []
        if not isinstance(lines, list) or not isinstance(groups, list):
            raise ValueError("Conductor invoice line items are missing or invalid")
        for group in groups:
            inside = group.get("lines") if isinstance(group, dict) else None
            if not isinstance(inside, list):
                raise ValueError("Conductor invoice line items are missing or invalid")
            lines = [*lines, *inside]
        return lines

    @staticmethod
    def _drop_subtotals(lines: list[dict], subtotal: Decimal) -> list[dict]:
        """Leave out QuickBooks "Subtotal" lines, which repeat the lines above them.

        They have an item and an amount but no quantity or rate. They are only
        dropped when keeping them would make the lines exceed the invoice.
        """
        if sum((line["amount"] for line in lines), Decimal("0")) == subtotal:
            return lines
        kept, running, since = [], Decimal("0"), 0
        for line in lines:
            if since and line["quantity"] is None and not line["has_rate"] and line["amount"] == running:
                running, since = Decimal("0"), 0
                continue
            kept.append(line)
            running, since = running + line["amount"], since + 1
        return kept

    def _normalize_invoice(self, raw: dict) -> Invoice:
        for field in ("id", "transactionDate", "subtotal", "balanceRemaining"):
            if raw.get(field) is None or raw.get(field) == "":
                raise ValueError(f"Conductor invoice missing {field}")
        subtotal = decimal_field(raw["subtotal"], "Conductor subtotal")
        # No sales tax on the invoice is reported as a blank.
        total = subtotal + (optional_decimal_field(raw.get("salesTaxTotal"), "Conductor salesTaxTotal") or Decimal("0"))
        balance = decimal_field(raw["balanceRemaining"], "Conductor balanceRemaining")
        invoice_balance(total, balance, "Conductor balanceRemaining")

        raw_lines = require_invoice_lines(self._sold_lines(raw), total, "Conductor")
        line_items: list[dict] = []
        seen_line_ids: set[str] = set()
        for line in raw_lines:
            line_id = unique_line_id(line, seen_line_ids, "Conductor", key="id")
            item_id, name = self._ref(line, "item")
            amount = optional_decimal_field(line.get("amount"), "Conductor invoice line amount")
            if not item_id and not amount:
                continue  # a note or a blank row, not a sale
            if not item_id:
                raise ValueError("Conductor invoice line missing item identity")
            if amount is None:
                continue  # an item listed without a price sold nothing
            line_items.append({
                "line_id": line_id,
                "item_id": item_id,
                "name": name,
                "description": line.get("description") or "",
                # A line billed as a flat amount has no quantity: unknown, not zero.
                "quantity": optional_decimal_field(line.get("quantity"), "Conductor invoice line quantity"),
                "unit_price": optional_decimal_field(line.get("rate"), "Conductor invoice line rate"),
                "amount": amount,
                "has_rate": line.get("rate") not in (None, "") or line.get("ratePercent") not in (None, ""),
            })
        if total != 0 and not line_items:
            raise ValueError("Conductor positive invoice has no observed line items")
        line_items = self._drop_subtotals(line_items, subtotal)
        for line in line_items:
            del line["has_rate"]
        customer_id, customer_name = self._ref(raw, "customer")
        voided = total == 0 and str(raw.get("memo") or "").lstrip().casefold().startswith("void")
        return Invoice(
            id=raw["id"],
            qb_id=raw["id"],
            customer_id=customer_id,
            customer_name=customer_name,
            date=date.fromisoformat(raw["transactionDate"]),
            due_date=date.fromisoformat(raw["dueDate"]) if raw.get("dueDate") else None,
            total=total,
            balance=balance,
            status="void" if voided else "open" if balance > 0 else "paid",
            line_items=line_items,
            currency=self._currency(raw),
            number=str(raw.get("refNumber") or "") or None,
            tax=total - subtotal,
            exchange_rate=optional_decimal_field(raw.get("exchangeRate"), "Conductor exchangeRate"),
        )

    def _normalize_inventory_item(self, raw: dict) -> InventoryItem:
        if raw.get("quantityOnHand") is None or raw.get("quantityOnHand") == "":
            raise ValueError("Conductor inventory missing quantityOnHand")
        try:
            quantity_on_hand = Decimal(str(raw["quantityOnHand"]))
        except Exception as exc:
            raise ValueError("Conductor inventory has invalid quantityOnHand") from exc
        if not quantity_on_hand.is_finite():
            raise ValueError("Conductor inventory has invalid quantityOnHand")
        return InventoryItem(
            id=raw["id"],
            qb_id=raw["id"],
            name=raw.get("name", ""),
            sku=raw.get("sku") or raw.get("salesDescription"),
            quantity_on_hand=quantity_on_hand,
            unit_price=Decimal(str(raw.get("salesPrice") or 0)),
            purchase_cost=Decimal(str(raw.get("purchaseCost") or 0)),
            reorder_point=Decimal(str(raw["reorderPoint"])) if raw.get("reorderPoint") is not None else None,
        )

    def _normalize_purchase_order(self, raw: dict) -> PurchaseOrder:
        vendor_id, vendor_name = self._ref(raw, "vendor")
        return PurchaseOrder(
            id=raw["id"],
            qb_id=raw["id"],
            vendor_id=vendor_id,
            vendor_name=vendor_name,
            date=date.fromisoformat(raw["transactionDate"]) if raw.get("transactionDate") else date.today(),
            expected_date=date.fromisoformat(raw["expectedDate"]) if raw.get("expectedDate") else None,
            total=Decimal(str(raw.get("totalAmount") or 0)),
            status="closed" if raw.get("isFullyReceived") or raw.get("isManuallyClosed") else "open",
            line_items=raw.get("lines") or [],
        )

    async def get_customers(self) -> list[Customer]:
        raw = await self._paginate("/quickbooks-desktop/customers")
        return [self._normalize_customer(c) for c in raw]

    async def get_invoices(self, date_from: date, date_to: date) -> list[Invoice]:
        raw = await self._paginate(
            "/quickbooks-desktop/invoices",
            {
                "transactionDateFrom": date_from.isoformat(),
                "transactionDateTo": date_to.isoformat(),
            },
        )
        # Pending invoices are not posted in QuickBooks yet, so they are not sales.
        return [self._normalize_invoice(i) for i in raw if i.get("isPending") is not True]

    async def get_customer_invoices(self, customer_id: str, date_from: date, date_to: date) -> list[Invoice]:
        """One customer's full invoices, without reading everyone else's."""
        raw = await self._paginate("/quickbooks-desktop/invoices", {
            "customerIds": customer_id, "transactionDateFrom": date_from.isoformat(), "transactionDateTo": date_to.isoformat()})
        return [self._normalize_invoice(i) for i in raw if i.get("isPending") is not True]

    async def get_open_invoice_summaries(self) -> list[Invoice]:
        """Every unpaid invoice, however old."""
        raw = await self._paginate("/quickbooks-desktop/invoices", {"paymentStatus": "not_paid"})
        return [self._normalize_invoice(i) for i in raw if i.get("isPending") is not True]

    def _product_lines(self, raw: dict, subtotal: Decimal) -> list[dict]:
        """Products on a receipt or credit memo.

        The document total is what counts. A line that cannot be read is left
        out here and stays in the total as an "other amount".
        """
        lines = [*(raw.get("lines") or []),
                 *(line for group in raw.get("lineGroups") or [] for line in group.get("lines") or [])]
        result = []
        for line in lines:
            item_id, name = self._ref(line, "item")
            if not item_id or line.get("amount") in (None, ""):
                continue
            try:
                result.append({
                    "item_id": item_id, "name": name,
                    "quantity": optional_decimal_field(line.get("quantity"), "Conductor line quantity"),
                    "amount": decimal_field(line["amount"], "Conductor line amount", signed=True),
                    "has_rate": line.get("rate") not in (None, "") or line.get("ratePercent") not in (None, ""),
                })
            except ValueError:
                continue
        return [{k: v for k, v in line.items() if k != "has_rate"}
                for line in self._drop_subtotals(result, subtotal)]

    async def _money_documents(self, path: str, date_from: date, date_to: date) -> list[dict]:
        raw = await self._paginate(f"/quickbooks-desktop/{path}", {
            "transactionDateFrom": date_from.isoformat(), "transactionDateTo": date_to.isoformat(),
        })
        result = []
        for item in raw:
            if item.get("isPending") is True:
                continue
            customer_id, customer_name = self._ref(item, "customer")
            total = decimal_field(item.get("totalAmount"), f"Conductor {path} totalAmount")
            tax = optional_decimal_field(item.get("salesTaxTotal"), f"Conductor {path} salesTaxTotal")
            result.append({
                "id": str(item["id"]), "txn_date": item.get("transactionDate"), "customer_id": customer_id,
                "customer_name": customer_name, "number": str(item.get("refNumber") or "") or None,
                "total": total, "tax": tax,
                "line_items": self._product_lines(item, total - (tax or Decimal("0"))),
                "exchange_rate": optional_decimal_field(item.get("exchangeRate"), "Conductor exchangeRate"),
            })
        return result

    async def get_sales_receipts_read_only(self, date_from: date, date_to: date) -> list[dict]:
        return await self._money_documents("sales-receipts", date_from, date_to)

    async def get_sales_credits_read_only(self, date_from: date, date_to: date) -> list[dict]:
        """Credit memos: in QuickBooks Desktop a refund is recorded as one too."""
        return await self._money_documents("credit-memos", date_from, date_to)

    async def get_inventory(self) -> list[InventoryItem]:
        raw = await self._paginate("/quickbooks-desktop/inventory-items")
        return [self._normalize_inventory_item(i) for i in raw]

    async def get_customer_addresses(self) -> list[dict]:
        """Active customers with the address goods go to, for matching orders."""
        out = []
        for raw in await self._paginate("/quickbooks-desktop/customers"):
            if raw.get("isActive") is False:
                continue
            ship, bill = raw.get("shippingAddress") or {}, raw.get("billingAddress") or {}
            address = ship if ship.get("line1") and (ship.get("city") or ship.get("postalCode")) else bill
            out.append({
                "id": str(raw["id"]), "name": " ".join(str(raw.get("fullName") or raw.get("name") or "").split()), "email": raw.get("email") or "",
                "street": " ".join(str(address[k]) for k in ("line1", "line2", "line3", "line4") if address.get(k)),
                "city": address.get("city") or "", "state": address.get("state") or "", "zip": address.get("postalCode") or "",
                "phone": raw.get("phone") or ""})
        return [c for c in out if c["name"]]

    async def get_order_catalog(self) -> list[dict]:
        """Products for matching orders. In QuickBooks Desktop the item name is
        usually the item number, and the sales description is what people call it."""
        out = []
        for raw in await self._paginate("/quickbooks-desktop/inventory-items"):
            name = " ".join(str(raw.get("name") or "").split())
            words = " ".join(str(raw.get("salesDescription") or "").split())
            out.append({"id": str(raw["id"]), "name": words or name, "sku": str(raw.get("sku") or "").strip() or (name if words else ""),
                        "price": optional_decimal_field(raw.get("salesPrice"), "Conductor salesPrice"), "active": raw.get("isActive") is not False})
        return out

    async def get_purchase_orders(self) -> list[PurchaseOrder]:
        raw = await self._paginate("/quickbooks-desktop/purchase-orders")
        return [self._normalize_purchase_order(p) for p in raw]

    # ------------------------------------------------------------------
    # Finance planning reads (GET-only via Conductor; never write)
    # ------------------------------------------------------------------

    @staticmethod
    def _ref(raw: dict, key: str) -> tuple[str, str]:
        ref = raw.get(key)
        if not isinstance(ref, dict):
            return "", ""
        return str(ref.get("id") or ""), str(ref.get("fullName") or ref.get("name") or "")

    @staticmethod
    def _currency(raw: dict) -> Optional[str]:
        ref = raw.get("currency")
        value = ref.get("id") if isinstance(ref, dict) else None
        return value if isinstance(value, str) and len(value) == 3 else None

    @staticmethod
    def _open_bill_balance(item: dict, total: Decimal) -> Decimal:
        """What is still owed. ``amountDue`` is the full bill, before payments.

        QuickBooks can leave ``openAmount`` out, or report the vendor's whole
        balance in it. Then the payments and credits on the bill are used.
        """
        remaining = optional_decimal_field(item.get("openAmount"), "Conductor bill openAmount")
        if remaining is not None and 0 <= remaining <= total:
            return remaining
        paid = sum((abs(optional_decimal_field(t.get("amount"), "Conductor bill payment") or Decimal("0"))
                    for t in item.get("linkedTransactions") or [] if isinstance(t, dict)
                    and t.get("transactionType") in ("bill_payment_check", "bill_payment_credit_card", "vendor_credit")),
                   Decimal("0"))
        return max(total - paid, Decimal("0"))

    async def get_open_bills_read_only(self) -> list[dict]:
        raw = await self._paginate("/quickbooks-desktop/bills",
                                   {"paymentStatus": "not_paid", "includeLinkedTransactions": "true"})
        result = []
        for item in raw:
            total = decimal_field(item.get("amountDue"), "Conductor bill amountDue")
            balance = self._open_bill_balance(item, total)
            if balance <= 0:
                continue
            vendor_id, vendor_name = self._ref(item, "vendor")
            accounts = [str((line.get("account") or {}).get("fullName") or "")
                        for line in item.get("expenseLines") or [] if isinstance(line, dict)]
            descriptions = [str(line.get("memo") or line.get("description") or "")
                            for line in [*(item.get("expenseLines") or []), *(item.get("itemLines") or [])]
                            if isinstance(line, dict)]
            result.append({
                "source_bill_id": str(item["id"]), "doc_number": item.get("refNumber"),
                "vendor_id": vendor_id, "vendor_name": vendor_name,
                "txn_date": item.get("transactionDate"), "due_date": item.get("dueDate"),
                "total": total, "balance": balance, "currency": self._currency(item),
                "line_accounts": [a for a in accounts if a][:20],
                "line_descriptions": [d for d in descriptions if d][:20],
                "lines": [{"name": self._ref(line, "item")[1] or self._ref(line, "account")[1], "detail": line.get("memo") or line.get("description"),
                           "quantity": line.get("quantity"), "amount": line["amount"]}
                          for line in [*(item.get("itemLines") or []), *(item.get("expenseLines") or [])]
                          if isinstance(line, dict) and line.get("amount") not in (None, "")],
            })
        return result

    async def get_vendor_credits_read_only(self) -> list[dict]:
        raw = await self._paginate("/quickbooks-desktop/vendor-credits")
        result = []
        for item in raw:
            vendor_id, vendor_name = self._ref(item, "vendor")
            remaining = item.get("openAmount")
            result.append({
                "source_credit_id": str(item["id"]), "vendor_id": vendor_id, "vendor_name": vendor_name,
                "total": optional_decimal_field(item.get("creditAmount"), "Conductor vendor credit total"),
                "balance": optional_decimal_field(remaining, "Conductor vendor credit remaining"),
                "reference": str(item.get("refNumber") or ""), "txn_date": item.get("transactionDate"),
                "memo": str(item.get("memo") or "")[:500],
                "currency": self._currency(item),
            })
        return result

    async def get_vendor_names_read_only(self) -> list[str]:
        raw = await self._paginate("/quickbooks-desktop/vendors", {"status": "active"})
        return [name for item in raw if (name := str(item.get("name") or "").strip())]

    async def get_bank_balances_read_only(self) -> list[dict]:
        raw = await self._paginate("/quickbooks-desktop/accounts", {"accountType": "bank"})
        result = []
        for item in raw:
            if item.get("isActive") is False or str(item.get("accountType", "bank")).lower() != "bank":
                continue
            result.append({
                "id": str(item["id"]), "name": item.get("fullName") or item.get("name") or "",
                "balance": decimal_field(item.get("balance"),
                                         "Conductor account balance", signed=True),
                "currency": self._currency(item),
            })
        return result

    async def get_customer_payments_read_only(self, date_from: date, date_to: date) -> list[dict]:
        raw = await self._paginate("/quickbooks-desktop/receive-payments", {
            "transactionDateFrom": date_from.isoformat(), "transactionDateTo": date_to.isoformat(),
        })
        result = []
        for item in raw:
            customer_id, _ = self._ref(item, "customer")
            invoice_ids = [str(t.get("transactionId")) for t in item.get("appliedToTransactions") or []
                           if isinstance(t, dict) and t.get("transactionId")]
            result.append({"source_payment_id": str(item["id"]), "customer_id": customer_id,
                           "paid_date": item.get("transactionDate"), "invoice_ids": invoice_ids})
        return result

    async def get_credit_memos_read_only(self, date_from: date, date_to: date) -> list[dict]:
        raw = await self._paginate("/quickbooks-desktop/credit-memos", {
            "transactionDateFrom": date_from.isoformat(), "transactionDateTo": date_to.isoformat(),
        })
        result = []
        for item in raw:
            customer_id, customer_name = self._ref(item, "customer")
            lines = []
            for line in [*(item.get("lines") or []),
                         *(x for g in item.get("lineGroups") or [] for x in g.get("lines") or [])]:
                if not isinstance(line, dict) or line.get("amount") in (None, ""):
                    continue
                lines.append({
                    "item_id": str((line.get("item") or {}).get("id") or ""),
                    "quantity": optional_decimal_field(line.get("quantity"), "Conductor credit memo qty") or Decimal("0"),
                    "amount": decimal_field(line.get("amount"), "Conductor credit memo amount", signed=True),
                })
            result.append({
                "source_credit_memo_id": str(item["id"]), "customer_id": customer_id,
                "customer_name": customer_name, "txn_date": item.get("transactionDate"),
                "total": decimal_field(item.get("totalAmount"), "Conductor credit memo total"),
                "currency": self._currency(item), "line_items": lines,
            })
        return result

    async def get_item_costs_read_only(self) -> dict[str, dict]:
        raw = await self._paginate("/quickbooks-desktop/inventory-items")
        result: dict[str, dict] = {}
        for item in raw:
            cost = optional_decimal_field(item.get("purchaseCost"), "Conductor purchaseCost")
            result[str(item["id"])] = {
                "name": " ".join(str(item.get("name") or "").split())[:120],
                "sku": " ".join(str(item.get("sku") or item.get("salesDescription") or "").split())[:60],
                "brand": None,
                "unit_cost": cost if cost else None,
                "unit_price": optional_decimal_field(item.get("salesPrice"), "Conductor salesPrice") or None,
            }
        return result

    async def get_open_purchase_orders_read_only(self) -> list[dict]:
        raw = await self._paginate("/quickbooks-desktop/purchase-orders", {"includeLinkedTransactions": "true"})
        result = []
        for item in raw:
            if item.get("isFullyReceived") or item.get("isManuallyClosed"):
                continue
            vendor_id, vendor_name = self._ref(item, "vendor")
            billed = any(
                isinstance(t, dict) and str(t.get("transactionType", "")).lower() == "bill"
                for t in item.get("linkedTransactions") or []
            )
            result.append({
                "source_po_id": str(item["id"]), "vendor_id": vendor_id, "vendor_name": vendor_name,
                "total": decimal_field(item.get("totalAmount"), "Conductor PO totalAmount"),
                "expected_date": item.get("expectedDate"), "billed": billed,
                "currency": self._currency(item),
                "number": str(item.get("refNumber") or "") or None, "order_date": item.get("transactionDate"),
                "lines": [{"item_id": self._ref(line, "item")[0], "name": self._ref(line, "item")[1], "detail": line.get("description"),
                           "quantity": line.get("quantity"), "unit_price": line.get("rate"), "amount": line.get("amount")}
                          for line in item.get("lines") or [] if isinstance(line, dict) and (line.get("item") or line.get("amount"))],
            })
        return result

    async def health_check(self) -> None:
        """Ask QuickBooks itself to answer. Raises when it cannot be reached."""
        await self._get("/quickbooks-desktop/health-check")

    async def test_connection(self) -> bool:
        try:
            await self.health_check()
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Product sync (pricing desk)
    # ------------------------------------------------------------------

    @staticmethod
    def _product(raw: dict) -> dict:
        return {
            "id": str(raw["id"]), "name": " ".join(str(raw.get("name") or "").split()),
            "sku": " ".join(str(raw.get("sku") or "").split()),
            "price": optional_decimal_field(raw.get("salesPrice"), "Conductor salesPrice"),
            "cost": optional_decimal_field(raw.get("purchaseCost"), "Conductor purchaseCost"),
            "brand": None, "active": raw.get("isActive") is not False,
        }

    async def get_product_items(self) -> list[dict]:
        return [self._product(i) for i in await self._paginate("/quickbooks-desktop/inventory-items")]

    @staticmethod
    def _check_lengths(values: dict) -> None:
        from app.pricing_desk.quickbooks_sync import ProductSyncError

        if len(values.get("name") or "") > 31 or len(values.get("sku") or "") > 31:
            raise ProductSyncError("QuickBooks Desktop allows 31 characters. Shorten the product name or code")

    async def create_product_item(self, values: dict, *, idempotency_key: str) -> dict:
        """Create a product with the accounts the company already uses.

        QuickBooks Desktop refuses a second product with the same name, so a
        retry cannot create a duplicate.
        """
        from app.pricing_desk.quickbooks_sync import ProductSyncError

        self._check_lengths(values)
        keys = ("incomeAccount", "cogsAccount", "assetAccount")
        accounts = []
        for item in await self._paginate("/quickbooks-desktop/inventory-items"):
            ids = tuple(str(item[k]["id"]) if isinstance(item.get(k), dict) and item[k].get("id") else "" for k in keys)
            if all(ids):
                accounts.append(ids)
        if not accounts:
            raise ProductSyncError("Create your first product in QuickBooks, so Lion BI can copy its accounts")
        usual = max(set(accounts), key=accounts.count)
        payload = {"name": values["name"], "incomeAccountId": usual[0], "cogsAccountId": usual[1], "assetAccountId": usual[2],
                   "externalId": idempotency_key}
        if values.get("sku"):
            payload["sku"] = values["sku"]
        if values.get("price") is not None:
            payload["salesPrice"] = str(values["price"])
        return self._product(await self._post("/quickbooks-desktop/inventory-items", payload))

    async def update_product_item(self, item_id: str, values: dict) -> dict:
        self._check_lengths(values)
        current = await self._get(f"/quickbooks-desktop/inventory-items/{item_id}")
        payload = {"revisionNumber": current["revisionNumber"]}
        for key, name in (("name", "name"), ("sku", "sku"), ("price", "salesPrice")):
            if values.get(key) is not None:
                payload[name] = str(values[key])
        return self._product(await self._post(f"/quickbooks-desktop/inventory-items/{item_id}", payload))

    # ------------------------------------------------------------------
    # Write-back methods
    # ------------------------------------------------------------------

    async def create_purchase_order(
        self,
        vendor_id: str,
        line_items: list[dict],
        ship_date: Optional[date] = None,
        memo: Optional[str] = None,
    ) -> PurchaseOrder:
        """Create a PurchaseOrder via Conductor."""
        conductor_lines = [
            {
                "itemId": item["item_id"],
                "description": item.get("description", ""),
                "quantity": float(item.get("quantity", 1)),
                "rate": str(item.get("unit_cost", 0)),
            }
            for item in line_items
        ]

        payload: dict = {
            "vendorId": vendor_id,
            "lines": conductor_lines,
            "transactionDate": date.today().isoformat(),
        }
        if ship_date:
            payload["expectedDate"] = ship_date.isoformat()
        if memo:
            payload["memo"] = memo

        raw = await self._post("/quickbooks-desktop/purchase-orders", payload)
        return self._normalize_purchase_order(raw)

    async def update_invoice_status(
        self,
        invoice_id: str,
        status: str,
    ) -> Invoice:
        """
        Update invoice status via Conductor. Supported: "void".
        """
        if status != "void":
            raise ValueError(
                f"QBD only supports status='void' via update_invoice_status. "
                f"To mark as paid use create_payment(). Got: {status!r}"
            )

        await self._post(f"/quickbooks-desktop/invoices/{invoice_id}/void", {})
        raw = await self._get(f"/quickbooks-desktop/invoices/{invoice_id}")
        return self._normalize_invoice(raw)

    async def create_payment(
        self,
        customer_id: str,
        amount: Decimal,
        invoice_id: Optional[str] = None,
        payment_method: str = "check",
        memo: Optional[str] = None,
    ) -> Payment:
        """Record a customer payment via Conductor."""
        payload: dict = {
            "customerId": customer_id,
            "totalAmount": str(amount),
            "transactionDate": date.today().isoformat(),
            # QuickBooks Desktop wants its own payment-method id, so the method
            # is written in the memo instead.
            "memo": " - ".join(x for x in (memo, f"Paid by {payment_method}") if x),
        }
        if invoice_id:
            payload["applyToTransactions"] = [
                {"transactionId": invoice_id, "paymentAmount": str(amount)}
            ]
        else:
            payload["isAutoApply"] = False

        raw = await self._post("/quickbooks-desktop/receive-payments", payload)
        raw_customer_id, raw_customer_name = self._ref(raw, "customer")
        return Payment(
            id=raw["id"],
            qb_id=raw["id"],
            customer_id=raw_customer_id or customer_id,
            customer_name=raw_customer_name,
            date=date.fromisoformat(raw["transactionDate"]) if raw.get("transactionDate") else date.today(),
            amount=Decimal(str(raw.get("totalAmount", amount))),
            invoice_id=invoice_id,
            payment_method=payment_method,
            memo=raw.get("memo"),
        )
