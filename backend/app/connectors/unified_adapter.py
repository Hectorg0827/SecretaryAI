"""
Unified Data Adapter — single interface for ALL data sources.
The AI and business logic only talk to this class.
It routes requests through the AccessRouter (API → Playwright → File Ingestion → Computer Use).

Decision logic:
  QuickBooks data → QB connector (Desktop or Online) via AccessRouter API path
  Gmail           → Gmail connector
  Google Sheets   → Sheets connector
  Portals/files   → AccessRouter selects least-fragile path automatically
"""
import asyncio
from datetime import date, datetime, timedelta
from typing import Optional

from app.connectors.errors import QuickBooksNotConnected
from app.connectors.base import Customer, Invoice, InventoryItem, Payment, PurchaseOrder, QuickBooksAdapter
from app.connectors.qb_desktop import QBDesktopAdapter
from app.connectors.qb_online import QBOnlineAdapter
from app.connectors.gmail_connector import GmailConnector
from app.connectors.google_sheets import GoogleSheetsConnector
from app.connectors.outlook import OutlookConnector
from app.connectors.shopify import ShopifyConnector
from app.connectors.shiptrack import ShipTrackConnector
from app.computer_use.engine import ComputerUseEngine


HISTORY_START = date(1990, 1, 1)  # far enough back to hold every invoice

