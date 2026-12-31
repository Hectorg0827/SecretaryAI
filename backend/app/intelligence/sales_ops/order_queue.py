"""One order queue for email, phone, rep and ordering-platform orders.

Email text is UNTRUSTED data: it is parsed with fixed patterns only (never
executed, never passed to a model as instructions), every parsed line is marked
``parsed_unverified`` and the order lands in ``needs_review`` so a person
confirms account, items and quantities before anything else happens.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping, Optional

from .common import as_date, clean, dec, money, pct, qty_str

SOURCES = ("email", "phone", "rep", "shopify", "manual")
STATUSES = (
    "needs_review", "new", "checked", "on_hold", "approved", "scheduled",
    "shipped", "delivered", "cancelled",
)
# Allowed moves. "shipped"/"delivered" record what the warehouse reports; this
# queue never ships anything itself.
TRANSITIONS: dict[str, frozenset[str]] = {
    "needs_review": frozenset({"new", "cancelled"}),
    "new": frozenset({"checked", "on_hold", "cancelled"}),
    "checked": frozenset({"approved", "on_hold", "new", "cancelled"}),
    "on_hold": frozenset({"new", "cancelled"}),
    "approved": frozenset({"scheduled", "on_hold", "cancelled"}),
    "scheduled": frozenset({"shipped", "approved", "on_hold"}),
    "shipped": frozenset({"delivered"}),
    "delivered": frozenset(),
    "cancelled": frozenset(),
}
MAX_LINES = 200
MAX_EXCERPT = 2000
# Market / channel an order was sold into. NULL in the database = "unassigned".
# Must match ck_order_queue_channel in 20261222170000_sales_order_channel.sql.
CHANNELS = ("on_premise", "off_premise", "retail_chain", "ecommerce", "export", "other")
UNASSIGNED = "unassigned"
# Orders left out of the by-channel sales summary: not yet confirmed by a
# person, or cancelled.
SUMMARY_EXCLUDED_STATUSES = frozenset({"needs_review", "cancelled"})


class OrderQueueError(ValueError):
    pass


@dataclass
class QueueLine:
    sku: str
    description: str
    qty: Decimal
    unit_price: Optional[Decimal] = None
    parsed_unverified: bool = False

    def as_dict(self) -> dict:
        return {
            "sku": self.sku, "description": self.description, "qty": qty_str(self.qty),
            "unit_price": money(self.unit_price) if self.unit_price is not None else None,
            "parsed_unverified": self.parsed_unverified,
        }


@dataclass
class QueueOrder:
    source: str
    source_ref: str
    account_ref: str = ""
    account_name: str = ""
    ship_state: str = ""
    requested_date: Optional[str] = None
    lines: list[QueueLine] = field(default_factory=list)
    notes: str = ""
    raw_excerpt: str = ""          # untrusted, display-only
    status: str = "new"
    warnings: list[str] = field(default_factory=list)
    channel: Optional[str] = None

    def as_row(self) -> dict:
        row = {
            "source": self.source, "source_ref": self.source_ref,
            "account_ref": self.account_ref, "account_name": self.account_name,
            "ship_state": self.ship_state, "requested_date": self.requested_date,
            "lines": [line.as_dict() for line in self.lines], "notes": self.notes,
            "raw_excerpt": self.raw_excerpt, "status": self.status,
            "intake_warnings": self.warnings,
        }
        # Only written when set, so intake keeps working on a database that has
        # not yet applied the channel migration.
        if self.channel is not None:
            row["channel"] = self.channel
        return row


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def _qty(value: Any) -> Decimal:
    q = dec(value)
    if q is None or q <= 0 or q > Decimal("1000000"):
        raise OrderQueueError("Each line needs a positive quantity")
    return q


def channel_value(value: Any) -> Optional[str]:
    """A known channel, or None for "unassigned". Unknown values are refused."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value not in CHANNELS:
        raise OrderQueueError("channel must be one of: " + ", ".join(CHANNELS))
    return value


def _state(value: Any) -> str:
    s = clean(value, 2).upper()
    if s and not re.fullmatch(r"[A-Z]{2}", s):
        raise OrderQueueError("ship_state must be a 2-letter state code")
    return s


