"""Pricing integrity check: invoice line prices against the company price book.

Pure calculation over records the caller has already read for ONE tenant:
QuickBooks invoices (via UnifiedDataAdapter), the item catalog, approved
price-book rows, special-price (deal) records and the company's own settings.

Every line ends in exactly one class. A line is never guessed into a class:
if the unit of measure, currency, pack size or reference price is unknown the
line is ``not_assessed`` with the reason, and it is counted, not hidden.

Money and quantities are exact ``Decimal``; results are rendered as strings.
Nothing here changes a price. Findings are review items for a person.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable, Mapping, Optional

ZERO = Decimal("0")
HUNDRED = Decimal("100")
CENT = Decimal("0.01")

EXCLUDED_STATUSES = frozenset({"void", "voided", "cancelled", "canceled", "deleted", "draft", "refunded"})

# Classes where the customer paid less than the reference list price.
GIVEAWAY_CLASSES = ("under_price", "expired_deal_still_used", "stale_open_deal", "authorized_special")
# Classes a person should act on (authorized, current specials are not errors).
PROBLEM_CLASSES = ("under_price", "expired_deal_still_used", "stale_open_deal")
LINE_CLASSES = GIVEAWAY_CLASSES + ("at_or_above_list", "within_tolerance", "not_assessed")

NO_REP = "No rep recorded"
NO_BRAND = "Brand not assigned"


def to_decimal(value: Any) -> Optional[Decimal]:
    """Exact Decimal from text/int/Decimal (floats via their shortest text form)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def money(value: Optional[Decimal]) -> Optional[str]:
    if value is None:
        return None
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def qty(value: Optional[Decimal]) -> Optional[str]:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP).normalize())


def parse_day(raw: Any) -> Optional[date]:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return date.fromisoformat(raw.strip()[:10])
        except ValueError:
            return None
    return None


def _get(row: Any, name: str, default: Any = None) -> Any:
    if isinstance(row, Mapping):
        return row.get(name, default)
    return getattr(row, name, default)


def _text(value: Any, limit: int = 120) -> str:
    text = "".join(ch if ch.isprintable() else " " for ch in str(value or ""))
    return " ".join(text.split())[:limit]


# ─── Inputs ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class IntegritySettings:
    """Company-supplied interpretation rules. None means 'not confirmed yet'."""
    invoice_quantity_unit: Optional[str] = None    # 'case' | 'bottle'
    invoice_currency: Optional[str] = None         # ISO code of QuickBooks amounts
    under_price_tolerance_pct: Decimal = Decimal("0.5")
    stale_deal_days: int = 180
    default_market_code: str = ""
    default_channel: str = ""

    def missing(self) -> list[str]:
        out = []
        if self.invoice_quantity_unit not in ("case", "bottle"):
            out.append("invoice_quantity_unit")
        if not (isinstance(self.invoice_currency, str) and len(self.invoice_currency) == 3):
            out.append("invoice_currency")
        return out


@dataclass(frozen=True)
class CatalogItem:
    item_id: str
    sku: str
    name: str
    brand: str = ""


@dataclass(frozen=True)
class BookPrice:
    sku: str
    package_label: str
    market_code: str
    channel: str
    customer_ref: str
    currency: str
    list_price_per_case: Decimal
    effective_from: date
    effective_to: Optional[date]
    revision: int
    record_id: str = ""


@dataclass(frozen=True)
class SpecialPrice:
    record_id: str
    customer_ref: str
    sku: str
    currency: str
    special_price_per_case: Decimal
    starts_on: date
    ends_on: Optional[date]
    status: str = "active"           # active | ended
    ended_on: Optional[date] = None
    sales_rep: str = ""
    customer_name: str = ""

    def end_day(self) -> Optional[date]:
        """The last day the deal is valid, from either an end date or ending it."""
        days = [d for d in (self.ends_on, self.ended_on if self.status == "ended" else None) if d]
        return min(days) if days else None

    def active_on(self, day: date) -> bool:
        end = self.end_day()
        return self.starts_on <= day and (end is None or day <= end)

    def expired_before(self, day: date) -> bool:
        end = self.end_day()
        return end is not None and end < day


def book_price_from_row(row: Mapping) -> Optional[BookPrice]:
    """Approved price-book rows only; malformed rows are skipped by the caller."""
    if row.get("status") != "approved":
        return None
    price = to_decimal(row.get("list_price_per_case"))
    start = parse_day(row.get("effective_from"))
    if price is None or price <= 0 or start is None or not _text(row.get("sku")):
        return None
    end = parse_day(row.get("effective_to")) if row.get("effective_to") else None
    try:
        revision = int(row.get("revision") or 1)
    except (TypeError, ValueError):
        return None
    return BookPrice(
        sku=_text(row.get("sku")), package_label=_text(row.get("package_label"), 80),
        market_code=_text(row.get("market_code"), 60), channel=_text(row.get("channel"), 40),
        customer_ref=_text(row.get("customer_ref")), currency=_text(row.get("currency"), 3).upper(),
        list_price_per_case=price, effective_from=start, effective_to=end,
        revision=revision, record_id=_text(row.get("id"), 64),
    )