class UnifiedDataAdapter:
    """
    Single interface for all data sources.

    Usage:
        adapter = UnifiedDataAdapter(company_config)
        customers = await adapter.get_all_customers()
        orders    = await adapter.get_orders_last_n_days(30)
        inventory = await adapter.get_inventory_merged()  # QB + warehouse
    """

    def __init__(self, company_config: dict):
        self._config = company_config
        self._qb: Optional[QuickBooksAdapter] = None
        self._gmail: Optional[GmailConnector] = None
        self._sheets: Optional[GoogleSheetsConnector] = None
        self._outlook: Optional[OutlookConnector] = None
        self._shopify: Optional[ShopifyConnector] = None
        self._shiptrack: Optional[ShipTrackConnector] = None
        self._computer_use: Optional[ComputerUseEngine] = None
        self._setup_connectors()

    def _setup_connectors(self) -> None:
        cfg = self._config

        # QB connector — Desktop or Online
        qb_type = cfg.get("qb_type")
        if qb_type == "desktop" and cfg.get("conductor_end_user_id"):
            self._qb = QBDesktopAdapter(
                api_key=cfg["conductor_api_key"],
                end_user_id=cfg["conductor_end_user_id"],
            )
        elif qb_type == "online":
            self._qb = QBOnlineAdapter(
                client_id=cfg["qbo_client_id"],
                client_secret=cfg["qbo_client_secret"],
                access_token=cfg["qbo_access_token"],
                refresh_token=cfg["qbo_refresh_token"],
                realm_id=cfg["qbo_realm_id"],
                on_token_refresh=self._persist_qbo_tokens,
            )
            # Share the ciphertext generation with this request's connector.
            # The connector re-reads the row only while holding the Redis lease.
            self._qb._qbo_refresh_config = cfg

        # An internal staging acceptance fixture may be limited to QBO only.
        # Do not initialize Anthropic Computer Use, carrier tracking, email,
        # other connectors, or the AccessRouter on this restricted path.
        # All normal application adapters keep their original setup behavior.
        if cfg.get("_qbo_only") is True:
            self._router = None
            self._db = None
            return

        # Gmail
        if cfg.get("gmail_credentials"):
            self._gmail = GmailConnector(
                credentials=cfg["gmail_credentials"],
                on_token_refresh=cfg.get("_on_google_token_refresh"),
            )

        # Google Sheets
        if cfg.get("google_credentials"):
            self._sheets = GoogleSheetsConnector(credentials=cfg["google_credentials"])

        # Outlook connector
        if cfg.get("ms_tenant_id") and cfg.get("ms_access_token"):
            self._outlook = OutlookConnector(
                tenant_id=cfg["ms_tenant_id"],
                client_id=cfg.get("ms_client_id", ""),
                client_secret=cfg.get("ms_client_secret", ""),
                access_token=cfg["ms_access_token"],
                refresh_token=cfg.get("ms_refresh_token", ""),
                on_token_refresh=self._persist_outlook_tokens,
            )

        # Shopify connector
        if cfg.get("shopify_shop_domain") and (
                cfg.get("shopify_access_token") or cfg.get("shopify_client_secret")):
            self._shopify = ShopifyConnector(
                shop_domain=cfg["shopify_shop_domain"],
                access_token=cfg.get("shopify_access_token") or "",
                client_id=cfg.get("shopify_client_id") or "",
                client_secret=cfg.get("shopify_client_secret") or "",
            )

        # Shipment tracking connector (credentials optional)
        self._shiptrack = ShipTrackConnector(
            fedex_api_key=cfg.get("fedex_api_key") or "",
            fedex_secret_key=cfg.get("fedex_secret_key") or "",
            ups_client_id=cfg.get("ups_client_id") or "",
            ups_client_secret=cfg.get("ups_client_secret") or "",
            dhl_api_key=cfg.get("dhl_api_key") or "",
        )

        # Computer Use Engine — kept as last-resort fallback inside AccessRouter
        self._computer_use = ComputerUseEngine(company_config=cfg)

        # Access Router — replaces ad-hoc CU calls for portals and files
        # Lazy: requires a DB reference; set via set_db() after construction
        self._router = None
        self._db = None

    # ------------------------------------------------------------------
    # Token persistence callback (called by QBOnlineAdapter after refresh)
    # ------------------------------------------------------------------

    async def _persist_qbo_tokens(
        self, access_token: str, refresh_token: str, expires_in: int = 3600
    ) -> None:
        """Durably persist rotating tokens or fail the refresh as incomplete."""
        import logging
        log = logging.getLogger(__name__)

        company_id = self._config.get("id")
        if not company_id:
            raise RuntimeError("Cannot persist QBO token refresh without a company identifier")

        try:
            from starlette.concurrency import run_in_threadpool
            from app.config import get_settings
            from app.utils.qbo_token_store import create_qbo_client, persist_rotated_qbo_tokens

            settings = get_settings()
            expected = self._config.get("_qbo_expected_refresh_ciphertext")
            realm_id = self._config.get("qbo_realm_id")

            def persist() -> str:
                # Supabase's pinned client is synchronous: keep it off the
                # async worker's event loop and bound by the QBO DB timeout.
                return persist_rotated_qbo_tokens(
                    create_qbo_client(settings),
                    company_id=company_id,
                    expected_refresh_ciphertext=expected,
                    realm_id=realm_id,
                    access_token=access_token,
                    refresh_token=refresh_token,
                    expires_in=expires_in,
                    secret_key=settings.secret_key,
                )

            encrypted_refresh = await run_in_threadpool(persist)
            self._config["_qbo_expected_refresh_ciphertext"] = encrypted_refresh
            log.info("QBO tokens refreshed and persisted for company %s", company_id)
        except Exception as exc:
            log.error("Failed to persist refreshed QBO tokens for company %s", company_id)
            raise RuntimeError("QBO token refresh could not be persisted") from exc

    async def _persist_outlook_tokens(self, access_token: str, refresh_token: str) -> None:
        """Persist Microsoft rotation only for the currently connected generation."""
        import logging

        log = logging.getLogger(__name__)
        company_id = self._config.get("id")
        if not company_id:
            raise RuntimeError("Cannot persist Outlook token refresh without a company identifier")
        prior_ciphertext = self._config.get("_ms_expected_refresh_ciphertext")
        if not prior_ciphertext:
            raise RuntimeError("Cannot rotate Outlook tokens without a persisted refresh generation")
        try:
            from starlette.concurrency import run_in_threadpool
            from app.config import get_settings
            from app.utils.encryption import encrypt
            from app.utils.qbo_token_store import create_qbo_client

            settings = get_settings()
            next_refresh = encrypt(refresh_token, settings.secret_key)
            next_access = encrypt(access_token, settings.secret_key)

            def persist() -> None:
                result = create_qbo_client(settings).table("companies").update({
                    "ms_access_token": next_access,
                    "ms_refresh_token": next_refresh,
                }).eq("id", company_id).eq(
                    "ms_refresh_token", prior_ciphertext
                ).execute()
                if len(getattr(result, "data", None) or []) != 1:
                    raise RuntimeError("Outlook token generation changed")

            await run_in_threadpool(persist)
            self._config["_ms_expected_refresh_ciphertext"] = next_refresh
            log.info("Outlook tokens refreshed and persisted for a company")
        except Exception as exc:
            log.error("Outlook token refresh could not be persisted")
            raise RuntimeError("Outlook token refresh could not be persisted") from exc

    @property
    def google_sheets(self) -> Optional[GoogleSheetsConnector]:
        """Sheets uses the same Google sign-in as Gmail; None when Google is not connected."""
        if self._sheets is None and self._gmail is not None:
            return GoogleSheetsConnector(credentials=self._gmail._creds_dict)
        return self._sheets

    def set_db(self, db) -> None:
        """Attach a DB client so the AccessRouter can log path decisions."""
        from app.router.access_router import AccessRouter
        self._db = db
        self._router = AccessRouter(self._config, db)

    def _get_router(self):
        if self._router is None:
            # Fallback: router without DB logging (e.g. in tests or tasks)
            from app.router.access_router import AccessRouter
            self._router = AccessRouter(self._config, _NoopDB())
        return self._router

    # ------------------------------------------------------------------
    # QuickBooks data
    # ------------------------------------------------------------------

    recent_reads_on = False

    def reuse_recent_reads(self) -> None:
        """For chat: skip downloading QuickBooks records that have not changed in the last minutes."""
        if isinstance(self._qb, QBOnlineAdapter) and self._config.get("id"):
            self._qb.reuse_recent_reads(str(self._config["id"]))
            self.recent_reads_on = True

    async def get_all_customers(self) -> list[Customer]:
        if not self._qb:
            raise QuickBooksNotConnected()
        return await self._qb.get_customers()

    async def get_orders_last_n_days(self, days: int = 30) -> list[Invoice]:
        if not self._qb:
            raise QuickBooksNotConnected()
        date_to = date.today()
        date_from = date_to - timedelta(days=days)
        return await self._qb.get_invoices(date_from, date_to)

    async def get_invoice_summaries_last_n_days(self, days: int = 30) -> list[Invoice]:
        """Read financial invoice headers when line-level detail is unnecessary.

        QBO validates date, identity, amount and balance independently from
        product line detail. Desktop still uses its existing strict source.
        """
        if not self._qb:
            raise QuickBooksNotConnected()
        date_to = date.today()
        date_from = date_to - timedelta(days=days)
        return await self.get_invoice_summaries_between(date_from, date_to)

    async def get_invoice_summaries_between(self, date_from: date, date_to: date) -> list[Invoice]:
        """Use the same validated headers for selection and follow-up checks."""
        if not self._qb:
            raise QuickBooksNotConnected()
        if isinstance(self._qb, QBOnlineAdapter):
            return await self._qb.get_invoice_summaries(date_from, date_to)
        return await self._qb.get_invoices(date_from, date_to)


    async def get_sales_documents_between(self, date_from: date, date_to: date) -> tuple[list, list, list]:
        """(invoices, sales receipts, credits) for app.intelligence.net_sales."""
        if not self._qb:
            raise QuickBooksNotConnected()
        import asyncio
        invoice_read = (self._qb.get_invoice_summaries(date_from, date_to)
                        if isinstance(self._qb, QBOnlineAdapter)
                        else self._qb.get_invoices(date_from, date_to))
        invoices, receipts, credits = await asyncio.gather(
            invoice_read,
            self._qb.get_sales_receipts_read_only(date_from, date_to),
            self._qb.get_sales_credits_read_only(date_from, date_to),
        )
        return invoices, receipts, credits

    async def get_detailed_sales_between(self, date_from: date, date_to: date) -> tuple[list, list, list]:
        """The same documents with their product lines, read side by side."""
        if not self._qb:
            raise QuickBooksNotConnected()
        invoices, receipts, credits = await asyncio.gather(
            self._qb.get_invoices(date_from, date_to),
            self._qb.get_sales_receipts_read_only(date_from, date_to),
            self._qb.get_sales_credits_read_only(date_from, date_to))
        return invoices, receipts, credits

    async def get_bill_lines_read_only(self, date_from: date) -> Optional[list[dict]]:
        """Supplier bills since ``date_from`` with product lines; None when this source has none to give."""
        if not self._qb:
            raise QuickBooksNotConnected()
        if not isinstance(self._qb, QBOnlineAdapter):
            return None
        return await self._qb.get_bill_lines_read_only(date_from)

    async def get_open_invoice_summaries(self) -> list[Invoice]:
        """Every unpaid invoice, however old."""
        return await self._finance_read("get_open_invoice_summaries")

    async def get_open_customer_invoices(self, today: date) -> list[Invoice]:
        """Unpaid customer invoices, however old. Only QuickBooks Online can list just those."""
        if isinstance(self._qb, QBOnlineAdapter):
            return await self._qb.get_open_customer_invoices(today)
        return await self.get_invoice_summaries_between(HISTORY_START, today)

    async def get_invoices_for_payments(self, ids: set[str], known: list[Invoice], since: date, today: date) -> list[Invoice]:
        """``known`` plus the invoices in ``ids`` it does not have, for their due dates."""
        if not isinstance(self._qb, QBOnlineAdapter):
            return known  # the read above already holds every invoice
        have = {str(i.qb_id) for i in known}
        rows = list(known)
        if ids - have:
            # Most are recent, and these months are shared with the sales figures.
            recent = [i for i in await self._qb.get_invoice_summaries(since, today) if str(i.qb_id) not in have]
            rows += recent
            have |= {str(i.qb_id) for i in recent}
        if ids - have:
            rows += await self._qb.get_invoices_by_id(sorted(ids - have))
        return rows

    async def get_inventory_qb(self) -> list[InventoryItem]:
        if not self._qb:
            raise QuickBooksNotConnected()
        return await self._qb.get_inventory()

    async def get_qbo_bill_read_only(self, bill_id: str) -> dict:
        """Sandbox-only candidate match data; accounting entries stay untouched."""
        from app.config import get_settings
        if get_settings().intuit_environment != "sandbox":
            raise RuntimeError("QuickBooks Bill comparison requires sandbox")
        if not isinstance(self._qb, QBOnlineAdapter):
            raise RuntimeError("QuickBooks Online sandbox connection unavailable")
        return await self._qb.get_bill_read_only(bill_id)

    async def get_qbo_finance_document_headers_read_only(self, entity: str) -> list:
        """Read-only QBO invoice/bill headers for aggregate counts.

        Live books only from the production server; otherwise the sandbox.
        """
        from app.config import get_settings
        from app.utils.deployment import quickbooks_document_counts_allowed
        if not quickbooks_document_counts_allowed(get_settings()):
            raise RuntimeError("Finance document coverage requires production or QuickBooks sandbox")
        if not isinstance(self._qb, QBOnlineAdapter):
            raise RuntimeError("QuickBooks Online connection unavailable")
        if entity == "ar":
            return await self._qb.get_invoice_headers_read_only()
        if entity == "ap":
            return await self._qb.get_bill_headers_read_only()
        raise ValueError("Unsupported finance document source")

    async def get_qbo_ar_payment_match_preview_read_only(
        self, *, company_id: str, as_of: date,
    ) -> dict:
        """Read-only staging cash application preview; no payment writes.

        This is deliberately not an API route or a Lola business-data tool.
        Both provider feeds must finish completely before source coverage is
        declared. Comparison never certifies books or authorizes payment.
        """
        from app.config import get_settings
        from app.scheduler.ar_payment_evidence import (
            ARPaymentEvidenceInvalid,
            assert_stable_ar_source_view,
            compare_ar_payment_allocations,
        )

        settings = get_settings()
        if (settings.secretaryai_deployment_env.strip().lower() != "staging"
                or settings.intuit_environment != "sandbox"):
            raise RuntimeError("AR payment preview is staging sandbox only")
        config = getattr(self, "_config", None)
        if not isinstance(config, dict):
            raise PermissionError("AR payment preview tenant not verified")
        configured = config.get("company_id", config.get("id"))
        if (not isinstance(company_id, str) or not company_id
                or configured != company_id
                or (config.get("company_id") and config.get("id")
                    and config["company_id"] != config["id"])):
            raise PermissionError("AR payment preview tenant not verified")
        if not isinstance(self._qb, QBOnlineAdapter):
            raise RuntimeError("QuickBooks Online sandbox connection unavailable")
        if not isinstance(as_of, date) or isinstance(as_of, datetime):
            raise ValueError("AR payment preview requires an as-of date")

        # QBO query pagination and successive Invoice/Payment reads do NOT
        # provide a transactionally consistent snapshot. Two independently
        # complete, bounded source reads can at least detect observed drift.
        # This remains a manual staging-only, non-certified preview.
        currency_context = await self._qb.get_ar_currency_context_read_only()
        invoice_count_before = await self._qb.get_ar_source_count_read_only("Invoice")
        payment_count_before = await self._qb.get_ar_source_count_read_only("Payment")
        credit_count_before = await self._qb.get_ar_source_count_read_only("CreditMemo")
        invoices = await self._qb.get_ar_invoice_evidence_read_only(
            currency_context=currency_context,
        )
        payments = await self._qb.get_ar_payment_evidence_read_only(
            currency_context=currency_context,
        )
        credit_memos = await self._qb.get_ar_credit_memo_evidence_read_only(
            currency_context=currency_context,
        )
        # Reverse read order to bracket the cross-source reconciliation.
        credit_memos_check = await self._qb.get_ar_credit_memo_evidence_read_only(
            currency_context=currency_context,
        )
        payments_check = await self._qb.get_ar_payment_evidence_read_only(
            currency_context=currency_context,
        )
        invoices_check = await self._qb.get_ar_invoice_evidence_read_only(
            currency_context=currency_context,
        )
        currency_context_check = await self._qb.get_ar_currency_context_read_only()
        invoice_count_after = await self._qb.get_ar_source_count_read_only("Invoice")
        payment_count_after = await self._qb.get_ar_source_count_read_only("Payment")
        credit_count_after = await self._qb.get_ar_source_count_read_only("CreditMemo")
        if (not isinstance(currency_context, dict)
                or currency_context_check != currency_context):
            raise ARPaymentEvidenceInvalid("AR currency preferences changed during comparison")
        # Pagination may end cleanly but silently miss a moving page. Compare
        # both passes against QBO's independent entity COUNT query; a
        # QueryResponse.totalCount on SELECT * only counts that page.
        if (type(invoice_count_before) is not int
                or type(invoice_count_after) is not int
                or type(payment_count_before) is not int
                or type(payment_count_after) is not int
                or invoice_count_before != invoice_count_after
                or payment_count_before != payment_count_after
                or len(invoices) != invoice_count_before
                or len(invoices_check) != invoice_count_after
                or len(payments) != payment_count_before
                or len(payments_check) != payment_count_after
                or type(credit_count_before) is not int
                or type(credit_count_after) is not int
                or credit_count_before != credit_count_after
                or len(credit_memos) != credit_count_before
                or len(credit_memos_check) != credit_count_after):
            raise ARPaymentEvidenceInvalid("AR provider document count changed or incomplete")
        assert_stable_ar_source_view(invoices, invoices_check, source="invoice")
        assert_stable_ar_source_view(payments, payments_check, source="payment")
        assert_stable_ar_source_view(credit_memos, credit_memos_check, source="credit_memo")
        # Stamp the tenant only *after* validating the adapter's configuration,
        # not from client-supplied provider rows.
        return compare_ar_payment_allocations(
            [{**item, "company_id": company_id} for item in invoices],
            [{**item, "company_id": company_id} for item in payments],
            company_id=company_id, as_of=as_of,
            invoices_complete=True, payments_complete=True,
            credit_memos=[{**item, "company_id": company_id} for item in credit_memos],
            credit_memos_complete=True,
        )

    async def get_sales_report_inputs(
        self, *, current: tuple[date, date], prior: tuple[date, date],
    ) -> dict:
        """Read-only inputs for the year-over-year sales report.

        Invoices, sales receipts and credits (credit memos and refunds) for both
        periods, with line items and the QBO 'Sales Rep' field; product names/SKUs with an auto brand hint, and
        whether the Sales Rep field is configured. Nothing is written.
        """
        if not self._qb:
            raise QuickBooksNotConnected()
        online, qb = isinstance(self._qb, QBOnlineAdapter), self._qb
        answers = await side_by_side(
            self, lambda: qb.get_invoices(*current), lambda: qb.get_invoices(*prior),
            lambda: qb.get_sales_receipts_read_only(*current), lambda: qb.get_sales_credits_read_only(*current),
            lambda: qb.get_sales_receipts_read_only(*prior), lambda: qb.get_sales_credits_read_only(*prior),
            *([qb.get_item_brand_hints] if online else []))
        current_invoices, prior_invoices = answers[:2]
        returns = dict(zip(("current_receipts", "current_credits", "prior_receipts", "prior_credits"), answers[2:6]))
        if online:
            items = answers[6]
            try:
                rep_field = await self._qb.get_sales_rep_field_status()
            except Exception:
                rep_field = "unknown"
            # Preferences do not list fields made with QuickBooks' current custom fields page.
            if any(i.sales_rep for i in current_invoices) or any(i.sales_rep for i in prior_invoices):
                rep_field = "configured"
        else:
            items = {
                str(i.qb_id): {"name": i.name, "sku": i.sku or "", "brand": None}
                for i in await self._qb.get_inventory()
            }
            rep_field = "not_supported"
        return {
            "current_invoices": current_invoices,
            "prior_invoices": prior_invoices,
            **returns,
            "items": items,
            "rep_field": rep_field,
        }

    async def get_item_brand_hints(self) -> dict[str, dict]:
        """Read-only item id -> {name, sku, brand} (QBO parent/category brand).

        QuickBooks Desktop has no brand hint here, so brand is None for it.
        """
        if not self._qb:
            raise QuickBooksNotConnected()
        if isinstance(self._qb, QBOnlineAdapter):
            return await self._qb.get_item_brand_hints()
        return {
            str(i.qb_id): {"name": i.name, "sku": i.sku or "", "brand": None}
            for i in await self._qb.get_inventory()
        }

    async def get_qbo_profit_loss_read_only(self, date_from: date, date_to: date) -> dict:
        """A sandbox-only, GET-only ledger report for the staging finance gate."""
        from app.config import get_settings
        if get_settings().intuit_environment != "sandbox":
            raise RuntimeError("Finance comparison requires QuickBooks sandbox")
        if not isinstance(self._qb, QBOnlineAdapter):
            raise RuntimeError("QuickBooks Online sandbox connection unavailable")
        return await self._qb.get_profit_loss_report_read_only(date_from, date_to)

    # ------------------------------------------------------------------
    # Finance planning (read-only QuickBooks Online / Desktop)
    # ------------------------------------------------------------------

    def finance_source_system(self) -> str:
        if isinstance(self._qb, QBOnlineAdapter):
            return "quickbooks_online"
        if isinstance(self._qb, QBDesktopAdapter):
            return "quickbooks_desktop"
        raise QuickBooksNotConnected()

    async def _finance_read(self, method: str, *args):
        if not self._qb:
            raise QuickBooksNotConnected()
        reader = getattr(self._qb, method, None)
        if reader is None:
            raise RuntimeError("This QuickBooks connection cannot provide that finance data")
        return await reader(*args)

    async def get_home_currency_read_only(self) -> str | None:
        """Home currency from QuickBooks; None when this connection cannot say."""
        if self._qb and getattr(self._qb, "get_home_currency_read_only", None) is None:
            return None
        return await self._finance_read("get_home_currency_read_only")

    async def get_open_bills_read_only(self) -> list[dict]:
        return await self._finance_read("get_open_bills_read_only")

    async def get_vendor_credits_read_only(self) -> list[dict]:
        return await self._finance_read("get_vendor_credits_read_only")

    async def get_bank_balances_read_only(self) -> list[dict]:
        return await self._finance_read("get_bank_balances_read_only")

    async def get_customer_payments_read_only(self, date_from: date, date_to: date) -> list[dict]:
        return await self._finance_read("get_customer_payments_read_only", date_from, date_to)

    async def get_credit_memos_read_only(self, date_from: date, date_to: date) -> list[dict]:
        return await self._finance_read("get_credit_memos_read_only", date_from, date_to)

    async def get_stock_items_read_only(self) -> list[dict]:
        return await self._finance_read("get_stock_items_read_only")

    async def get_item_costs_read_only(self) -> dict[str, dict]:
        return await self._finance_read("get_item_costs_read_only")

    async def get_tax_sales_read_only(self, date_from: date, date_to: date) -> list[dict]:
        """Sales and returns with quantities and delivery state, for tax reports."""
        return await self._finance_read("get_tax_sales_read_only", date_from, date_to)

    async def get_product_items(self) -> list[dict]:
        """Products as QuickBooks holds them, for the pricing desk sync."""
        return await self._finance_read("get_product_items")

    async def get_customer_addresses(self) -> list[dict]:
        """Customers with their delivery address, for matching orders."""
        return await self._finance_read("get_customer_addresses")

    def can_create_estimates(self) -> bool:
        return callable(getattr(self._qb, "create_estimate", None))

    async def create_estimate(self, values: dict, *, request_id: str) -> dict:
        if not self._qb:
            raise QuickBooksNotConnected()
        return await self._qb.create_estimate(values, request_id=request_id)

    async def find_estimate(self, marker: str, since: date) -> Optional[dict]:
        return await self._finance_read("find_estimate", marker, since)

    async def get_suppliers(self) -> list[dict]:
        """Active suppliers with id, name and email."""
        return await self._finance_read("get_suppliers")

    async def get_item_suppliers(self) -> dict[str, list[str]]:
        """Product id -> the suppliers that sell it to us."""
        return await self._finance_read("get_item_suppliers")

    def supplier_invoices(self):
        """The QuickBooks Online connection for bill back invoices; None elsewhere."""
        return self._qb if isinstance(self._qb, QBOnlineAdapter) else None

    async def get_order_catalog(self) -> list[dict]:
        """Products with name, item number and price, for matching orders."""
        return await self._finance_read("get_order_catalog")

    async def create_product_item(self, values: dict, *, idempotency_key: str) -> dict:
        if not self._qb:
            raise QuickBooksNotConnected()
        return await self._qb.create_product_item(values, idempotency_key=idempotency_key)

    async def update_product_item(self, item_id: str, values: dict) -> dict:
        if not self._qb:
            raise QuickBooksNotConnected()
        return await self._qb.update_product_item(item_id, values)

    async def get_open_purchase_orders_read_only(self) -> list[dict]:
        return await self._finance_read("get_open_purchase_orders_read_only")

    async def get_invoices_between(self, date_from: date, date_to: date) -> list[Invoice]:
        """Full invoices (with product lines) issued in [date_from, date_to]."""
        if not self._qb:
            raise QuickBooksNotConnected()
        return await self._qb.get_invoices(date_from, date_to)

    async def get_customer_invoices(self, customer_id: str, date_from: date, date_to: date) -> list[Invoice]:
        """One customer's full invoices issued in [date_from, date_to]."""
        return await self._finance_read("get_customer_invoices", customer_id, date_from, date_to)

    async def get_supplier_names(self) -> list[str]:
        """Active QuickBooks supplier names (read-only)."""
        if not self._qb:
            raise QuickBooksNotConnected()
        return await self._qb.get_vendor_names_read_only()

    async def get_supplier_money_received(self, date_from: date) -> list[dict]:
        """Supplier credits, plus supplier checks deposited in QuickBooks Online.

        QuickBooks Desktop deposits are not readable here, so a check there is
        recorded by a person.
        """
        if not self._qb:
            raise QuickBooksNotConnected()
        start = date_from.isoformat()
        rows = [{"kind": "credit", "id": c["source_credit_id"], "supplier": c["vendor_name"], "amount": c["total"],
                 "date": c.get("txn_date"), "reference": c.get("reference") or "", "memo": c.get("memo") or ""}
                for c in await self._qb.get_vendor_credits_read_only() if str(c.get("txn_date") or "") >= start]
        if hasattr(self._qb, "get_vendor_deposits_read_only"):
            rows += [{"kind": "check", "id": d["source_id"], "supplier": d["vendor_name"], "amount": d["total"],
                      "date": d["txn_date"], "reference": d["reference"], "memo": d["memo"]}
                     for d in await self._qb.get_vendor_deposits_read_only(date_from)]
        return rows

    async def get_purchase_orders(self) -> list[PurchaseOrder]:
        if not self._qb:
            raise QuickBooksNotConnected()
        return await self._qb.get_purchase_orders()

    async def create_purchase_order(
        self,
        vendor_id: str,
        line_items: list[dict],
        ship_date: Optional[date] = None,
        memo: Optional[str] = None,
    ) -> PurchaseOrder:
        """Create a PO in QuickBooks (Desktop or Online)."""
        if not self._qb:
            raise QuickBooksNotConnected()
        return await self._qb.create_purchase_order(
            vendor_id=vendor_id,
            line_items=line_items,
            ship_date=ship_date,
            memo=memo,
        )

    async def update_invoice_status(
        self,
        invoice_id: str,
        status: str,
    ) -> Invoice:
        """Update invoice status in QuickBooks (currently supports 'void')."""
        if not self._qb:
            raise QuickBooksNotConnected()
        return await self._qb.update_invoice_status(invoice_id=invoice_id, status=status)

    async def create_payment(
        self,
        customer_id: str,
        amount,
        invoice_id: Optional[str] = None,
        payment_method: str = "check",
        memo: Optional[str] = None,
    ) -> Payment:
        """Record a customer payment in QuickBooks."""
        if not self._qb:
            raise QuickBooksNotConnected()
        from decimal import Decimal
        return await self._qb.create_payment(
            customer_id=customer_id,
            amount=Decimal(str(amount)),
            invoice_id=invoice_id,
            payment_method=payment_method,
            memo=memo,
        )

    # ------------------------------------------------------------------
    # Merged inventory (QB + any warehouse system via Computer Use)
    # ------------------------------------------------------------------

    async def get_inventory_merged(self) -> list[dict]:
        """
        Merge QB inventory with any additional warehouse system data.
        QB is authoritative for item definitions; warehouse system
        provides real-time location quantities.
        Uses AccessRouter: API → FILE_INGESTION → COMPUTER_USE.
        """
        qb_items = await self.get_inventory_qb()

        policy = self._config.get("inventory_quantity_policy", "qb_authoritative")
        if policy not in ("qb_authoritative", "warehouse_authoritative"):
            raise ValueError("Unknown inventory quantity authority policy")

        router = self._get_router()
        warehouse_data: list[dict] = []
        warehouse_source_status = "unavailable"
        warehouse_source_path = None
        warehouse_fetched_at = None
        try:
            result = await router.route("inventory", {})
            if getattr(result, "is_ok", True) is False:
                raise RuntimeError("Warehouse read returned a source error")
            source = getattr(result, "source", None)
            warehouse_source_path = getattr(source, "value", None)
            fetched_at = getattr(result, "fetched_at", None)
            warehouse_fetched_at = fetched_at.isoformat() if fetched_at else None
            # AccessRouter's default inventory API path queries QuickBooks
            # again. It is NOT an independent warehouse observation.
            if warehouse_source_path == "api":
                warehouse_source_status = "not_independent"
            else:
                payload = result.data
                if isinstance(payload, list):
                    warehouse_data = payload
                elif isinstance(payload, dict):
                    warehouse_data = payload.get("rows", payload.get("items", []))
                else:
                    raise ValueError("Warehouse response lacks item data")
                if not isinstance(warehouse_data, list):
                    raise ValueError("Warehouse response is not a list of items")
                file_is_outdated = (
                    warehouse_source_path == "file"
                    and getattr(result, "confidence", 100) <= 45
                )
                if getattr(result, "is_stale", False) or file_is_outdated:
                    warehouse_source_status = "stale"
                else:
                    warehouse_source_status = "available" if warehouse_data else "missing"
        except Exception:
            warehouse_source_status = "unavailable"
        if policy == "warehouse_authoritative" and warehouse_source_status in (
            "unavailable", "not_independent", "missing", "stale"
        ):
            raise RuntimeError("Required independent warehouse source unavailable or stale")

        # Load weekly_sell_rate from Supabase inventory table (written by the overnight scan)
        sell_rate_by_qb_id: dict[str, float] = {}
        sell_rate_source_status = "missing"
        if self._db:
            try:
                company_id = self._config.get("id")
                result = self._db.table("inventory").select("qb_item_id,weekly_sell_rate").eq(
                    "company_id", company_id
                ).execute()
                for row in (result.data or []):
                    if row.get("qb_item_id") and row.get("weekly_sell_rate") is not None:
                        value = float(row["weekly_sell_rate"])
                        if 0 <= value < float("inf"):
                            sell_rate_by_qb_id[str(row["qb_item_id"])] = value
            except Exception:
                sell_rate_source_status = "unavailable"

        merged: list[dict] = []
        for item in qb_items:
            entry = {
                "qb_id": item.qb_id,
                "product_name": item.name,
                "sku": item.sku,
                "qb_qty": float(item.quantity_on_hand),
                "warehouse_qty": 0,
                # QuickBooks can report less than zero in stock (sold before it
                # was received). The number is kept, but no conclusion is drawn.
                "total_qty": float(item.quantity_on_hand),
                "reorder_point": float(item.reorder_point) if item.reorder_point else None,
                "unit_price": float(item.unit_price),
                "purchase_cost": float(item.purchase_cost),
                "weekly_sell_rate": sell_rate_by_qb_id.get(item.qb_id, 0.0),
                # Legacy numeric fields remain compatible, but are not proof of
                # a real zero unless the corresponding observed flag is true.
                "weekly_sell_rate_observed": item.qb_id in sell_rate_by_qb_id,
                "weekly_sell_rate_source_status": (
                    "observed" if item.qb_id in sell_rate_by_qb_id else sell_rate_source_status
                ),
                "warehouse_qty_observed": False,
                "warehouse_source_status": warehouse_source_status,
                "warehouse_source_path": warehouse_source_path,
                "warehouse_fetched_at": warehouse_fetched_at,
                "source_quality": "partial",
                "source": "qb",
            }

            # Do not add QB and warehouse counts together: they normally
            # describe the *same* physical stock. No additive policy is
            # supported until locations and lot ownership are reconciled.
            entry["quantity_source"] = "quickbooks"
            entry["reconciliation_required"] = False
            entry["inventory_quantity_policy"] = policy
            for w in warehouse_data:
                if not isinstance(w, dict):
                    continue
                wsku = str(w.get("sku") or "").strip().casefold()
                is_same_sku = bool(item.sku and wsku and item.sku.strip().casefold() == wsku)
                is_same_name = (
                    not wsku
                    and str(w.get("product_name") or "").strip().casefold()
                    == item.name.strip().casefold()
                )
                if is_same_sku or is_same_name:
                    try:
                        qty = float(w.get("quantity", 0))
                    except (TypeError, ValueError):
                        continue
                    if not 0 <= qty < float("inf"):
                        continue
                    entry["warehouse_qty"] = qty
                    entry["warehouse_qty_observed"] = True
                    entry["warehouse_source_status"] = (
                        "stale" if warehouse_source_status == "stale" else "observed"
                    )
                    entry["source"] = "qb+warehouse"
                    entry["reconciliation_required"] = qty != entry["qb_qty"]
                    if policy == "warehouse_authoritative":
                        entry["total_qty"] = qty
                        entry["quantity_source"] = "warehouse"
                    # Default: QB stays authoritative until the business
                    # explicitly selects an authoritative warehouse source.
                    break

            if not entry["warehouse_qty_observed"] and warehouse_source_status == "available":
                entry["warehouse_source_status"] = "missing"
            if policy == "warehouse_authoritative" and not entry["warehouse_qty_observed"]:
                raise RuntimeError("Required warehouse quantity missing or invalid")

            merged.append(entry)

        return merged

    # ------------------------------------------------------------------
    # Non-QB ordering systems — routed via AccessRouter
    # ------------------------------------------------------------------

    async def get_ordering_system_data(self, task: str) -> dict:
        """
        Fetch distributor order data via AccessRouter
        (Playwright → File Ingestion → Computer Use).
        """
        router = self._get_router()
        result = await router.route("distributor_orders", {"task": task})
        return result.data

    async def get_customs_status(self) -> dict:
        """
        Fetch customs container statuses via AccessRouter
        (Playwright → File Ingestion → Computer Use).
        """
        router = self._get_router()
        result = await router.route("customs_status", {})
        return result.data

    # ------------------------------------------------------------------
    # Email
    # ------------------------------------------------------------------

    async def get_shopify_orders_for_queue(self, days: int = 7) -> list[dict]:
        """Read-only Shopify orders with line items for the order queue."""
        if not self._shopify:
            raise RuntimeError("Shopify is not connected")
        return await self._shopify.get_recent_orders_with_lines(days=days)

    def email_provider(self) -> Optional[str]:
        """Which mailbox get_emails() reads: 'gmail', 'outlook' or None."""
        if self._gmail:
            return "gmail"
        if self._outlook:
            return "outlook"
        return None

    def _email_count_cache_key(self, query: str, up_to: int) -> Optional[str]:
        import hashlib
        provider = self.email_provider()
        company_id = self._config.get("id") if isinstance(self._config, dict) else None
        if not provider or not isinstance(company_id, str) or not company_id:
            return None
        digest = hashlib.sha256(f"{company_id}|{provider}|{query}|{up_to}".encode("utf-8")).hexdigest()
        return f"lionbi:email-count:v1:{digest}"

    async def count_emails(self, query: str, up_to: int) -> int:
        """How many emails match, up to a maximum (cached briefly in Redis per tenant)."""
        import asyncio
        cache_key = self._email_count_cache_key(query, up_to)
        if cache_key:
            def _read_cached() -> Optional[int]:
                import redis
                from app.config import get_settings
                raw = redis.from_url(
                    get_settings().redis_url, decode_responses=True,
                    socket_connect_timeout=0.5, socket_timeout=0.75,
                ).get(cache_key)
                if raw is not None and raw.isdigit():
                    return min(int(raw), up_to)
                return None

            try:
                cached = await asyncio.to_thread(_read_cached)
                if cached is not None:
                    return cached
            except Exception:
                pass

        if self._gmail:
            count = await self._gmail.count_emails(query, up_to)
        else:
            count = len(await self.get_emails(query=query, max_results=up_to))

        if cache_key and isinstance(count, int) and count >= 0:
            def _write_cached() -> None:
                import redis
                from app.config import get_settings
                redis.from_url(
                    get_settings().redis_url, decode_responses=True,
                    socket_connect_timeout=0.5, socket_timeout=0.75,
                ).setex(cache_key, 90, str(count))

            try:
                await asyncio.to_thread(_write_cached)
            except Exception:
                pass
        return count

    async def get_emails(self, query: str = "", max_results: int = 20, known_ids=()) -> list[dict]:
        """
        Get emails — routes to Gmail or Outlook depending on what's configured.

        Gmail does not download ``known_ids`` again (it returns only their id).
        """
        if self._gmail:
            return await self._gmail.get_recent_emails(query=query, max_results=max_results, known_ids=known_ids)
        if self._outlook:
            return await self._outlook.get_emails(query=query, max_results=max_results)
        raise RuntimeError("No email connector configured")

    async def send_email_reply(self, to: str, subject: str, body: str) -> dict:
        """Send an email reply — routes to Gmail or Outlook."""
        if self._gmail:
            return await self._gmail.send_approved_email(to=to, subject=subject, body=body)
        if self._outlook:
            return await self._outlook.send_email_reply(to=to, subject=subject, body=body)
        raise ValueError("No email connector configured")

    async def mark_email_read(self, email_id: str) -> None:
        """Mark email as read — routes to whichever connector is active."""
        if self._gmail:
            await self._gmail.mark_as_read(email_id)
        elif self._outlook:
            await self._outlook.mark_email_read(email_id)
        cache_key = self._email_count_cache_key("is:unread", 50)
        if cache_key:
            import asyncio

            def _evict_unread() -> None:
                import redis
                from app.config import get_settings
                redis.from_url(
                    get_settings().redis_url, decode_responses=True,
                    socket_connect_timeout=0.5, socket_timeout=0.75,
                ).delete(cache_key)

            try:
                await asyncio.to_thread(_evict_unread)
            except Exception:
                pass

    async def get_shopify_orders(self, days: int = 30) -> list[dict]:
        """Get Shopify orders if connected."""
        if self._shopify:
            return await self._shopify.get_recent_orders(days=days)
        return []

    async def track_shipment(self, tracking_number: str) -> dict:
        """Track a shipment via the configured carrier APIs."""
        if self._shiptrack:
            return await self._shiptrack.track(tracking_number)
        return {"tracking_number": tracking_number, "status": "not_configured", "description": "No tracking connector configured", "events": []}

    async def track_shipments(self, tracking_numbers: list[str]) -> list[dict]:
        """Track multiple shipments concurrently."""
        if self._shiptrack:
            return await self._shiptrack.track_multiple(tracking_numbers)
        return []

    async def get_customs_email_updates(self) -> list[dict]:
        return await self.get_emails(
            query="subject:(customs OR clearance OR shipment OR container OR arrival)",
            max_results=20,
        )

    # ------------------------------------------------------------------
    # Connectivity test
    # ------------------------------------------------------------------

    async def test_all_connections(self) -> dict[str, bool]:
        results: dict[str, bool] = {}
        if self._qb:
            results["quickbooks"] = await self._qb.test_connection()
        if self._gmail:
            try:
                credentials = getattr(self._gmail, "_creds_dict", None)
                token = credentials.get("token") if isinstance(credentials, dict) else getattr(self._gmail, "_token", None)
                if not isinstance(token, str) or not token:
                    results["gmail"] = False
                else:
                    async with __import__("httpx").AsyncClient(timeout=5) as client:
                        r = await client.get(
                            "https://gmail.googleapis.com/gmail/v1/users/me/profile",
                            headers={"Authorization": f"Bearer {token}"},
                        )
                        results["gmail"] = r.status_code == 200
            except Exception:
                results["gmail"] = False
        if self._outlook:
            health_check = getattr(self._outlook, "test_connection", None)
            try:
                results["outlook"] = bool(await health_check()) if callable(health_check) else False
            except Exception:
                results["outlook"] = False
        if self._sheets:
            results["google_sheets"] = False  # no probe implemented; unverified is not healthy
        if self._shopify:
            results["shopify"] = False  # no probe implemented; unverified is not healthy
        if self._shiptrack:
            results["shiptrack"] = False  # carrier configuration does not establish connectivity
        return results


