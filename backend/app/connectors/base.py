from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional


@dataclass
class Customer:
    id: str
    qb_id: str
    name: str
    email: Optional[str]
    phone: Optional[str]
    state: Optional[str]
    balance: Optional[Decimal]  # None: QuickBooks did not report one
    # Lifetime/period sales are not part of a QuickBooks customer record.
    # None means "not observed"; compute sales from invoices instead. Never
    # fill this from a balance field (money owed is not money sold).
    total_sales: Optional[Decimal] = None


@dataclass
class Invoice:
    id: str
    qb_id: str
    customer_id: str
    customer_name: str
    date: date
    due_date: Optional[date]
    total: Decimal
    balance: Decimal
    status: str
    line_items: list[dict]
    line_items_observed: bool = True
    # QuickBooks 'Sales Rep' invoice custom field, when the company uses one.
    sales_rep: Optional[str] = None
    # ISO currency from the source (QBO CurrencyRef / Conductor currency) when
    # the source reports one. None means "not reported" (home currency
    # assumed); it never means the amount was converted.
    currency: Optional[str] = None
    # The number printed on the document; the ids above are internal.
    number: Optional[str] = None
    # Sales tax included in ``total``. None means the source reported none.
    tax: Optional[Decimal] = None
    # Home-currency units for one unit of ``currency``; None means home currency.
    exchange_rate: Optional[Decimal] = None


@dataclass
class InventoryItem:
    id: str
    qb_id: str
    name: str
    sku: Optional[str]
    quantity_on_hand: Decimal
    unit_price: Decimal
    purchase_cost: Decimal
    reorder_point: Optional[Decimal]


@dataclass
class PurchaseOrder:
    id: str
    qb_id: str
    vendor_id: str
    vendor_name: str
    date: date
    expected_date: Optional[date]
    total: Decimal
    status: str
    line_items: list[dict]


@dataclass
class Payment:
    id: str
    qb_id: str
    customer_id: str
    customer_name: str
    date: date
    amount: Decimal
    invoice_id: Optional[str]
    payment_method: str
    memo: Optional[str]


class QuickBooksAdapter(ABC):
    """
    Unified interface for QuickBooks data access and write-back.
    Implementations: QBDesktopAdapter (Conductor), QBOnlineAdapter (Intuit API).
    The AI and business logic only interact with this interface.
    """

    @abstractmethod
    async def get_customers(self) -> list[Customer]: ...

    @abstractmethod
    async def get_invoices(
        self, date_from: date, date_to: date
    ) -> list[Invoice]: ...

    @abstractmethod
    async def get_inventory(self) -> list[InventoryItem]: ...

    @abstractmethod
    async def get_purchase_orders(self) -> list[PurchaseOrder]: ...

    @abstractmethod
    async def test_connection(self) -> bool: ...

    # ── Write-back methods ────────────────────────────────────────────────────

    @abstractmethod
    async def create_purchase_order(
        self,
        vendor_id: str,
        line_items: list[dict],
        ship_date: Optional[date] = None,
        memo: Optional[str] = None,
    ) -> PurchaseOrder:
        """
        Create a new purchase order in QuickBooks.

        line_items format:
            [{"item_id": "...", "description": "...", "quantity": 10, "unit_cost": 5.00}]
        """
        ...

    @abstractmethod
    async def update_invoice_status(
        self,
        invoice_id: str,
        status: str,
    ) -> Invoice:
        """
        Update the status of an existing invoice.
        Supported status values: "void" (voids the invoice in QB).
        Marking as "paid" should be done via create_payment().
        """
        ...

    @abstractmethod
    async def create_payment(
        self,
        customer_id: str,
        amount: Decimal,
        invoice_id: Optional[str] = None,
        payment_method: str = "check",
        memo: Optional[str] = None,
    ) -> Payment:
        """
        Record a customer payment in QuickBooks.
        If invoice_id is provided, applies the payment to that invoice.
        """
        ...

    # ── Product sync (pricing desk) ───────────────────────────────────────────
    # Implemented by both adapters. Writes are reached only through
    # app.pricing_desk.quickbooks_sync, which holds the switches and the audit.

    async def get_product_items(self) -> list[dict]:
        """[{id, name, sku, price, cost, brand, active}] with exact Decimals or None."""
        raise NotImplementedError

    async def create_product_item(self, values: dict, *, idempotency_key: str) -> dict:
        raise NotImplementedError

    async def update_product_item(self, item_id: str, values: dict) -> dict:
        raise NotImplementedError