def structured_order(source: str, source_ref: str, payload: Mapping[str, Any]) -> QueueOrder:
    """Phone notes, rep-entered and manual orders: typed lines entered by staff."""
    if source not in ("phone", "rep", "manual"):
        raise OrderQueueError("structured intake is for phone, rep or manual orders")
    raw_lines = payload.get("lines") or []
    if not isinstance(raw_lines, list) or not 1 <= len(raw_lines) <= MAX_LINES:
        raise OrderQueueError(f"An order needs 1-{MAX_LINES} lines")
    lines = []
    for raw in raw_lines:
        if not isinstance(raw, Mapping):
            raise OrderQueueError("Invalid order line")
        sku = clean(raw.get("sku"), 120)
        if not sku:
            raise OrderQueueError("Each line needs a SKU")
        price = dec(raw.get("unit_price")) if raw.get("unit_price") not in (None, "") else None
        if price is not None and price < 0:
            raise OrderQueueError("unit_price cannot be negative")
        lines.append(QueueLine(sku=sku, description=clean(raw.get("description"), 200),
                               qty=_qty(raw.get("qty")), unit_price=price))
    requested = as_date(payload.get("requested_date"))
    return QueueOrder(
        source=source, source_ref=clean(source_ref, 150),
        account_ref=clean(payload.get("account_ref"), 150),
        account_name=clean(payload.get("account_name"), 150),
        ship_state=_state(payload.get("ship_state")),
        requested_date=requested.isoformat() if requested else None,
        lines=lines, notes=clean(payload.get("notes"), 1000), status="new",
        channel=channel_value(payload.get("channel")),
    )


def channel_summary(orders: list[Mapping[str, Any]]) -> dict:
    """Order value by channel, in exact Decimal arithmetic.

    Value = sum of qty x unit_price over each order's lines, rounded half-up to
    cents only once, per bucket. The total is the exact sum of those rounded
    bucket values, so the rows always reconcile to the total. Lines without a price are counted, never
    guessed: a bucket with any unpriced line is marked ``value_complete: False``.
    Orders with no channel fall in the ``unassigned`` bucket. Cancelled and
    still-unconfirmed (needs_review) orders are left out.
    """
    buckets: dict[str, dict] = {}
    excluded = 0
    for order in orders:
        if str(order.get("status") or "") in SUMMARY_EXCLUDED_STATUSES:
            excluded += 1
            continue
        raw_channel = order.get("channel")
        key = raw_channel if raw_channel in CHANNELS else UNASSIGNED
        b = buckets.setdefault(key, {"orders": 0, "value": Decimal("0"), "cases": Decimal("0"),
                                     "lines": 0, "unpriced_lines": 0})
        b["orders"] += 1
        for line in order.get("lines") or []:
            if not isinstance(line, Mapping):
                continue
            qty = dec(line.get("qty"))
            if qty is None:
                b["unpriced_lines"] += 1
                continue
            b["lines"] += 1
            b["cases"] += qty
            price = dec(line.get("unit_price")) if line.get("unit_price") not in (None, "") else None
            if price is None:
                b["unpriced_lines"] += 1
                continue
            b["value"] += qty * price
    order_keys = [c for c in CHANNELS if c in buckets] + ([UNASSIGNED] if UNASSIGNED in buckets else [])
    # Round each channel once, then total the ROUNDED values so the displayed
    # rows always add up exactly to the displayed total; shares use the same.
    rounded = {key: Decimal(money(buckets[key]["value"])) for key in order_keys}
    total = sum(rounded.values(), Decimal("0"))
    rows_out = []
    for key in order_keys:
        b = buckets[key]
        share = pct(rounded[key], total)
        rows_out.append({
            "channel": key, "orders": b["orders"], "value": money(rounded[key]), "cases": qty_str(b["cases"]),
            "lines": b["lines"], "unpriced_lines": b["unpriced_lines"],
            "value_complete": b["unpriced_lines"] == 0, "share_pct": share,
        })
    return {
        "channels": rows_out,
        "total_value": money(total),
        "total_orders": sum(b["orders"] for b in buckets.values()),
        "value_complete": all(r["value_complete"] for r in rows_out),
        "excluded_orders": excluded,
        "basis": ("Order value = quantity x price per case on each order line, exact to the cent. "
                  "Lines without a price are counted but not valued. Cancelled orders and orders "
                  "still waiting for review are left out. Orders with no channel are 'unassigned'. "
                  "This is order-desk value, not invoiced or accounting-reconciled revenue."),
    }