async def side_by_side(adapter, *reads):
    """The answers of ``reads``, in order.

    Together only when the connection limits and shares its own reads; any
    other connection is asked one question at a time, as before.
    """
    if getattr(adapter, "recent_reads_on", False) is True:
        return await asyncio.gather(*(read() for read in reads))
    return [await read() for read in reads]


async def read_open_invoices(adapter, today: date) -> list[Invoice]:
    """What customers still owe, however old; adapters without that read give every invoice."""
    method = getattr(type(adapter), "get_open_customer_invoices", None)
    if method is not None:
        return await method(adapter, today)
    return await read_invoice_summaries(adapter, (today - HISTORY_START).days)


async def read_invoice_summaries(adapter, days: int) -> list[Invoice]:
    """Use header-only reads where supported; keep existing test/legacy adapters."""
    summary_method = getattr(type(adapter), "get_invoice_summaries_last_n_days", None)
    if summary_method is not None:
        return await summary_method(adapter, days)
    return await adapter.get_orders_last_n_days(days)


class _NoopDB:
    """Stub DB client for contexts where no real DB is available (e.g. tasks without a request)."""
    def table(self, _name: str):
        return self

    def insert(self, _data):
        return self

    def execute(self):
        return type("R", (), {"data": []})()

    def select(self, *_):
        return self

    def eq(self, *_):
        return self

    def order(self, *_):
        return self

    def limit(self, *_):
        return self