def special_from_row(row: Mapping) -> Optional[SpecialPrice]:
    price = to_decimal(row.get("special_price_per_case"))
    start = parse_day(row.get("starts_on"))
    if price is None or price < 0 or start is None:
        return None
    customer = _text(row.get("customer_ref"))
    sku = _text(row.get("sku"))
    if not customer or not sku:
        return None
    status = row.get("status") if row.get("status") in ("active", "ended") else None
    if status is None:
        return None
    return SpecialPrice(
        record_id=_text(row.get("id"), 64), customer_ref=customer, sku=sku,
        currency=_text(row.get("currency"), 3).upper(), special_price_per_case=price,
        starts_on=start, ends_on=parse_day(row.get("ends_on")) if row.get("ends_on") else None,
        status=status, ended_on=parse_day(row.get("ended_at")) if row.get("ended_at") else None,
        sales_rep=_text(row.get("sales_rep"), 80), customer_name=_text(row.get("customer_name")),
    )


# ─── Engine ──────────────────────────────────────────────────────────────────


@dataclass
class LineFinding:
    invoice_id: str
    invoice_date: date
    customer_id: str
    customer_name: str
    sales_rep: str
    item_id: str
    sku: str
    product_name: str
    brand: str
    classification: str
    reason: str = ""
    cases: Optional[Decimal] = None
    charged_per_case: Optional[Decimal] = None
    reference_per_case: Optional[Decimal] = None
    reference_source: str = ""
    special_record_id: str = ""
    giveaway: Decimal = ZERO

    def to_dict(self) -> dict:
        return {
            "invoice_id": self.invoice_id, "invoice_date": self.invoice_date.isoformat(),
            "customer_id": self.customer_id, "customer_name": self.customer_name,
            "sales_rep": self.sales_rep, "item_id": self.item_id, "sku": self.sku,
            "product_name": self.product_name, "brand": self.brand,
            "classification": self.classification, "reason": self.reason,
            "cases": qty(self.cases), "charged_per_case": money(self.charged_per_case),
            "reference_per_case": money(self.reference_per_case),
            "reference_source": self.reference_source,
            "special_record_id": self.special_record_id or None,
            "giveaway": money(self.giveaway),
        }


@dataclass
class IntegrityResult:
    findings: list[LineFinding] = field(default_factory=list)
    invoices_read: int = 0
    invoices_skipped: int = 0
    lines_read: int = 0
    deal_reviews: list[dict] = field(default_factory=list)
    settings_missing: list[str] = field(default_factory=list)
    price_book_rows_used: int = 0


def _reference_price(
    candidates: list[BookPrice], *, customer_id: str, sku: str, day: date,
    currency: str, settings: IntegritySettings,
) -> tuple[Optional[BookPrice], str]:
    """(price, reason). Customer-specific approved price wins over the general one."""
    live = [
        p for p in candidates
        if p.sku == sku and p.currency == currency and p.effective_from <= day
        and (p.effective_to is None or day <= p.effective_to)
    ]
    if settings.default_market_code:
        live = [p for p in live if p.market_code == settings.default_market_code]
    if settings.default_channel:
        live = [p for p in live if p.channel == settings.default_channel]
    if not live:
        return None, "no_approved_reference_price"
    specific = [p for p in live if p.customer_ref and p.customer_ref == customer_id]
    pool = specific or [p for p in live if not p.customer_ref]
    if not pool:
        return None, "no_approved_reference_price"
    latest: dict[tuple, BookPrice] = {}
    for p in pool:
        key = (p.package_label, p.market_code, p.channel, p.customer_ref)
        current = latest.get(key)
        if (current is None or (p.effective_from, p.revision) > (current.effective_from, current.revision)):
            latest[key] = p
    prices = {p.list_price_per_case for p in latest.values()}
    if len(prices) != 1:
        return None, "ambiguous_reference_price"
    chosen = sorted(latest.values(), key=lambda p: (p.effective_from, p.revision))[-1]
    return chosen, "customer_price_book" if specific else "general_price_book"


