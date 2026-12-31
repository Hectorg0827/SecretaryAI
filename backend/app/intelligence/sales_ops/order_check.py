"""Order check before ship: stock, price book, customer licence, brand registration.

Each check answers ``ok``, ``problem`` or ``unknown``. Unknown (shown as
"unknown — verify") is used whenever the record that would prove the answer is
missing. A missing record is never treated as OK. The overall verdict is ``ok``
only when every check on every line is ``ok``.

Brand/state rules use the existing compliance ``RulesEngine`` over the
company's STORED registry records, so the check also works while the
compliance module switch is off. These are registry records, not regulator
certification.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional

from .common import as_date, clean, dec, money, qty_str

OK, PROBLEM, UNKNOWN = "ok", "problem", "unknown"
UNKNOWN_LABEL = "unknown — verify"


def _result(status: str, message: str, **extra: Any) -> dict:
    return {"status": status, "label": UNKNOWN_LABEL if status == UNKNOWN else status,
            "message": message, **extra}


def check_stock(order_lines: list[dict], available: Mapping[str, Optional[Decimal]]) -> dict[str, dict]:
    wanted: dict[str, Decimal] = defaultdict(Decimal)
    for line in order_lines:
        wanted[line["sku"].upper()] += dec(line.get("qty")) or Decimal("0")
    out = {}
    for sku, qty in wanted.items():
        have = available.get(sku)
        if have is None:
            out[sku] = _result(UNKNOWN, "No stock record for this SKU", ordered=qty_str(qty))
        elif have < qty:
            out[sku] = _result(PROBLEM, f"Only {qty_str(have)} on hand; order needs {qty_str(qty)}",
                               ordered=qty_str(qty), on_hand=qty_str(have))
        else:
            out[sku] = _result(OK, "In stock", ordered=qty_str(qty), on_hand=qty_str(have))
    return out


SCOPE_FIELDS = ("market_code", "channel", "package_label", "currency")


def _scope(entry: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(clean(entry.get(f), 120).upper() for f in SCOPE_FIELDS)


def resolve_price(
    entries: Iterable[Mapping[str, Any]], sku: str, account_ref: str, on: date,
    scope: Optional[Mapping[str, Any]] = None,
) -> tuple[Optional[dict], str]:
    """Approved price-book entry for this order's full pricing scope, or a reason.

    Market, channel, package and currency are independent price-book
    dimensions. The order's known scope values filter the candidates; if the
    remaining in-effect prices still span more than one scope, the applicable
    price cannot be established and no entry is returned (never "the newest
    price anywhere"). Within one scope, customer-specific beats general, then
    the latest effective date and revision.
    """
    wanted = {f: clean((scope or {}).get(f), 120).upper() for f in SCOPE_FIELDS}
    candidates = []
    for e in entries:
        if clean(e.get("sku"), 120).upper() != sku.upper() or e.get("status") != "approved":
            continue
        start, end = as_date(e.get("effective_from")), as_date(e.get("effective_to"))
        if start is None or start > on or (end is not None and end < on):
            continue
        customer = clean(e.get("customer_ref"), 120)
        if customer and customer != account_ref:
            continue
        key = _scope(e)
        if any(wanted[f] and key[i] != wanted[f] for i, f in enumerate(SCOPE_FIELDS)):
            continue
        candidates.append((customer, start, e, key))
    if not candidates:
        return None, "No approved price-book price for this SKU in the order's pricing scope"
    scopes = {key for *_, key in candidates}
    if len(scopes) > 1:
        return None, ("The price book has several prices for this SKU in different markets, channels, "
                      "packages or currencies, and the order does not say which applies")
    key = next(iter(scopes))
    currency = key[SCOPE_FIELDS.index("currency")]
    order_currency = wanted["currency"] or "USD"
    if currency != order_currency:
        return None, f"Price-book currency ({currency or 'missing'}) does not match the order ({order_currency})"
    customer, start, entry, _ = max(
        candidates, key=lambda c: (1 if c[0] else 0, c[1], int(c[2].get("revision") or 0)))
    return dict(entry), ""


def pick_price(entries: Iterable[Mapping[str, Any]], sku: str, account_ref: str, on: date,
               scope: Optional[Mapping[str, Any]] = None) -> Optional[dict]:
    return resolve_price(entries, sku, account_ref, on, scope)[0]


def check_price(line: Mapping[str, Any], entries: list[Mapping[str, Any]], account_ref: str, on: date,
                scope: Optional[Mapping[str, Any]] = None) -> dict:
    price = dec(line.get("unit_price"))
    entry, reason = resolve_price(entries, line["sku"], account_ref, on, scope)
    if entry is None:
        return _result(UNKNOWN, reason, order_price=money(price) if price is not None else None)
    book = dec(entry.get("list_price_per_case"))
    if price is None:
        return _result(UNKNOWN, "The order has no price to compare", book_price=money(book))
    if book is None:
        return _result(UNKNOWN, "Price-book entry has no readable price")
    scope_out = {f: entry.get(f) for f in SCOPE_FIELDS}
    if price.quantize(Decimal("0.01")) != book.quantize(Decimal("0.01")):
        return _result(PROBLEM, f"Order price {money(price)} differs from price book {money(book)}",
                       order_price=money(price), book_price=money(book), difference=money(price - book),
                       price_scope=scope_out)
    return _result(OK, "Matches price book", order_price=money(price), book_price=money(book),
                   price_scope=scope_out)


def check_customer_license(licenses: list[Mapping[str, Any]], ship_state: str, on: date) -> dict:
    if not ship_state:
        return _result(UNKNOWN, "No ship-to state on the order")
    rows = [r for r in licenses if clean(r.get("state_code"), 2).upper() == ship_state]
    if not rows:
        return _result(UNKNOWN, f"No customer licence on file for {ship_state}")
    for r in rows:
        expiry = as_date(r.get("expiration_date"))
        if r.get("status") == "active" and (expiry is None or expiry >= on):
            return _result(OK, f"Licence {clean(r.get('license_number'), 60)} active",
                           expires=expiry.isoformat() if expiry else None,
                           verified=bool(r.get("verified_by")))
    return _result(PROBLEM, f"Customer licence for {ship_state} is expired or not active")


def check_brand_state(registry: Any, sku: str, ship_state: str, cases: int, confirmed_rule: Any = None) -> dict:
    """Run compliance RulesEngine.can_sell_product_in_state over stored records."""
    if registry is None:
        return _result(UNKNOWN, "Compliance records could not be read")
    if not ship_state:
        return _result(UNKNOWN, "No ship-to state on the order")
    product = registry.get_product_by_sku(sku)
    if product is None:
        return _result(UNKNOWN, "Product is not in the compliance registry")
    from app.intelligence.compliance.rules_engine import RulesEngine
    result = RulesEngine(registry, confirmed_rule).can_sell_product_in_state(product.id, ship_state, max(cases, 1))
    issues = [{"severity": i.severity.value, "issue": i.issue, "action": i.action, "category": i.category}
              for i in result.issues]
    if result.blockers:
        return _result(PROBLEM, "; ".join(i.issue for i in result.blockers), issues=issues)
    if any(i.category == "rule_not_confirmed" for i in result.issues):
        return _result(UNKNOWN, f"The {ship_state} registration rule is not confirmed yet", issues=issues)
    return _result(OK, "Registry records allow this product in " + ship_state, issues=issues,
                   basis="registry_records_not_regulator_certification")


def check_order(
    order: Mapping[str, Any], *, available: Mapping[str, Optional[Decimal]],
    price_entries: list[Mapping[str, Any]], customer_licenses: list[Mapping[str, Any]],
    registry: Any, today: date, confirmed_rule: Any = None,
) -> dict:
    lines = list(order.get("lines") or [])
    ship_state = clean(order.get("ship_state"), 2).upper()
    account_ref = clean(order.get("account_ref"), 150)
    on = as_date(order.get("requested_date")) or today
    stock = check_stock(lines, available)
    license_ = check_customer_license(customer_licenses, ship_state, on)
    line_results = []
    statuses = [license_["status"]]
    for line in lines:
        sku = line["sku"].upper()
        qty = dec(line.get("qty")) or Decimal("0")
        cases = int(qty.to_integral_value()) if qty > 0 else 1
        price = check_price(line, price_entries, account_ref, on, order.get("pricing_scope"))
        brand = check_brand_state(registry, line["sku"], ship_state, cases, confirmed_rule)
        unverified = bool(line.get("parsed_unverified"))
        parse = _result(UNKNOWN, "Line was read from an email and is not confirmed") if unverified else None
        checks = {"stock": stock[sku], "price": price, "brand_registration": brand}
        if parse:
            checks["line_confirmed"] = parse
        statuses += [c["status"] for c in checks.values()]
        line_results.append({"sku": line["sku"], "qty": line.get("qty"), "checks": checks})
    if not lines:
        statuses.append(UNKNOWN)
    if PROBLEM in statuses:
        verdict = PROBLEM
    elif UNKNOWN in statuses:
        verdict = UNKNOWN
    else:
        verdict = OK
    return {
        "verdict": verdict,
        "verdict_label": {OK: "OK to ship", PROBLEM: "Problem — do not ship",
                          UNKNOWN: UNKNOWN_LABEL}[verdict],
        "customer_license": license_,
        "lines": line_results,
        "checked_for_date": on.isoformat(),
        "ship_state": ship_state or None,
    }