# Fixed patterns. Order matters; the first match on a line wins.
_LINE_PATTERNS = [
    # "10 cs ABC-123", "10 cases of ABC-123", "10 x ABC-123"
    re.compile(r"^\s*(?P<qty>\d{1,6}(?:\.\d{1,3})?)\s*(?:cs|cases?|x|ctn|cartons?)?\s*(?:of\s+)?(?:sku[:#\s]*)?(?P<sku>[A-Za-z0-9][A-Za-z0-9\-_.]{1,59})\b(?P<rest>.*)$", re.I),
    # "ABC-123 x 10", "SKU ABC-123: 10 cases"
    re.compile(r"^\s*(?:sku[:#\s]*)?(?P<sku>[A-Za-z0-9][A-Za-z0-9\-_.]{1,59})\s*(?:x|:|-|qty)\s*(?P<qty>\d{1,6}(?:\.\d{1,3})?)\s*(?:cs|cases?|ctn|cartons?)?\b(?P<rest>.*)$", re.I),
]
_STOP_WORDS = {"the", "and", "for", "please", "thanks", "thank", "hi", "hello", "order", "cases", "case"}


def parse_email_order(message: Mapping[str, Any], *, known_skus: set[str] | None = None) -> QueueOrder:
    """Extract candidate order lines from an email. Result always needs review."""
    msg_id = clean(message.get("id") or message.get("message_id"), 150)
    if not msg_id:
        raise OrderQueueError("Email has no message id")
    body = str(message.get("body") or message.get("body_preview") or message.get("snippet") or "")
    subject = clean(message.get("subject"), 200)
    sender = clean(message.get("from_email") or message.get("from"), 200)
    known = {s.upper() for s in (known_skus or set())}
    lines: list[QueueLine] = []
    warnings: list[str] = []
    for raw_line in body.splitlines()[:400]:
        text = clean(raw_line, 300)
        if not text:
            continue
        for pattern in _LINE_PATTERNS:
            m = pattern.match(text)
            if not m:
                continue
            sku = m.group("sku")
            if sku.lower() in _STOP_WORDS or sku.isdigit():
                continue
            try:
                qty = _qty(m.group("qty"))
            except OrderQueueError:
                continue
            if known and sku.upper() not in known:
                warnings.append(f"'{sku}' is not a known SKU")
            lines.append(QueueLine(sku=sku, description=clean(m.group("rest"), 200),
                                   qty=qty, parsed_unverified=True))
            break
        if len(lines) >= MAX_LINES:
            break
    if not lines:
        warnings.append("No order lines could be read from this email; enter them by hand")
    warnings.append("Parsed from an email: confirm the account, items and quantities")
    return QueueOrder(
        source="email", source_ref=msg_id, account_name="", notes=f"From: {sender}" if sender else "",
        raw_excerpt=clean(f"Subject: {subject}\n{body}", MAX_EXCERPT),
        lines=lines, status="needs_review", warnings=warnings,
    )


def shopify_order(order: Mapping[str, Any]) -> QueueOrder:
    """Map a Shopify order (REST shape) into the queue; still reviewed before shipping."""
    order_id = clean(order.get("id") or order.get("shopify_order_id"), 64)
    if not order_id:
        raise OrderQueueError("Shopify order has no id")
    lines, warnings = [], []
    for li in order.get("line_items") or []:
        if not isinstance(li, Mapping):
            continue
        sku = clean(li.get("sku"), 120)
        if not sku:
            warnings.append(f"Line '{clean(li.get('title'), 80)}' has no SKU")
            continue
        try:
            qty = _qty(li.get("quantity"))
        except OrderQueueError:
            warnings.append(f"Line {sku} has an invalid quantity")
            continue
        lines.append(QueueLine(sku=sku, description=clean(li.get("title"), 200), qty=qty,
                               unit_price=dec(li.get("price"))))
    ship = order.get("shipping_address") or {}
    customer = order.get("customer") or {}
    name = clean(f"{customer.get('first_name', '')} {customer.get('last_name', '')}", 150)
    created = as_date(order.get("created_at"))
    return QueueOrder(
        source="shopify", source_ref=order_id,
        account_ref=clean(customer.get("id"), 150),
        account_name=name or clean(order.get("email"), 150),
        ship_state=clean(ship.get("province_code"), 2).upper() if isinstance(ship, Mapping) else "",
        requested_date=created.isoformat() if created else None,
        lines=lines, notes=clean(order.get("name"), 60),
        status="new" if lines and not warnings else "needs_review", warnings=warnings,
    )
