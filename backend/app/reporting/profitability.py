"""Product-line margin estimates using present QBO PurchaseCost. Never ledger COGS."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from app.reporting.engine import allow, MAX_ROWS
from app.connectors.invoice_integrity import decimal_field

CENT = Decimal("0.01")
KINDS = ("Invoice", "SalesReceipt", "CreditMemo", "RefundReceipt")
ADJUSTMENTS = {"DiscountLineDetail", "SubTotalLineDetail", "DescriptionOnly", "TaxLineDetail"}


def _valid_id(value):
    return isinstance(value, str) and bool(value.strip())


def _money(value, *, signed=False):
    amount = decimal_field(value, "Profitability amount", signed=signed)
    if abs(amount) >= Decimal("1000000000000000"):
        raise ValueError("Profitability amount out of range")
    return amount


def _lines(lines, seen=None):
    if not isinstance(lines, list):
        raise ValueError("Missing product line coverage")
    if seen is None:
        seen = set()
    for line in lines:
        if not isinstance(line, dict):
            raise ValueError("Invalid product line")
        kind = line.get("DetailType")
        if kind in ADJUSTMENTS:
            continue
        if kind == "GroupLineDetail":
            group_id = line.get("Id")
            if not _valid_id(group_id) or group_id in seen:
                raise ValueError("Duplicate or missing bundle identity")
            seen.add(group_id)
            detail = line.get("GroupLineDetail")
            if not isinstance(detail, dict):
                raise ValueError("Invalid bundle")
            # QBO bundle children use their own line IDs, not top-level IDs.
            children = detail.get("Line")
            if not isinstance(children, list) or not children or any(
                    not isinstance(child, dict) or child.get("DetailType") == "GroupLineDetail" for child in children):
                raise ValueError("Invalid bundle coverage")
            yield from _lines(children, seen)
            continue
        if kind != "SalesItemLineDetail":
            raise ValueError("Unsupported product line type")
        ident, detail = line.get("Id"), line.get("SalesItemLineDetail")
        if not _valid_id(ident) or ident in seen or not isinstance(detail, dict):
            raise ValueError("Invalid product line identity")
        seen.add(ident)
        ref = detail.get("ItemRef")
        item = ref.get("value") if isinstance(ref, dict) else None
        if not _valid_id(item):
            raise ValueError("Missing item identity")
        if item == "SHIPPING_ITEM_ID":
            continue
        amount = _money(line.get("Amount"), signed=True)
        if amount != amount.quantize(CENT):
            raise ValueError("Unsupported sales precision")
        qty = detail.get("Qty")
        try:
            qty = _money(qty) if qty is not None else None
        except ValueError:
            qty = None
        yield item, ref.get("name"), amount, qty


def _rep(doc):
    labels = set()
    for field in doc.get("CustomField") or []:
        if isinstance(field, dict) and str(field.get("Name", "")).strip().casefold() in {
                "sales rep", "sales representative", "salesrep", "salesperson", "sales person"}:
            val = field.get("StringValue")
            if isinstance(val, str) and val.strip():
                labels.add(val.strip())
    if len(labels) > 1:
        raise ValueError("Ambiguous representative")
    return next(iter(labels), "(unassigned)")


def _cost(item, qty):
    if not isinstance(item, dict) or item.get("type") not in ("Inventory", "NonInventory") or qty is None or qty <= 0:
        return None
    try:
        cost = _money(item.get("cost"))
        if cost <= 0:
            return None
        return (qty * cost).quantize(CENT, rounding=ROUND_HALF_UP)
    except (ValueError, ArithmeticError):
        return None


def profitability_rows(source, definition, grant):
    allow(definition, grant)
    if definition.dataset != "profitability" or not grant.currency:
        raise ValueError("Invalid profitability scope")
    docs, items = source["documents"], source["items"]
    if set(docs) != set(KINDS) or not isinstance(items, dict):
        raise ValueError("Incomplete document coverage")
    if definition.group_by == "rep" and source.get("rep_field") != "configured":
        raise ValueError("Representative source unavailable")
    groups, seen = {}, set()
    for kind in KINDS:
        if not isinstance(docs[kind], list):
            raise ValueError("Incomplete document coverage")
        sign = -1 if kind in ("CreditMemo", "RefundReceipt") else 1
        for doc in docs[kind]:
            if not isinstance(doc, dict):
                raise ValueError("Invalid profitability source")
            ref = doc.get("CustomerRef")
            customer = ref.get("value") if isinstance(ref, dict) else None
            if not _valid_id(customer):
                raise ValueError("Source customer identity unavailable")
            if not grant.permits_id(customer):
                continue
            ident = doc.get("Id")
            if not _valid_id(ident) or (kind, ident) in seen:
                raise ValueError("Duplicate or missing document identity")
            seen.add((kind, ident))
            issued = date.fromisoformat(doc["TxnDate"])
            if not definition.start <= issued <= definition.end:
                raise ValueError("Document outside requested period")
            total = _money(doc.get("TotalAmt"))
            note = doc.get("PrivateNote")
            if total == 0 and isinstance(note, str) and note.lstrip().casefold().startswith("voided"):
                continue
            if "CurrencyRef" in doc:
                currency = doc["CurrencyRef"]
                if not isinstance(currency, dict) or currency.get("value") != grant.currency:
                    raise ValueError("Source currency mismatch")
            if doc.get("ExchangeRate") is not None and _money(doc["ExchangeRate"]) != 1:
                raise ValueError("Unsupported exchange rate")
            if doc.get("GlobalTaxCalculation") not in (None, "NotApplicable", "TaxExcluded"):
                raise ValueError("Unsupported tax-inclusive source")
            lines = doc.get("Line")
            if not isinstance(lines, list) or (total and not lines):
                raise ValueError("Missing product line coverage")
            for ident, line_name, amount, qty in _lines(lines):
                info = items.get(ident)
                if definition.group_by == "customer":
                    key, label = customer, ref.get("name")
                elif definition.group_by == "product":
                    key, label = ident, (info or {}).get("name") or line_name
                elif definition.group_by == "brand":
                    key = label = (info or {}).get("brand") or "(unassigned)"
                else:
                    key = label = _rep(doc)
                if not _valid_id(label):
                    raise ValueError("Missing group label")
                row = groups.setdefault(key, {"label": label, "sales": Decimal(0), "cost": Decimal(0), "missing": 0})
                if row["label"] != label:
                    raise ValueError("Conflicting group label")
                row["sales"] += sign * amount
                cost = _cost(info, qty) if amount >= 0 else None
                if cost is None:
                    row["missing"] += 1
                else:
                    row["cost"] += sign * cost
                if len(groups) > MAX_ROWS:
                    raise ValueError("Too many profitability groups")
    result = []
    for row in sorted(groups.values(), key=lambda r: r["label"].casefold()):
        sales = row["sales"]
        cost = None if row["missing"] else row["cost"]
        profit = None if cost is None else sales - cost
        margin = None if profit is None or sales <= 0 else (profit / sales * 100).quantize(CENT, rounding=ROUND_HALF_UP)
        values = {definition.group_by: row["label"], "product_line_sales": format(sales, ".2f"),
                  "estimated_cost": None if cost is None else format(cost, ".2f"),
                  "estimated_profit": None if profit is None else format(profit, ".2f"),
                  "estimated_margin_pct": None if margin is None else format(margin, ".2f"),
                  "uncosted_lines": row["missing"]}
        result.append([values[k] for k in definition.columns])
    return result