def check_pricing_integrity(
    *,
    invoices: Iterable[Any],
    catalog: Mapping[str, CatalogItem],
    price_book: Iterable[BookPrice],
    specials: Iterable[SpecialPrice],
    settings: IntegritySettings,
    bottles_per_case: Mapping[str, int],
    today: date,
    period_start: Optional[date] = None,
    period_end: Optional[date] = None,
) -> IntegrityResult:
    result = IntegrityResult(settings_missing=settings.missing())
    book = list(price_book)
    deals = list(specials)
    result.price_book_rows_used = len(book)
    tolerance = settings.under_price_tolerance_pct / HUNDRED
    by_sku_name = {c.sku.casefold(): c for c in catalog.values() if c.sku}
    deals_by_key: dict[tuple[str, str], list[SpecialPrice]] = defaultdict(list)
    for deal in deals:
        deals_by_key[(deal.customer_ref, deal.sku)].append(deal)

    # Special-price records that need review regardless of invoice usage.
    for deal in deals:
        if deal.status == "active" and deal.ends_on is None and (today - deal.starts_on).days > settings.stale_deal_days:
            result.deal_reviews.append({
                "record_id": deal.record_id, "customer_ref": deal.customer_ref,
                "customer_name": deal.customer_name, "sku": deal.sku,
                "special_price_per_case": money(deal.special_price_per_case),
                "starts_on": deal.starts_on.isoformat(), "ends_on": None,
                "issue": "open_ended_deal_older_than_limit",
                "age_days": (today - deal.starts_on).days,
            })
        elif deal.status == "active" and deal.ends_on is not None and deal.ends_on < today:
            result.deal_reviews.append({
                "record_id": deal.record_id, "customer_ref": deal.customer_ref,
                "customer_name": deal.customer_name, "sku": deal.sku,
                "special_price_per_case": money(deal.special_price_per_case),
                "starts_on": deal.starts_on.isoformat(), "ends_on": deal.ends_on.isoformat(),
                "issue": "past_end_date_still_marked_active",
                "age_days": (today - deal.starts_on).days,
            })

    seen: set[str] = set()
    for invoice in invoices:
        invoice_id = _text(_get(invoice, "qb_id") or _get(invoice, "id"), 64)
        day = parse_day(_get(invoice, "date"))
        customer_id = _text(_get(invoice, "customer_id"))
        lines = _get(invoice, "line_items")
        if not invoice_id or day is None or not customer_id or not isinstance(lines, list) or invoice_id in seen:
            result.invoices_skipped += 1
            continue
        if _get(invoice, "line_items_observed", True) is False:
            result.invoices_skipped += 1
            continue
        seen.add(invoice_id)
        if str(_get(invoice, "status") or "").strip().casefold() in EXCLUDED_STATUSES:
            continue
        if (period_start and day < period_start) or (period_end and day > period_end):
            continue
        result.invoices_read += 1
        customer_name = _text(_get(invoice, "customer_name")) or customer_id
        rep = _text(_get(invoice, "sales_rep"), 80) or NO_REP
        for line in lines:
            if not isinstance(line, Mapping):
                continue
            result.lines_read += 1
            item_id = _text(line.get("item_id"), 64)
            item = catalog.get(item_id) if item_id else None
            if item is None:
                sku_text = _text(line.get("sku")).casefold()
                item = by_sku_name.get(sku_text) if sku_text else None
            finding = LineFinding(
                invoice_id=invoice_id, invoice_date=day, customer_id=customer_id,
                customer_name=customer_name, sales_rep=rep, item_id=item_id,
                sku=item.sku if item else "", product_name=(item.name if item else _text(line.get("name"))),
                brand=(item.brand if item and item.brand else NO_BRAND), classification="not_assessed",
            )
            result.findings.append(finding)
            if result.settings_missing:
                finding.reason = "company_settings_needed"
                continue
            if item is None or not item.sku:
                finding.reason = "product_has_no_sku"
                continue
            quantity = to_decimal(line.get("quantity"))
            amount = to_decimal(line.get("amount"))
            if quantity is None or amount is None:
                finding.reason = "missing_quantity_or_amount"
                continue
            if quantity <= 0 or amount < 0:
                finding.reason = "credit_or_return_line"
                continue
            per_unit = amount / quantity
            if settings.invoice_quantity_unit == "bottle":
                pack = bottles_per_case.get(item.sku)
                if not pack or pack <= 0:
                    finding.reason = "pack_size_needed"
                    continue
                cases = quantity / Decimal(pack)
                charged = per_unit * Decimal(pack)
            else:
                cases = quantity
                charged = per_unit
            finding.cases = cases
            finding.charged_per_case = charged
            reference, source = _reference_price(
                book, customer_id=customer_id, sku=item.sku, day=day,
                currency=str(settings.invoice_currency), settings=settings,
            )
            if reference is None:
                finding.reason = source
                continue
            finding.reference_per_case = reference.list_price_per_case
            finding.reference_source = source
            gap = reference.list_price_per_case - charged
            if gap <= 0:
                finding.classification = "at_or_above_list"
                continue
            if charged >= reference.list_price_per_case * (Decimal(1) - tolerance):
                finding.classification = "within_tolerance"
                continue
            finding.giveaway = gap * cases
            matching = [
                d for d in deals_by_key.get((customer_id, item.sku), [])
                if d.currency == settings.invoice_currency
            ]
            active = [d for d in matching if d.active_on(day)]
            if active:
                deal = sorted(active, key=lambda d: d.starts_on)[-1]
                finding.special_record_id = deal.record_id
                if charged < deal.special_price_per_case * (Decimal(1) - tolerance):
                    finding.classification = "under_price"
                    finding.reason = "below_even_the_special_price"
                elif deal.ends_on is None and (day - deal.starts_on).days > settings.stale_deal_days:
                    finding.classification = "stale_open_deal"
                    finding.reason = "open_ended_special_older_than_limit"
                else:
                    finding.classification = "authorized_special"
                    finding.reason = "current_special_price"
                continue
            expired = [
                d for d in matching if d.expired_before(day)
                and charged <= d.special_price_per_case * (Decimal(1) + tolerance)
            ]
            if expired:
                deal = sorted(expired, key=lambda d: d.end_day() or d.starts_on)[-1]
                finding.special_record_id = deal.record_id
                finding.classification = "expired_deal_still_used"
                finding.reason = "special_price_ended_before_invoice"
                continue
            finding.classification = "under_price"
            finding.reason = "below_price_book_without_special"
    return result


def _bucket(findings: Iterable[LineFinding], key) -> list[dict]:
    totals: dict[str, dict] = {}
    for f in findings:
        name = key(f)
        row = totals.setdefault(name, {"name": name, "giveaway": ZERO, "lines": 0,
                                       "by_class": defaultdict(lambda: ZERO)})
        row["giveaway"] += f.giveaway
        row["lines"] += 1
        row["by_class"][f.classification] += f.giveaway
    out = []
    for row in sorted(totals.values(), key=lambda r: (-r["giveaway"], r["name"])):
        out.append({
            "name": row["name"], "giveaway": money(row["giveaway"]), "lines": row["lines"],
            "by_class": {k: money(v) for k, v in sorted(row["by_class"].items())},
        })
    return out


def summarize(result: IntegrityResult, *, max_lines: int = 200) -> dict:
    """JSON-ready summary with $ given away per account, rep, brand and product."""
    counts = {name: 0 for name in LINE_CLASSES}
    giveaway_by_class = {name: ZERO for name in GIVEAWAY_CLASSES}
    not_assessed: dict[str, int] = defaultdict(int)
    for f in result.findings:
        counts[f.classification] += 1
        if f.classification in giveaway_by_class:
            giveaway_by_class[f.classification] += f.giveaway
        if f.classification == "not_assessed":
            not_assessed[f.reason] += 1
    flagged = [f for f in result.findings if f.classification in GIVEAWAY_CLASSES]
    problems = [f for f in flagged if f.classification in PROBLEM_CLASSES]
    problems_sorted = sorted(problems, key=lambda f: (-f.giveaway, f.invoice_date, f.invoice_id))
    total_problem = sum((f.giveaway for f in problems), ZERO)
    total_all = sum(giveaway_by_class.values(), ZERO)
    assessed = len(result.findings) - counts["not_assessed"]
    return {
        "invoices_checked": result.invoices_read,
        "invoices_skipped_unreadable": result.invoices_skipped,
        "lines_checked": result.lines_read,
        "lines_assessed": assessed,
        "line_counts": counts,
        "not_assessed_reasons": dict(sorted(not_assessed.items())),
        "settings_missing": result.settings_missing,
        "approved_price_book_rows": result.price_book_rows_used,
        "giveaway_total": money(total_all),
        "giveaway_needing_action": money(total_problem),
        "giveaway_by_class": {k: money(v) for k, v in giveaway_by_class.items()},
        "by_account": _bucket(flagged, lambda f: f"{f.customer_name} ({f.customer_id})"),
        "by_rep": _bucket(flagged, lambda f: f.sales_rep),
        "by_brand": _bucket(flagged, lambda f: f.brand),
        "by_product": _bucket(flagged, lambda f: f.sku or f.product_name),
        "flagged_lines": [f.to_dict() for f in problems_sorted[:max_lines]],
        "flagged_lines_truncated": len(problems_sorted) > max_lines,
        "deal_reviews": result.deal_reviews,
        "coverage_complete": counts["not_assessed"] == 0 and not result.settings_missing,
    }
